"""Exercise the actual GATT transport, ELM, ISO-TP and Twingo decoders together."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakError

from custom_components.obd_ble.elm.transport import BleSerialTransport
from custom_components.obd_ble.vehicles import twingo_sweep as sweep
from scripts.twingo_smoke import Adapter


@pytest.fixture
def rig(monkeypatch):
    adapter = Adapter()
    adapter.replies = dict(adapter.replies)
    adapter.disconnect = AsyncMock(wraps=adapter.disconnect)

    def client(device, disconnected_callback):
        adapter.on_disconnect = disconnected_callback
        return adapter

    monkeypatch.setattr("bleak.BleakClient", client)
    monkeypatch.setattr(sweep, "GAP_SECONDS", 0)
    monkeypatch.setattr(sweep, "GUARD_SECONDS", 0.005)

    async def run(extended=False, healthy=lambda: True, probe="none"):
        transport = BleSerialTransport(AsyncMock(return_value=object()))
        return await sweep.run_sweep(transport, extended=extended, healthy=healthy, probe=probe)

    return adapter, run


@pytest.mark.parametrize("extended", [False, True])
async def test_bounded_reads(rig, extended):
    adapter, run = rig
    adapter.replies["222002"] = "7E8056220020001\r7EC056220020BB8\rPRIVATE"
    report = await run(extended)
    assert report["status"] == "ok"
    assert report["values"]["soc"] == 60
    assert report["values"]["range"] == 140
    assert report["values"]["soh"] == 90
    if extended:
        assert report["values"]["hv_current"] == -12.5
        assert report["values"]["hv_voltage"] == 400
        assert report["values"]["battery_temp"] == 21
        assert report["values"]["soc_lbc"] == 61.5
        assert report["values"]["lbc_current"] == -12.5
        assert report["flow_control"] == "restored"
        assert [x["cmd"] for x in report["transcript"]][-8:] == [
            "ATSH79B",
            "ATCRA7BB",
            "ATFCSH79B",
            "ATFCSD300010",
            "ATFCSM1",
            "2101",
            "2104",
            "ATFCSM0",
        ]
    else:
        assert "flow_control" not in report
    assert report["values"]["odometer"] == 12345
    assert ("soc_lbc" in report["values"]) == extended
    assert "PRIVATE" not in json.dumps(report) and "7E8056220020001" not in json.dumps(report)
    requests = [r["cmd"] for r in report["transcript"] if not r["cmd"].startswith("AT")]
    assert len(set(requests)) == len(requests) == (14 if extended else 8)
    assert set(requests) <= {
        "222002",
        "220207",
        "222006",
        "2270D7",
        "22703C",
        "22700C",
        "223206",
        "223451",
        "223203",
        "223204",
        "222001",
        "2233F2",
        "2101",
        "2104",
    }
    assert report["fff0"] == {"notify": "fff1", "write": "fff2"}
    assert report["disconnect"] == "ok"
    adapter.disconnect.assert_awaited_once()


@pytest.mark.parametrize(
    ("cmd", "reply", "state", "total"),
    [
        ("ATSH743", "?", "ElmCommandError", 1),
        ("ATCRA763", "?", "ElmCommandError", 1),
        ("ATSH743", "NOT OK", "ElmProtocolError", 1),
        ("ATI", "unknown", "unrecognized_adapter", 0),
        ("220207", "NO DATA", "no_data_stop", 1),
        ("220207", "76310", "malformed", 1),
        ("220207", "74B06620207000005", "malformed", 1),
        ("220207", "CAN ERROR", "ElmProtocolError", 1),
        ("220207", "763037F2278", "nrc_stop", 1),
        ("220207", "763037F2233", "nrc_stop", 1),
        ("220207", "763037F2231", "partial", 8),
        ("223206", "7EC1008623206060064", "malformed", 4),
        ("223451", "NO DATA", "partial", 6),
        ("222002", "7EC056220030BB8", "malformed", 5),
        ("222002", "7EC0462200200", "partial", 8),
        ("222002", "7EC056220020000", "partial", 8),
    ],
)
async def test_failures(rig, cmd, reply, state, total):
    adapter, run = rig
    adapter.replies[cmd] = reply
    report = await run()
    assert report["status"] == state
    assert len(report["reads"]) == total
    if cmd.startswith("AT"):
        assert all(r["cmd"].startswith("AT") for r in report["transcript"])
    if cmd == "222002":
        assert "soc" not in report["values"]
    adapter.disconnect.assert_awaited_once()


@pytest.mark.parametrize("stage", ["connect", "start_notify", "write_gatt_char", "disconnect"])
async def test_ble_failure(rig, stage):
    adapter, run = rig
    setattr(adapter, stage, AsyncMock(side_effect=BleakError("private")))
    report = await run()
    assert "private" not in str(report)
    if stage == "disconnect":
        assert report["disconnect"] == "unconfirmed"
    else:
        assert report["status"] == "BleakError"
    adapter.disconnect.assert_awaited_once()


async def test_fff0_required(rig):
    adapter, run = rig
    adapter.services[0].uuid = "other"
    report = await run()
    assert report["status"] == "BleTransportError"
    assert not report["transcript"]
    adapter.disconnect.assert_awaited_once()


@pytest.mark.parametrize("reason", ["timeout", "bms", "cancel", "disconnect"])
async def test_interrupt(rig, monkeypatch, reason):
    adapter, run = rig
    started = asyncio.Event()
    ready = True

    async def hang(*args, **kwargs):
        started.set()
        if reason == "disconnect":
            adapter.on_disconnect(adapter)
        else:
            await asyncio.Event().wait()

    adapter.write_gatt_char = hang
    monkeypatch.setattr(sweep, "SESSION_SECONDS", 0.15)
    task = asyncio.create_task(run(healthy=lambda: ready))
    await asyncio.wait_for(started.wait(), 1)
    if reason == "cancel":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        ready = reason != "bms"
        result = await task
        assert (
            result["status"]
            == {"timeout": "timeout", "bms": "bms_stop", "disconnect": "BleDisconnectedError"}[
                reason
            ]
        )
    adapter.disconnect.assert_awaited_once()


@pytest.mark.parametrize("cmd", ["ATFCSH79B", "ATFCSD300010", "ATFCSM1"])
async def test_no_lbc_without_flow_control(rig, cmd):
    adapter, run = rig
    adapter.replies[cmd] = "?"
    report = await run(True)
    assert report["status"] == "ElmCommandError"
    assert report["not_attempted"] == ["2101", "2104"]
    assert report["flow_control"] == "not_ready"
    assert report["values"]["range"] == 140
    adapter.disconnect.assert_awaited_once()


@pytest.mark.parametrize("reply", ["NO DATA", "7BB102F610100000000", "7BB03610101"])
async def test_lbc_bad_data(rig, reply):
    adapter, run = rig
    adapter.replies["2101"] = reply
    report = await run(True)
    assert report["flow_control"] == "restored"
    assert "soc_lbc" not in report["values"]
    assert "lbc_current" not in report["values"]
    if reply == "NO DATA":
        assert report["not_attempted"] == ["2104"]
    assert report["values"]["soc"] == 60
    adapter.disconnect.assert_awaited_once()


async def test_no_data_after_evc_response(rig):
    adapter, run = rig
    adapter.replies["222002"] = "NO DATA"
    report = await run(True)
    assert report["values"]["soc_lbc"] == 61.5
    assert "soc" not in report["values"]
    assert report["status"] == "partial"
    assert not report["not_attempted"]


async def test_consecutive_silence_stops_even_after_evc_response(rig):
    adapter, run = rig
    adapter.replies["222002"] = adapter.replies["223203"] = "NO DATA"
    report = await run(True)
    assert report["status"] == "no_data_stop"
    assert len(report["reads"]) == 6
    assert "2101" in report["not_attempted"]
    assert "flow_control" not in report


async def test_legacy_replies_cannot_be_used_as_soc(rig):
    adapter, run = rig
    adapter.replies["222002"] = "7EC03415B00"
    report = await run()
    assert "soc" not in report["values"]
    assert report["status"] == "malformed"


async def test_disconnect_after_flow_restore_error(rig):
    adapter, run = rig
    adapter.replies["ATFCSM0"] = "ERROR"
    report = await run(True)
    assert report["status"] == "flow_control_error"
    assert report["flow_control"] == "custom"
    adapter.disconnect.assert_awaited_once()


BATTERY_REPLIES = {k: v for k, v in Adapter.replies.items() if k.startswith("229")}


async def test_battery29(rig):
    from scripts.twingo_replay import decode_report

    adapter, run = rig
    adapter.replies.update(BATTERY_REPLIES)
    adapter.replies["229002"] = (
        "18DAF1DC056290021738\r7BB056290021738\r" + BATTERY_REPLIES["229002"]
    )
    report = await run(probe="battery29")
    assert report["status"] == "ok" and report["protocol"] == "restored"
    assert report["disconnect"] == "ok" and len(report["reads"]) == 12
    assert report["probe_values"]["soc_29"] == 60 and report["probe_values"]["temp_1_c"] == 20
    assert report["probe_values"]["cell_1_v"] == 3.75
    assert report["checks"] == {
        "spread_mv": 7.812,
        "soc_delta_pp": 0,
        "soh_delta_pp": 0,
        "voltage_delta_v": 0,
    }
    assert "1738" not in json.dumps(report)
    assert report["values"].keys().isdisjoint(report["probe_values"])
    cmds = [x["cmd"] for x in report["transcript"]]
    assert cmds[-12:] == [
        "ATSP7",
        "ATCP18",
        "ATSHDADBF1",
        "ATCRA18DAF1DB",
        *BATTERY_REPLIES,
        "ATSP6",
    ]
    assert decode_report(report)["valori"] == report["values"] | report["probe_values"]
    report["transcript"][cmds.index("ATCP18")]["response"] = ["?"]
    assert decode_report(report)["valori"] == report["values"]


@pytest.mark.parametrize(
    ("cmd", "reply", "status"),
    [
        ("ATSP7", "?", "ElmCommandError"),
        ("ATCP18", "?", "ElmCommandError"),
        ("ATSHDADBF1", "NOT OK", "ElmProtocolError"),
        ("ATCRA18DAF1DB", "?", "ElmCommandError"),
        ("229021", "NO DATA", "partial"),
        ("229021", "7BB056290210F00", "malformed"),
        ("229021", "18DAF1DB056290220F00", "malformed"),
        ("229021", "18DAF1DB037F2233", "nrc_stop"),
        ("229021", "18DAF1DB037F2278", "nrc_stop"),
    ],
)
async def test_battery_stop(rig, cmd, reply, status):
    adapter, run = rig
    adapter.replies[cmd] = reply
    result = await run(probe="battery29")
    assert result["status"] == status
    assert result["disconnect"] == "ok"
    assert result["probe_values"] == {}
    assert "229002" in result["not_attempted"]
    if cmd != "ATSP7":
        assert result["protocol"] == "restored"
        assert result["transcript"][-1]["cmd"] == "ATSP6"


async def test_battery_inconsistent(rig):
    adapter, run = rig
    adapter.replies.update(BATTERY_REPLIES)
    adapter.replies["229009"] = "18DAF1DB056290090F06"
    adapter.replies["229002"] = "18DAF1DB056290020000"
    result = await run(probe="battery29")
    assert result["status"] == "partial"
    assert result["checks"]["inconsistent_cells"]
    assert "spread_mv" not in result["checks"]
    assert "soc_29" not in result["probe_values"]


async def test_battery_bms_stop(rig):
    adapter, run = rig
    original = adapter.write_gatt_char
    cmds = []

    async def writer(char, data, response):
        cmds.append(data.decode().strip())
        await original(char, data, response)

    adapter.write_gatt_char = writer
    result = await run(probe="battery29", healthy=lambda: "ATCRA18DAF1DB" not in cmds)
    assert result["status"] == "bms_stop"
    assert result["disconnect"] == "ok" and result["protocol"] == "unconfirmed"
    assert cmds[-1] == "ATCRA18DAF1DB"


async def test_charging11(rig):
    from scripts.twingo_replay import decode_report

    adapter, run = rig
    adapter.replies.update(
        {
            "22504A": "7930562504A6590",
            "225017": "7930462501701",
            "225026": "7930462502632",
            "222001": "793056220010E10",
        }
    )
    result = await run(probe="charging11")
    assert len(result["reads"]) == 11 and result["status"] == "ok"
    assert result["probe_values"] == {
        "mains_w": 6000,
        "phase1_a": 25,
        "pilot_pct": 25,
        "mains_type": 1,
    }
    assert result["checks"] == {"dc_w_signed": -5000}
    assert "ATSP7" not in json.dumps(result)
    assert result["disconnect"] == "ok"
    assert decode_report(result)["valori"] == result["values"] | result["probe_values"]
    assert "rack_temp" not in decode_report(result)["valori"]


@pytest.mark.parametrize(
    ("probe", "extended"), [("battery29", True), ("charging11", True), ("other", False)]
)
async def test_reject_bad_plan(rig, probe, extended):
    adapter, run = rig
    with pytest.raises(ValueError):
        await run(probe=probe, extended=extended)
    assert not adapter.is_connected


async def test_restore_failure(rig):
    adapter, run = rig
    original = adapter.write_gatt_char

    async def writer(char, data, response):
        if data.strip() == b"ATSP7":
            adapter.replies["ATSP6"] = "?"
        await original(char, data, response)

    adapter.write_gatt_char = writer
    result = await run(probe="battery29")
    assert result["status"] == "ElmCommandError"
    assert result["protocol"] == "unconfirmed"
    assert result["disconnect"] == "ok"
    assert result["transcript"][-1] == {"cmd": "ATSP6", "response": ["?"]}


async def test_timeout_during_battery(rig):
    adapter, run = rig
    original = adapter.write_gatt_char

    async def writer(char, data, response):
        if data.strip() == b"229021":
            raise TimeoutError
        await original(char, data, response)

    adapter.write_gatt_char = writer
    result = await run(probe="battery29")
    assert result["status"] == "timeout"
    assert result["protocol"] == "unconfirmed"
    assert result["disconnect"] == "ok"
    assert result["transcript"][-1]["cmd"] == "ATCRA18DAF1DB"


@pytest.mark.parametrize(("probe", "size"), [("cells29", 14), ("quick29", 9)])
async def test_lbc_plans_and_replay(rig, probe, size):
    from scripts.twingo_replay import decode_report

    adapter, run = rig
    report = await run(probe=probe)
    assert report["status"] == "ok" and report["protocol"] == "restored"
    assert report["checks"]["spread_mv"] == 7.812
    assert report["checks"]["soc_delta_pp"] == 0
    assert report["timestamps"]["spread_mv"] == report["timestamps"]["cell_max_v"]
    assert report["probe_values"].keys() <= report["timestamps"].keys()
    assert decode_report(report)["valori"] == report["values"] | report["probe_values"]
    cmds = adapter.commands
    assert cmds.count("ATSP7") == 1 and cmds[-1] == "ATSP6"
    assert cmds.count("ATCRA18DAF1DB") == 1
    requests = [item["request"] for item in report["reads"]]
    assert len(set(requests)) == len(requests) == size
    if probe == "quick29":
        assert requests == ["223451", "222002", *BATTERY_REPLIES]
        assert "ATSH743" not in cmds and "ATSH75A" not in cmds
    else:
        assert requests == [
            "222002",
            "229021",
            "229002",
            "229009",
            "229007",
            "229022",
            "229023",
            "229024",
            "229025",
            "229026",
            "229131",
            "229132",
            "229133",
            "229134",
        ]
        assert report["probe_values"]["temp_4_c"] == 22
        assert report["probe_values"]["cell_6_v"] == 3842 / 1024
    adapter.disconnect.assert_awaited_once()


@pytest.mark.parametrize(
    ("request_id", "response", "skipped"),
    [
        ("229022", "18DAF1DB037F2231", {"229023", "229024", "229025", "229026"}),
        ("229024", "18DAF1DB05629024FFFF", {"229025", "229026"}),
        ("229132", "18DAF1DB056291320000", {"229133", "229134"}),
        ("229132", "NO DATA", {"229133", "229134"}),
        (
            "229021",
            "NO DATA",
            {
                "229002",
                "229009",
                "229007",
                "229022",
                "229023",
                "229024",
                "229025",
                "229026",
                "229131",
                "229132",
                "229133",
                "229134",
            },
        ),
    ],
)
async def test_cells_stop_series(rig, request_id, response, skipped):
    adapter, run = rig
    adapter.replies[request_id] = response
    report = await run(probe="cells29")
    assert report["status"] == "partial"
    assert report["protocol"] == "restored" and report["disconnect"] == "ok"
    assert set(report["not_attempted"]) == skipped
    assert skipped.isdisjoint(adapter.commands)
    assert adapter.commands.count(request_id) == 1


async def test_cells_guard_interrupts_without_further_commands(rig):
    adapter, run = rig
    report = await run(probe="cells29", healthy=lambda: "229023" not in adapter.commands)
    assert report["status"] == "bms_stop"
    assert adapter.commands[-1] == "229023"
    assert report["protocol"] == "unconfirmed"
    assert report["disconnect"] == "ok"


async def test_cells_reject_contradictory_later_cell(rig):
    from custom_components.obd_ble.twingo import _fresh_samples

    adapter, run = rig
    adapter.replies["229026"] = "18DAF1DB056290260F05"
    report = await run(probe="cells29")
    assert report["status"] == "partial"
    assert report["checks"]["inconsistent_cells"]
    assert report["probe_values"]["cell_6_v"] == 3845 / 1024
    assert "spread_mv" not in report["checks"]
    assert not any(key.startswith("cell_") for key in report["timestamps"])
    assert _fresh_samples(report).keys() == {
        "soc",
        "soc_29",
        "temp_1_c",
        "temp_2_c",
        "temp_3_c",
        "temp_4_c",
    }


@pytest.mark.parametrize(("code", "label"), [(1, "ac_single"), (2, "ac_three")])
async def test_charging29_routes_and_current_sign(rig, code, label):
    from custom_components.obd_ble.twingo import _fresh_samples
    from scripts.twingo_replay import decode_report

    adapter, run = rig
    adapter.replies["222001"] = "793056220010E10"
    adapter.replies["225017"] = f"79304625017{code:02X}"
    # A positive 12.5 A on the LBC must not be changed to match the EVC sign.
    adapter.replies["22900D"] = "18DAF1DB0762900D0000BD74"
    report = await run(probe="charging29")
    assert report["status"] == "ok" and report["protocol"] == "restored"
    assert report["disconnect"] == "ok"
    assert [r["request"] for r in report["reads"]] == [
        "222002",
        "223203",
        "223451",
        "223204",
        "223206",
        "22504A",
        "225017",
        "225026",
        "222001",
        "22500D",
        "229002",
        "229003",
        "229005",
        "22900D",
    ]
    assert [cmd for cmd in adapter.commands if cmd.startswith("ATCRA")] == [
        "ATCRA7EC",
        "ATCRA793",
        "ATCRA18DAF1DB",
    ]
    assert adapter.commands[-1] == "ATSP6"
    assert report["charging"]["mains_type"] == label
    assert report["charging"]["mains_present"] == 1
    assert report["charging"]["phase1_a"] == 25
    assert report["checks"]["dc_w_signed"] == -5000
    assert report["checks"]["lbc_dc_w_signed"] == 5000
    assert report["checks"]["lbc_minus_evc_abs_a"] == 0
    assert report["checks"]["lbc_minus_evc_v"] == 0
    assert report["checks"]["soh_delta_pp"] == 0
    assert report["checks"]["soc_delta_pp"] == 0
    assert _fresh_samples(report) == report["values"] | {"soc_29": 60, "soh_29": 90, "pack_v": 400}
    assert set(report["diagnostic_timestamps"]) == {
        "mains_type",
        "mains_w",
        "mains_present",
        "phase1_a",
        "pilot_pct",
        "pack_current_a",
    }
    assert decode_report(report)["valori"] == report["values"] | report["probe_values"]
    assert report["not_attempted"] == []
    adapter.disconnect.assert_awaited_once()


@pytest.mark.parametrize(
    ("cmd", "reply", "absent"),
    [
        ("22900D", "18DAF1DB0762900DFFFFFFFF", "pack_current_a"),
        ("22900D", "18DAF1DB0562900DBB80", "pack_current_a"),
        ("22900D", "18DAF1DB037F2231", "pack_current_a"),
        ("22500D", "7930462500DFF", "mains_present"),
        ("22504A", "7930562504AFFFF", "mains_w"),
        ("22504A", "NO DATA", "mains_w"),
        ("223204", "NO DATA", "hv_current"),
        ("223203", "NO DATA", "hv_voltage"),
    ],
)
async def test_charging29_only_local_pairs(rig, cmd, reply, absent):
    adapter, run = rig
    adapter.replies["222001"] = "793056220010E10"
    adapter.replies[cmd] = reply
    r = await run(probe="charging29")
    assert r["status"] == "partial"
    assert r["protocol"] == "restored" and r["disconnect"] == "ok"
    assert absent not in r["values"] | r["probe_values"]
    assert absent not in r["timestamps"] | r["diagnostic_timestamps"]
    assert ("dc_w_signed" in r["checks"]) == (not absent.startswith("hv_"))
    assert ("lbc_dc_w_signed" in r["checks"]) == (absent != "pack_current_a")
    if cmd == "22504A" and reply == "NO DATA":
        assert r["charging"]["mains_w"] is None
        assert set(r["not_attempted"]) == {"225017", "225026", "222001", "22500D"}


async def test_charging29_no_power_when_samples_too_far_apart(rig):
    adapter, run = rig
    adapter.replies["222001"] = "793056220010E10"
    r = await run(probe="charging29")
    r["timestamps"]["hv_current"] = "2024-01-01T10:00:00+00:00"
    r["timestamps"]["hv_voltage"] = "2024-01-01T10:00:06+00:00"
    r["diagnostic_timestamps"]["pack_current_a"] = "2024-01-01T10:00:07+00:00"
    r["timestamps"]["pack_v"] = "2024-01-01T10:00:00+00:00"
    sweep._evaluate_probe(r)
    assert "dc_w_signed" not in r["checks"]
    assert "lbc_dc_w_signed" not in r["checks"]
    assert r["charging"]["evc_power_omitted"] == r["charging"]["lbc_power_omitted"] == "sample_gap"


@pytest.mark.parametrize("cut", ["22504A", "229005"])
async def test_charging29_stop_when_jk_stalls(rig, cut):
    adapter, run = rig
    adapter.replies["222001"] = "793056220010E10"
    report = await run(probe="charging29", healthy=lambda: cut not in adapter.commands)
    assert report["status"] == "bms_stop"
    assert adapter.commands[-1] == cut and report["disconnect"] == "ok"
    assert "lbc_dc_w_signed" not in report["checks"]
    adapter.disconnect.assert_awaited_once()


async def test_charging29_zero_power_is_not_missing(rig):
    adapter, run = rig
    adapter.replies.update(
        {
            "222001": "793056220010C80",
            "22504A": "7930562504A4E20",
            "22900D": "18DAF1DB0762900D0000BB80",
            "223204": "7EC056232048000",
        }
    )
    report = await run(probe="charging29")
    assert report["charging"]["mains_w"] == 0
    assert report["checks"]["dc_w_signed"] == report["checks"]["lbc_dc_w_signed"] == 0
    assert report["charging"]["verified"] is False


async def test_parked_charger_only_keeps_ac_measurements(rig):
    adapter, _ = rig
    adapter.replies.update(
        {
            "222001": "793056220010DF0",
            "222002": "NO DATA",
            "229002": "18DAF1DB037F2231",
            "229003": "18DAF1DB037F2231",
            "229005": "18DAF1DB037F2231",
            "22900D": "18DAF1DB037F2231",
        }
    )
    link = BleSerialTransport(AsyncMock(return_value=object()))
    report = await sweep.run_sweep(
        link, extended=False, healthy=lambda: True, probe="charging29", parked_charging=True
    )
    assert report["values"] == {}
    assert report["status"] == "partial"
    assert report["charging"]["phase1_a"] == 23
    assert report["charging"]["mains_w"] == 6000
    assert report["disconnect"] == "ok" and report["protocol"] == "restored"
