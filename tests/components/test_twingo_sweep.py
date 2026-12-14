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
    monkeypatch.setattr("bleak.BleakClient", lambda *args, **kwargs: adapter)
    monkeypatch.setattr(sweep, "GAP_SECONDS", 0)
    monkeypatch.setattr(sweep, "GUARD_SECONDS", 0.005)

    async def run(extended=False, healthy=lambda: True):
        transport = BleSerialTransport(AsyncMock(return_value=object()))
        return await sweep.run_sweep(transport, extended=extended, healthy=healthy)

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
            transport = adapter.notify.__self__
            transport._on_disconnect(adapter)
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
