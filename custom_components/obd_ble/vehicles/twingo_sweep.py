"""One stationary, read-only Twingo sweep. No HA or scanner dependency."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime

from bleak.exc import BleakError

from ..elm.elm327 import Elm327, ElmError, NoDataError
from ..elm.obd import NegativeResponseError, ObdDecodeError, ObdSession, parse_frame_line
from ..elm.transport import BleSerialTransport, BleTransportError
from .renault_twingo import EVC, LBC, STANDARD, TWINGO

SESSION_SECONDS = 40
CLOSE_SECONDS = 4
COMMAND_SECONDS = 3
GAP_SECONDS = 0.25
GUARD_SECONDS = 1.0

# Physical addressing only. Review this allowlist independently of the decoders.
READS = {
    (0x743, 0x763): {"220207", "222006"},
    (0x7E4, 0x7EC): {"223451", "223206", "222002", "223203", "223204", "222001", "2233F2"},
    (0x75A, 0x77E): {"2270D7", "22703C", "22700C"},
    (0x79B, 0x7BB): {"2101", "2104"},
}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _transcript(elm: Elm327) -> list[dict]:
    """Keep diagnostic frames, never arbitrary adapter text or other CAN IDs."""
    log = []
    rx = None
    for cmd, raw in elm.transcript:
        if cmd.startswith("ATCRA"):
            rx = int(cmd[5:], 16)
        lines = []
        for line in raw.removesuffix(">").splitlines():
            line = line.strip().upper()
            if not line or line == cmd:
                continue
            if ((frame := parse_frame_line(line)) and frame[0] == rx) or re.fullmatch(
                r"OK|[?]|NO DATA|CAN ERROR|UNABLE TO CONNECT|STOPPED|BUS BUSY|"
                r"BUFFER FULL|(?:ELM327|STN[0-9]{4}) V?[0-9.]{1,8}|[0-9]{1,2}[.][0-9]{1,2}V",
                line,
            ):
                lines.append(line)
            else:
                lines.append("[omesso]")
        log.append({"cmd": cmd, "response": lines[:12]})
    return log


async def _read(
    transport: BleSerialTransport,
    elm: Elm327,
    report: dict,
    extended: bool,
    healthy: Callable[[], bool],
) -> None:
    report["stage"] = "gatt"
    async with asyncio.timeout(12):
        await transport.connect(single_fff0=True)
    report["fff0"] = transport.characteristics
    report["stage"] = "elm"
    await elm.initialize()
    identity = await elm.command("ATI")
    if not any(re.search(r"ELM327|STN[0-9]{4}", s, re.I) for s in identity):
        report["status"] = "unrecognized_adapter"
        return
    voltage = await elm.voltage()
    if voltage is not None and 6 <= voltage <= 18:
        report["adapter_voltage"] = voltage
        report["timestamps"]["adapter_voltage"] = _now()

    session = ObdSession(elm, strict=True)
    signals = TWINGO.pids if extended else STANDARD
    report["stage"] = "obd"
    silent = 0
    for header in TWINGO.headers:
        responded = False
        groups = {}
        for pid in signals:
            if pid.tx_header == header:
                key = (pid.tx_header, pid.rx_header, pid.mode, pid.pid, pid.pid_bytes)
                groups.setdefault(key, []).append(pid)
        for (tx, rx, mode, number, width), fields in groups.items():
            request = f"{mode:02X}{number:0{width * 2}X}"
            if request not in READS.get((tx, rx), ()) or len(report["reads"]) >= 14:
                raise ValueError("Richiesta non consentita")
            await asyncio.sleep(GAP_SECONDS)
            if not healthy():
                report["status"] = "bms_stop"
                return
            if (tx, rx) == LBC and "flow_control" not in report:
                # The ELM default response address (RX - 8) is wrong for 7BB.
                # Program only the adapter, after a strict receive filter.
                await session.select_header(tx, rx)
                report["flow_control"] = "not_ready"
                for cmd in ("ATFCSH79B", "ATFCSD300010", "ATFCSM1"):
                    if await elm.command(cmd, timeout=COMMAND_SECONDS) != ["OK"]:
                        report["status"] = "flow_control_error"
                        return
                report["flow_control"] = "custom"
                if not healthy():
                    report["status"] = "bms_stop"
                    return
            row = {
                "tx": f"{tx:03X}",
                "rx": f"{rx:03X}",
                "request": request,
                "at": _now(),
                "status": "incomplete",
            }
            report["reads"].append(row)
            try:
                payload = await session.query(
                    mode,
                    number,
                    pid_bytes=width,
                    tx_header=tx,
                    rx_header=rx,
                    timeout=COMMAND_SECONDS,
                )
            except NoDataError:
                row["status"] = "no_data"
                silent += 1
                if len(report["reads"]) == 1 or silent >= 2:
                    report["status"] = "no_data_stop"
                    return
                # One unsupported DID on a responding EVC need not suppress
                # all other measurements. Two consecutive silences still stop.
                if (tx, rx) == EVC and responded:
                    continue
                break
            except NegativeResponseError as err:
                silent = 0
                row["status"] = f"NRC_{err.nrc:02X}"
                if err.nrc not in (0x11, 0x12, 0x31):
                    report["status"] = "nrc_stop"
                    return
                continue
            except ObdDecodeError:
                row["status"] = "malformed"
                report["status"] = "malformed"
                return
            silent = 0
            responded = True
            row.update(status="ok", payload=payload.hex().upper())
            for field in fields:
                try:
                    value = field.decode(payload)
                except (ValueError, IndexError):
                    row["status"] = "invalid_signal"
                    row.setdefault("rejected", []).append(field.key)
                else:
                    report["values"][field.key] = value
                    report["timestamps"][field.key] = _now()
    report["status"] = (
        "ok"
        if len(report["values"]) == len(signals)
        else "partial"
        if report["values"]
        else "no_values"
    )


async def run_sweep(
    transport: BleSerialTransport, *, extended: bool, healthy: Callable[[], bool]
) -> dict:
    """Always release the client, including on cancellation and setup failure."""
    elm = Elm327(transport)
    report = {
        "started": _now(),
        "extended": extended,
        "verified": False,
        "values": {},
        "timestamps": {},
        "reads": [],
        "stage": "preflight",
        "status": "bms_stop",
        "disconnect": "not_started",
    }
    if not healthy():
        return report

    async def read_and_restore() -> None:
        await _read(transport, elm, report, extended, healthy)
        # No new commands after cancellation, transport failure or BMS stop.
        if report.get("flow_control") == "custom" and healthy() and transport.is_connected:
            if await elm.command("ATFCSM0", timeout=COMMAND_SECONDS) == ["OK"]:
                report["flow_control"] = "restored"
            else:
                report["status"] = "flow_control_error"

    worker = asyncio.create_task(read_and_restore())
    try:
        async with asyncio.timeout(SESSION_SECONDS):
            while not worker.done():
                await asyncio.wait({worker}, timeout=GUARD_SECONDS)
                if not healthy():
                    report["status"] = "bms_stop"
                    break
            else:
                await worker
    except TimeoutError:
        report["status"] = "timeout"
    except (BleakError, BleTransportError, ElmError, OSError, ValueError) as err:
        report["status"] = type(err).__name__
    finally:
        if not worker.done():
            worker.cancel()
        try:
            await asyncio.gather(worker, return_exceptions=True)
        finally:
            try:
                async with asyncio.timeout(CLOSE_SECONDS):
                    await transport.disconnect(strict=True)
                report["disconnect"] = "ok"
            except Exception:
                report["disconnect"] = "unconfirmed"
            report["transcript"] = _transcript(elm)
            report["finished"] = _now()
            signals = TWINGO.pids if extended else STANDARD
            attempted = {r["request"] for r in report["reads"]}
            report["not_attempted"] = sorted(
                {f"{p.mode:02X}{p.pid:0{p.pid_bytes * 2}X}" for p in signals} - attempted
            )
    return report
