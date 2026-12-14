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
    adapter.replies["015B"] = "7E803415BFE\r7EC03415B99\rPRIVATE"
    report = await run(extended)
    assert report["status"] == "ok"
    assert report["values"]["soc"] == 60
    assert report["values"]["hv_current"] == -12.5
    assert report["values"]["hv_voltage"] == 400
    assert report["values"]["odometer"] == 12345
    assert ("soh" in report["values"]) == extended
    assert "PRIVATE" not in json.dumps(report) and "7E803415BFE" not in json.dumps(report)
    requests = [r["cmd"] for r in report["transcript"] if not r["cmd"].startswith("AT")]
    assert len(set(requests)) == len(requests) == (14 if extended else 7)
    assert set(requests) <= {
        "015B",
        "019A",
        "220207",
        "222006",
        "2270D7",
        "22703C",
        "22700C",
        "223206",
        "223451",
        "229002",
        "229003",
        "229012",
        "229013",
        "229014",
    }
    assert report["fff0"] == {"notify": "fff2", "write": "fff1"}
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
        ("220207", "763037F2231", "partial", 7),
        ("019A", "7EC1008419A06006400", "malformed", 4),
        ("015B", "NO DATA", "partial", 6),
        ("015B", "7EC03415C99", "malformed", 3),
        ("015B", "7EC04415B9900", "partial", 7),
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
    if cmd == "015B":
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
