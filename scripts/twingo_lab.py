"""Esporta la risposta JSON del servizio twingo_lab o crea un esempio sintetico."""

from argparse import ArgumentParser
from datetime import UTC, datetime
from json import dumps, loads
from pathlib import Path
from sys import path

path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "obd_ble"))
from lab_report import checkpoint, iso, mark, new_run, observe, packet, summary


def simulate():
    """Synthetic packets, including a cache that outlives the radio signal."""
    data = {"schema": 1, "origin": "SIMULAZIONE · dati sintetici", "runs": [], "sessions": []}
    start = datetime(2000, 1, 1, tzinfo=UTC).timestamp()
    for model, phase, limit in [
        ("nessuno", "baseline", 0),
        ("veepeak", "passive", 1800),
        ("vgate_icar_pro_2s", "passive", 900),
        ("vgate_icar_pro_2s", "integrated", 1800),
        ("vgate_icar_pro_2s", "charge", 3600),
        ("vgate_icar_pro_2s", "wake", 300),
    ]:
        run = new_run(phase, model, start, start, "manual")
        data["runs"].append(run)
        end = {"charge": 3600, "wake": 1800}.get(phase, 86400)
        for t in range(0, end + 1, 5):
            now = start + t
            if phase == "wake" and t == 600:
                mark(run, "A", now)
            if t < limit or (phase == "wake" and 605 <= t < 720):
                packet(run, "proxy", now, -65, str(t // 120), False)
            proxy = {"scanning": True, "free": 1, "slots": 1}
            jk = {"reported": iso(now), "healthy": True, "age_s": 0}
            signals = {
                "soc": {"at": iso(now), "value": 30 + (t // 180 if phase == "charge" else 0)}
            }
            observe(run, now, proxy, True, jk, signals)
            cache = {"present": bool(limit and t < limit + 600), "age_s": None}
            if cache["present"]:
                cache["age_s"] = max(0, t - limit + 5)
            checkpoint(run, now, proxy, True, cache, jk, signals, final=t == end)
        start += 86400
    return data


def main():
    parser = ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--simulate", action="store_true")
    source.add_argument("--input", type=Path, help="Risposta JSON, anche con service_response")
    parser.add_argument("--out", type=Path, required=True, help="Prefisso dei due file")
    args = parser.parse_args()
    if args.simulate:
        data = simulate()
    else:
        obj = loads(args.input.read_text(encoding="utf-8"))
        obj = obj.get("service_response", obj)
        data = obj.get("report", obj)
        if data.get("schema") != 1 or not data.get("origin"):
            parser.error("Formato di collaudo non riconosciuto")
    md = summary(data)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    targets = [Path(str(args.out) + ext) for ext in (".json", ".md")]
    if any(p.exists() for p in targets):
        parser.error("Destinazione esistente, scegliere un altro prefisso")
    for p, body in zip(
        targets, (dumps(data, ensure_ascii=False, indent=2) + "\n", md), strict=True
    ):
        with p.open("x", encoding="utf-8") as f:
            f.write(body)
        print(p)


if __name__ == "__main__":
    main()
