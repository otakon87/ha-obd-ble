"""Ricalcola localmente i dati della prova da un JSON diagnostico. Nessuna radio."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "obd_ble"))

from elm.elm327 import ElmError
from elm.obd import assemble_isotp_messages, extract_payload, parse_frame_line
from vehicles.renault_twingo import CANDIDATES, PROBES, STANDARD


def decode_report(document: dict) -> dict:
    """Usa esclusivamente i frame del registro per le sorgenti ancora presenti."""
    data = document.get("data", document)
    report = data.get("last_test", data.get("test", data))
    if not report or not report.get("transcript") or not report.get("reads"):
        raise ValueError("Il JSON non contiene una prova OBD con trascrizione")
    routes = {}
    for p in STANDARD + CANDIDATES + PROBES[report.get("probe", "none")]:
        request = f"{p.mode:02X}{p.pid:0{p.pid_bytes * 2}X}"
        route = f"{p.tx_header:03X}", f"{p.rx_header:03X}", request
        routes.setdefault(route, []).append(p)
    frames = {}
    tx = rx = priority = None
    protocol = "ATSP6"
    for entry in report["transcript"]:
        cmd = entry["cmd"]
        lines = entry["response"]
        if cmd.startswith(("ATSP", "ATZ")):
            protocol = cmd if lines == ["OK"] else None
            tx = rx = priority = None
        elif cmd.startswith("ATCP"):
            priority = cmd[4:] if lines == ["OK"] and protocol == "ATSP7" else None
            tx = rx = None
        elif cmd.startswith("ATSH"):
            tx = rx = None
            if lines == ["OK"]:
                if protocol == "ATSP6" and len(cmd) == 7:
                    tx = cmd[4:]
                elif protocol == "ATSP7" and priority and len(cmd) == 10:
                    tx = priority + cmd[4:]
        elif cmd.startswith("ATCRA"):
            rx = cmd[5:] if lines == ["OK"] else None
        elif (route := (tx, rx, cmd)) in routes:
            if route in frames:
                raise ValueError("Richiesta duplicata nella trascrizione")
            frames[route] = [
                f for line in lines if (f := parse_frame_line(line, extended=protocol == "ATSP7"))
            ]
    values = {}
    rejected = []
    skipped = []
    for row in report["reads"]:
        route = row["tx"], row["rx"], row["request"]
        if route not in routes:
            skipped.append(row["request"])
            continue
        if row["status"] not in ("ok", "invalid_signal"):
            rejected.append(row["request"])
            continue
        for pid in routes[route]:
            messages = assemble_isotp_messages(frames.get(route, []), pid.rx_header)
            try:
                payload = extract_payload(messages, pid.mode, pid.pid, pid.pid_bytes)
                values[pid.key] = pid.decode(payload)
            except (ElmError, ValueError, IndexError):
                rejected.append(pid.key)
    return {"valori": values, "scartati": rejected, "fuori_profilo": skipped}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        print(
            json.dumps(decode_report(json.loads(args.file.read_text(encoding="utf-8"))), indent=2)
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        parser.error(f"File o formato non valido ({type(error).__name__})")
