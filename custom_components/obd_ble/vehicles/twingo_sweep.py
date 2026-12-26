"""One bounded, read-only Twingo sweep. No HA or scanner dependency."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime

from bleak.exc import BleakError

from ..elm.adapters import VEEPEAK
from ..elm.elm327 import Elm327, ElmError, NoDataError
from ..elm.obd import NegativeResponseError, ObdDecodeError, ObdSession, parse_frame_line
from ..elm.transport import BleSerialTransport, BleTransportError, GuardStopped
from .renault_twingo import (
    BCB,
    CELL_KEYS,
    CHARGING_PROBES,
    EVC,
    LBC,
    LBC29,
    PEB,
    PROBES,
    SOURCES,
    SPREAD,
    TDB,
    plan,
)

SESSION_SECONDS = 40
CLOSE_SECONDS = 4
COMMAND_SECONDS = 3
GAP_SECONDS = 0.25
GUARD_SECONDS = 1.0
FOLLOW_UPS = frozenset((*range(0x9022, 0x9027), *range(0x9132, 0x9135)))

# Physical addressing only. Review this allowlist independently of the decoders.
READS = {
    (0x743, 0x763): {"220207", "222006"},
    (0x7E4, 0x7EC): {"223451", "223206", "222002", "223203", "223204", "222001", "2233F2"},
    (0x75A, 0x77E): {"2270D7", "22703C", "22700C"},
    (0x18DADBF1, 0x18DAF1DB): {
        "229021",
        "229022",
        "229023",
        "229024",
        "229025",
        "229026",
        "229132",
        "229133",
        "229134",
        "229002",
        "229003",
        "229005",
        "22900D",
        "229131",
        "229009",
        "229007",
    },
    (0x792, 0x793): {"22504A", "225017", "225026", "222001", "22500D"},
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
            if (
                (frame := parse_frame_line(line, extended=rx is not None and rx > 0x7FF))
                and frame[0] == rx
            ) or re.fullmatch(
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
    session: ObdSession,
    signals: tuple,
    healthy: Callable[[], bool],
    retry: Callable[[], bool] | None,
) -> None:
    report["stage"] = "gatt"
    transport.discovery_only = report["probe"] == "gatt"
    await transport.connect_guarded(healthy, retry)
    if transport.discovery_only:
        report["status"] = "ok"
        return
    if transport.layout and transport.layout.key == VEEPEAK:
        report["fff0"] = transport.characteristics
    report["stage"] = "elm"
    if report["probe"] != "adapter":
        await elm.initialize()
    identity = await elm.identify()
    if not identity:
        report["status"] = "unrecognized_adapter"
        return
    report["adapter"]["identity"] = identity
    voltage = await elm.voltage()
    if voltage is not None and 6 <= voltage <= 18:
        report["adapter_voltage"] = voltage
        report["timestamps"]["adapter_voltage"] = _now()

    if report["probe"] == "adapter":
        report["status"] = "ok"
        return
    probe_keys = {p.key for p in PROBES[report["probe"]]}
    report["stage"] = "obd"
    battery = report["probe"] == "battery29"
    silent = 0
    for header in dict.fromkeys(p.tx_header for p in signals):
        if battery and header == TDB[0]:
            # The two main ECUs yielded no usable observation. Avoid waking others.
            if not report["values"] and not report["probe_values"]:
                report["status"] = "no_values"
                return
            if not healthy():
                report["status"] = "bms_stop"
                return
            if not transport.is_connected:
                raise BleTransportError("BLE disconnected before protocol restore")
            # One explicit transition back to standard CAN, never retry on failure.
            report["protocol"] = "unconfirmed"
            await session.restore_standard()
            report["protocol"] = "restored"
        responded = False
        accepted: set[int] = set()
        groups = {}
        for pid in signals:
            if pid.tx_header == header:
                key = (pid.tx_header, pid.rx_header, pid.mode, pid.pid, pid.pid_bytes)
                groups.setdefault(key, []).append(pid)
        for (tx, rx, mode, number, width), fields in groups.items():
            request = f"{mode:02X}{number:0{width * 2}X}"
            if request not in READS.get((tx, rx), ()) or len(report["reads"]) >= 14:
                raise ValueError("Richiesta non consentita")
            # A rejected sample ends only its own series of optional DIDs.
            if report["probe"] == "cells29" and number in FOLLOW_UPS and number - 1 not in accepted:
                continue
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
            if (tx, rx) in (LBC29, BCB):
                await session.select_header(tx, rx)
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
                if battery:
                    # An isolated NO DATA skips that ECU. Never retry a silent
                    # route or continue after two consecutive silent requests.
                    if silent >= 2:
                        report["status"] = (
                            "partial"
                            if report["values"] or report["probe_values"]
                            else "no_data_stop"
                        )
                        return
                    break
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
                if (report["parked_charging"] and len(report["reads"]) == 1) or err.nrc not in (
                    0x11,
                    0x12,
                    0x31,
                ):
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
                    if field.key in probe_keys:
                        report["probe_values"][field.key] = value
                        if field.key in SOURCES:
                            report["timestamps"][field.key] = _now()
                        else:
                            report.setdefault("diagnostic_timestamps", {})[field.key] = _now()
                    else:
                        report["values"][field.key] = value
                        report["timestamps"][field.key] = _now()
            if report["parked_charging"] and (tx, rx) == BCB:
                extra = report["probe_values"]
                if (
                    extra.get("mains_w", 0) <= 0
                    or extra.get("mains_present") == 0
                    or extra.get("mains_type") in (0, 3)
                ):
                    report["status"] = "charge_unconfirmed"
                    return
            if row["status"] == "ok":
                accepted.add(number)
    report["status"] = (
        "ok"
        if len(report["values"]) + len(report.get("probe_values", {})) == len(signals)
        else "partial"
        if report["values"] or report.get("probe_values")
        else "no_values"
    )


def _battery_summary(report: dict, signals: tuple) -> None:
    """Summarise this attempt only, excluding adapter voltage and old values."""
    accepted = set(report["timestamps"]) - {"adapter_voltage", SPREAD.key}
    counts = {}
    for name, (tx, _) in (("EVC", EVC), ("LBC", LBC29), ("TDB", TDB), ("PEB", PEB)):
        rows = [r for r in report["reads"] if r["tx"] == f"{tx:03X}"]
        counts[name] = {
            "attempted": len(rows),
            "valid": sum(p.tx_header == tx and p.key in accepted for p in signals),
            "no_data": any(r["status"] == "no_data" for r in rows),
        }
    if report["status"] == "partial" and not accepted:
        report["status"] = report["vehicle"]["status"] = "no_values"
    report["vehicle"].update(ecus=counts, valid_fields=sorted(accepted))


def _evaluate_probe(report: dict) -> None:
    """Compare only this sweep. No saved state is used for derived readings."""
    extra = report["probe_values"]
    values = report["values"]
    checks = report["checks"] = {}
    if "cell_min_v" in extra and "cell_max_v" in extra:
        spread = SPREAD.compute(extra)
        stamps = report["timestamps"]
        if spread is not None:
            checks[SPREAD.key] = spread
            stamps[SPREAD.key] = max(stamps["cell_min_v"], stamps["cell_max_v"])
        else:
            checks["inconsistent_cells"] = True
            # Retain the raw record for review, suppress contradictory cell samples in HA.
            for key in CELL_KEYS:
                stamps.pop(key, None)
            if report["status"] == "ok":
                report["status"] = "partial"
    for first, second, label in (
        ("soc_29", "soc", "soc_delta_pp"),
        ("soh_29", "soh", "soh_delta_pp"),
        ("pack_v", "peb_voltage", "voltage_delta_v"),
    ):
        if first in extra and second in values:
            checks[label] = round(extra[first] - values[second], 3)
    if report["probe"] in CHARGING_PROBES:
        _evaluate_charging(report)


def _evaluate_charging(report: dict) -> None:
    """Compare near-contemporaneous samples from the same ECU only."""
    samples = report["values"] | report["probe_values"]
    times = report["timestamps"] | report.get("diagnostic_timestamps", {})
    checks = report["checks"]
    summary = report["charging"] = {
        "mains_w": samples.get("mains_w"),
        "mains_type": {0: "unknown", 1: "ac_single", 2: "ac_three", 3: "dc", 4: "ac_two"}.get(
            samples.get("mains_type")
        ),
        "mains_present": samples.get("mains_present"),
        "phase1_a": samples.get("phase1_a"),
        "pilot_pct": samples.get("pilot_pct"),
        "verified": False,
    }
    # Neither a pilot signal nor the sign of a current proves active charging.
    for source, voltage, current, power in (
        ("evc", "hv_voltage", "hv_current", "dc_w_signed"),
        ("lbc", "pack_v", "pack_current_a", "lbc_dc_w_signed"),
    ):
        if voltage not in samples or current not in samples:
            continue
        skew = abs(
            (
                datetime.fromisoformat(times[current]) - datetime.fromisoformat(times[voltage])
            ).total_seconds()
        )
        summary[f"{source}_sample_gap_s"] = round(skew, 3)
        if skew <= 5:
            checks[power] = round(samples[voltage] * samples[current], 2)
        else:
            summary[f"{source}_power_omitted"] = "sample_gap"
    if "pack_v" in samples and "hv_voltage" in samples:
        checks["lbc_minus_evc_v"] = round(samples["pack_v"] - samples["hv_voltage"], 3)
    if "pack_current_a" in samples and "hv_current" in samples:
        checks["lbc_minus_evc_abs_a"] = round(
            abs(samples["pack_current_a"]) - abs(samples["hv_current"]), 3
        )


async def run_sweep(
    transport: BleSerialTransport,
    *,
    extended: bool,
    healthy: Callable[[], bool],
    probe: str = "none",
    parked_charging: bool = False,
    retry: Callable[[], bool] | None = None,
) -> dict:
    """Always release the client, including on cancellation and setup failure."""
    if probe == "gatt" and retry is not None:
        raise ValueError("GATT senza ripetizioni")
    if probe in ("adapter", "gatt") and extended:
        raise ValueError("Adapter check cannot query a vehicle")
    signals = () if probe in ("adapter", "gatt") else plan(extended, probe)
    if parked_charging:
        if probe != "charging29" or retry is not None:
            raise ValueError("A quadro spento è consentita una sola prova di ricarica")
        # Ask the charger first. Keep 11-bit EVC before the 29-bit battery.
        signals = tuple(sorted(signals, key=lambda p: p.tx_header != BCB[0]))
    elm = Elm327(transport)
    session = ObdSession(elm, strict=True)
    report = {
        "started": _now(),
        "adapter": {"selected": transport.model, "attempts": 0, "identity": None},
        "vehicle": {"attempted": False, "verified": False},
        "extended": extended,
        "parked_charging": parked_charging,
        "probe": probe,
        "verified": False,
        "values": {},
        "timestamps": {},
        "reads": [],
        "stage": "preflight",
        "status": "bms_stop",
        "disconnect": "not_started",
    }
    if probe not in ("none", "adapter", "gatt"):
        report["probe_values"] = {}
    if not healthy():
        return report

    async def restore_protocol() -> None:
        if (
            session.extended
            and report.get("protocol") != "unconfirmed"
            and report["status"] != "bms_stop"
            and healthy()
            and transport.is_connected
        ):
            await session.restore_standard()
            report["protocol"] = "restored"

    async def read_and_restore() -> None:
        report["status"] = "running"
        try:
            await _read(transport, elm, report, session, signals, healthy, retry)
        except ElmError:
            await restore_protocol()
            raise
        else:
            await restore_protocol()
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
    except GuardStopped:
        report["status"] = "bms_stop"
    except TimeoutError:
        report["status"] = "timeout"
    except (BleakError, BleTransportError, ElmError, OSError, ValueError) as err:
        transport.authentication_error(err)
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
                report["disconnect"] = "unconfirmed" if transport.cleanup_uncertain else "ok"
            except Exception:
                report["disconnect"] = "unconfirmed"
            report["transcript"] = _transcript(elm)
            if session.extended:
                report["protocol"] = "unconfirmed"
            if probe not in ("none", "adapter", "gatt"):
                _evaluate_probe(report)
            link_error = report["status"] in {
                "BleakError",
                "BleTransportError",
                "BleDisconnectedError",
                "timeout",
                "ElmCommandError",
                "ElmProtocolError",
                "OSError",
            }
            report["adapter"].update(
                attempts=transport.attempts,
                links=transport.links,
                connected_s=round(transport.connected_seconds, 3)
                if transport.links and report["disconnect"] == "ok"
                else None,
                connected_at=transport.connected_at,
                connect_s=transport.connect_s,
                auth=transport.auth,
                pairing_requested=False,
                gatt=transport.gatt,
                error=transport.failure,
                voltage=report.get("adapter_voltage"),
                disconnect=report["disconnect"],
                status=report["status"] if report["stage"] != "obd" or link_error else "ready",
                started=report["started"],
            )
            report["vehicle"].update(
                attempted=bool(report["reads"]),
                requests=len(report["reads"]),
                status=("interrupted" if link_error else report["status"])
                if report["stage"] == "obd"
                else "not_tested",
            )
            if probe == "battery29" and report["stage"] == "obd":
                _battery_summary(report, signals)
            report["finished"] = _now()
            attempted = {(r["tx"], r["request"]) for r in report["reads"]}
            report["not_attempted"] = sorted(
                cmd
                for _, cmd in {
                    (f"{p.tx_header:03X}", f"{p.mode:02X}{p.pid:0{p.pid_bytes * 2}X}")
                    for p in signals
                }
                - attempted
            )
    return report
