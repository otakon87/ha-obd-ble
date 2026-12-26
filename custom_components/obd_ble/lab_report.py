"""Protocollo Twingo. Solo dati, nessun accesso alla radio o a Home Assistant."""

from datetime import UTC, datetime

MINUTES = (0, 5, 10, 15, 20, 30, 45, 60, 120, 360, 720, 1440)
PHASES = ("baseline", "passive", "integrated", "charge", "wake")
EVENTS = {
    "A": "Sblocco",
    "B": "Apertura porta",
    "C": "Quadro acceso",
    "D": "Tentativo GATT",
    "E": "Inizio ricarica",
    "F": "Disconnessione",
}
QUIET = 120  # Finestra di silenzio radio osservato. Nessuna inferenza elettrica.


def iso(ts):
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="milliseconds")


def epoch(stamp):
    return datetime.fromisoformat(stamp).timestamp()


def new_run(phase, model, start, now, reference):
    return {
        "phase": phase,
        "model": model,
        "reference": reference,
        "start": iso(start),
        "armed": iso(now),
        "end": None,
        "samples": [],
        "events": [],
        "interruptions": [],
        "activity": [],
        "radio": {},
        "jk": {"reports_observed": 0, "max_gap_s": None, "invalid": 0},
        "signals": {},
        "proxy_losses": 0,
        "proxy_ok": None,
        "window_start": iso(now),
        "continuous_since": None,
    }


def packet(run, source, ts, rssi, fingerprint, raw):
    # No cached history, names, MACs or advertising payloads in the report.
    if ts < epoch(run["armed"]):
        return
    radio = run["radio"].setdefault(
        source,
        {
            "count": 0,
            "changes": 0,
            "last": None,
            "rssi": None,
            "first": iso(ts),
            "previous_count": 0,
            "previous_changes": 0,
        },
    )
    if radio["last"] and ts < epoch(radio["last"]):
        return
    if "signature" in radio and radio["signature"] != fingerprint:
        radio["changes"] += 1
        radio["last_change"] = iso(ts)
    radio.update(last=iso(ts), rssi=rssi, signature=fingerprint, raw=raw)
    radio["count"] += 1
    for event in reversed(run["events"]):
        if event.get("closed"):
            break
        delta = round(ts - epoch(event["at"]), 3)
        if delta >= 0:
            event.setdefault("first_ble_s", delta)
            if source == "proxy":
                event.setdefault("proxy_ble_s", delta)


def radio_state(run, now):
    last = max((x["last"] for x in run["radio"].values()), default=None)
    since = run["continuous_since"]
    silence = now - max(epoch(since), epoch(last) if last else 0) if since else 0
    if last and 0 <= now - epoch(last) < QUIET:
        return "osservato", "annuncio recente"
    if silence >= QUIET and "proxy" in run["radio"]:
        return "silenzio_osservato", "nessun nuovo annuncio per almeno 120 s"
    return "indeterminato", "osservazione insufficiente o proxy non disponibile"


def mark(run, event, now, initial=None):
    if run["events"]:
        run["events"][-1]["closed"] = iso(now)
    row = {
        "event": event,
        "at": iso(now),
        "initial": initial or radio_state(run, now)[0],
        "errors": [],
        "ecu_hints": [],
        "return_s": None,
        "connect_s": None,
    }
    run["events"].append(row)
    return row


def observe(run, now, proxy, stream, jk, signals):
    previous = run.get("last_tick")
    if previous and (now - epoch(previous) > 25 or now < epoch(previous)):
        run["interruptions"].append([previous, iso(now)])
        run["continuous_since"] = None
        run["incomplete_window"] = True
    run["last_tick"] = iso(now)
    online = proxy["scanning"]
    if run["proxy_ok"] and not online:
        run["proxy_losses"] += 1
    run["proxy_ok"] = online
    if online and stream:
        run["continuous_since"] = run["continuous_since"] or iso(now)
    else:
        run["continuous_since"] = None
        run["incomplete_window"] = True
    j = run["jk"]
    if not jk["healthy"]:
        j["invalid"] += 1
    if (at := jk["reported"]) and at != j.get("last"):
        if j.get("last"):
            gap = round(epoch(at) - epoch(j["last"]), 3)
            j["max_gap_s"] = max(j["max_gap_s"] or 0, gap)
        j["last"] = at
        j["reports_observed"] += 1
    event = run["events"][-1] if run["events"] else None
    for key, reading in signals.items():
        rec = run["signals"].setdefault(key, {"changes": 0, "rises": 0, "samples": 0})
        if not reading or reading == rec.get("last") or epoch(reading["at"]) < epoch(run["armed"]):
            continue
        v = reading["value"]
        rec["samples"] += 1
        rec.setdefault("first", reading)
        rec["min"] = min(rec.get("min", v), v)
        rec["max"] = max(rec.get("max", v), v)
        if "last" in rec and rec["last"]["value"] != v:
            rec["changes"] += 1
            if key in ("dcdc", "ecu") and v == 1:
                rec["rises"] += 1
                rec["last_rise"] = reading["at"]
                if event and epoch(reading["at"]) >= epoch(event["at"]):
                    event["ecu_hints"].append({"signal": key, "at": reading["at"]})
        rec["last"] = reading
    if (
        event
        and event["return_s"] is None
        and radio_state(run, now)[0] == "silenzio_osservato"
        and (event.get("first_ble_s") is not None or event["event"] == "F")
        and now - epoch(event["at"]) >= QUIET
    ):
        event["return_s"] = round(now - epoch(event["at"]), 2)


def checkpoint(run, now, proxy, stream, cache, jk, signals, final=False):
    """No backdating. Missing checkpoints remain empty after a late start or restart."""
    elapsed = round(now - epoch(run["start"]), 3)
    for minute in MINUTES[len(run["samples"]) :]:
        drift = elapsed - 60 * minute
        if drift < 0:
            break
        row = {"minute": minute, "due": iso(epoch(run["start"]) + minute * 60)}
        run["samples"].append(row)
        if drift > 15:
            row["missed"] = True
            continue
        period = now - epoch(run["window_start"])
        radio = {}
        for src, v in run["radio"].items():
            count = v["count"] - v["previous_count"]
            radio[src] = {
                "last": v["last"],
                "last_rssi": v["rssi"],
                "count": count,
                "changes": v["changes"] - v["previous_changes"],
                "raw": v["raw"],
                "received_hz": round(count / period, 5)
                if src == "proxy" and period >= 1 and stream and not run.get("incomplete_window")
                else None,
            }
            v.update(previous_count=v["count"], previous_changes=v["changes"])
        if "proxy" not in radio and stream and period >= 1 and not run.get("incomplete_window"):
            radio["proxy"] = {"count": 0, "changes": 0, "received_hz": 0.0}
        state, reason = radio_state(run, now)
        row.update(
            at=iso(now),
            elapsed_s=elapsed,
            presence=state,
            reason=reason,
            proxy=proxy,
            stream=stream,
            cache=cache,
            radio=radio,
            interval_s=round(period, 2),
            jk=jk | run["jk"],
            signals=signals,
            complete_window=not run.get("incomplete_window", False),
        )
        run.update(window_start=iso(now), incomplete_window=False)
    if final or elapsed >= 86400:
        run["end"] = iso(now)
        run["duration_s"] = elapsed
        run["complete"] = (
            len(run["samples"]) == len(MINUTES)
            and all(not x.get("missed") for x in run["samples"])
            and not run["interruptions"]
            and all(s["complete_window"] and s["stream"] for s in run["samples"])
            and not run["jk"]["invalid"]
        )
        if run["events"]:
            run["events"][-1]["closed"] = iso(now)


def display(value):
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "sì" if value else "no"
    return str(value)


def summary(data):
    lines = [
        "# Collaudo Twingo Electric · " + data["origin"],
        "",
        "**Idoneità permanente da verificare.** Stato energetico indeterminato.",
        "Vgate dichiara circa 34 mA in funzione e 3 mA in standby. Senza misure fisiche "
        "non si possono certificare né l'assorbimento reale né il raggiungimento dei 3 mA.",
        "Presenza e silenzio BLE non dimostrano lo stato delle centraline. "
        "I 15 e i 30 minuti sono ipotesi. La frequenza riguarda i pacchetti ricevuti dal proxy.",
        "",
        "## Confronto delle sessioni manuali",
        "",
        "| Modello | GATT riuscite / tentativi | ELM riconosciuto | Letture valide / eseguite | "
        "Chiusure confermate / sessioni | JK finale irregolare |",
        "|---|---|---|---|---|---|",
    ]
    for model in ("veepeak", "vgate_icar_pro_2s", "auto"):
        items = [x for x in data["sessions"] if x["model"] == model]
        if not items:
            if model != "auto":
                lines.append(f"| {model} | — | — | — | — | — |")
            continue

        def total(key, items=items):
            return sum(x[key] for x in items)

        lines.append(
            f"| {model} | {total('links')} / {total('attempts')} | {total('elm')} | "
            f"{total('valid')} / {total('reads')} | {total('released')} / {len(items)} | "
            f"{sum(x['jk_ok'] is False for x in items)} |"
        )
    for x in data["sessions"]:
        lines.append(
            f"\n{x['at']} · {x['model']} · {x['probe']} · {x['status']} · "
            f"{x['duration_s']} s · collegamento BLE {display(x['adapter'].get('connected_s'))} s "
            f"· slot dopo la prova {x['slot_after']} · "
            f"JK nei 120 s successivi {x.get('post', {}).get('status', '—')}"
        )
    lines.extend(
        [
            "",
            "## Quadro delle osservazioni",
            "",
            "| Modello | Fase | Durata osservata (h) | Ultimo BLE dal proxy (min da T0) | "
            "Variazione SOC (punti) | Ausiliaria min-max (V) | DC/DC, avvii | ECU, attivazioni |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for run in data["runs"]:
        signs = run["signals"]
        soc = signs.get("soc", {})
        delta = (
            round(soc["last"]["value"] - soc["first"]["value"], 3)
            if soc.get("samples", 0) > 1
            else None
        )
        aux = signs.get("aux", {})
        voltage = f"{aux['min']}-{aux['max']}" if aux.get("samples") else None
        last = run["radio"].get("proxy", {}).get("last")
        elapsed = round((epoch(last) - epoch(run["start"])) / 60, 2) if last else None
        end = run["end"] or run.get("last_tick")
        length = round((epoch(end) - epoch(run["armed"])) / 3600, 3) if end else None
        edges = [
            signs[k]["rises"] if signs.get(k, {}).get("samples", 0) > 1 else None
            for k in ("dcdc", "ecu")
        ]
        vals = [run["model"], run["phase"], length, elapsed, delta, voltage, *edges]
        lines.append("| " + " | ".join(display(v) for v in vals) + " |")
    for run in data["runs"]:
        lines.extend(
            [
                "",
                f"## {run['model']} · {run['phase']} · {run['start']}",
                f"Fine {run['end'] or 'in corso'}. Interruzioni {len(run['interruptions'])}. "
                f"Perdite proxy {run['proxy_losses']}. JK, scarto massimo fra riscontri "
                f"{run['jk']['max_gap_s'] or '—'} s, controlli non validi {run['jk']['invalid']}.",
                "",
                "| Min | Ora UTC | BLE osservato | Ultimo pacchetto proxy | RSSI ultimo | "
                "Hz proxy | Variazioni | Cache HA (età s) | Proxy | JK |",
                "|---|---|---|---|---|---|---|---|---|---|",
            ]
        )
        for s in run["samples"]:
            if s.get("missed"):
                lines.append(f"| {s['minute']} | mancato | — | — | — | — | — | — | — | — |")
                continue
            p = s["radio"].get("proxy", {})
            vals = [
                s["minute"],
                s["at"],
                s["presence"],
                p.get("last"),
                p.get("last_rssi"),
                p.get("received_hz"),
                p.get("changes"),
                s["cache"].get("age_s"),
                s["proxy"]["scanning"],
                s["jk"]["healthy"],
            ]
            lines.append("| " + " | ".join(display(v) for v in vals) + " |")
        if run.get("complete") is not None:
            lines.append("\nCopertura delle 24 ore completa · " + display(run["complete"]))
        for minute in (15, 30):
            point = next((s for s in run["samples"] if s["minute"] == minute), {})
            radio = point.get("radio", {}).get("proxy", {})
            evidence = "dati insufficienti"
            if point.get("complete_window") and radio.get("last"):
                age = round(epoch(point["at"]) - epoch(radio["last"]), 1)
                evidence = f"ultimo annuncio dal proxy {age} s prima del controllo"
            lines.append(f"\nIpotesi {minute} minuti · {evidence}. Standby non determinabile.")
        lines.append("\nEventi e segnali disponibili")
        for ev in run["events"]:
            lines.append(
                f"- {EVENTS[ev['event']]} alle {ev['at']}, iniziale {ev['initial']}, "
                f"primo BLE {ev.get('first_ble_s', '—')} s, "
                f"connessione {ev['connect_s'] if ev['connect_s'] is not None else '—'} s, "
                f"silenzio osservato dopo {ev['return_s'] or '—'} s, "
                f"errori {ev['errors'] or '—'}, indizi ECU {len(ev['ecu_hints'])}."
            )
        for k, r in run["signals"].items():
            if r["samples"]:
                lines.append(
                    f"- {k} da {r['first']['value']} a {r['last']['value']}, "
                    f"minimo {r['min']}, massimo {r['max']}, fronti positivi {r['rises']}."
                )
        lines.append(f"- Sessioni BLE di questa integrazione nel periodo {len(run['activity'])}.")
        if run.get("duration_s") and run["duration_s"] > 0:
            hz = round(len(run["activity"]) * 3600 / run["duration_s"], 3)
            lines.append(f"- Sessioni per ora nella finestra {hz}.")
        if run["signals"].get("soc", {}).get("samples", 0) > 1:
            soc = run["signals"]["soc"]
            delta = round(soc["last"]["value"] - soc["first"]["value"], 3)
            lines.append(f"- Variazione SOC osservata {delta} punti percentuali.")
    if trial := data.get("last_trial"):
        lines.extend(
            [
                "",
                "## Ultima prova di ricarica locale",
                "",
                f"Avvio {trial['started']}. Esito {trial['state']}. Soglia LBC {trial['target']}%.",
                f"Primo campione alla soglia o sopra {trial.get('first_at_or_above', '—')}. "
                f"Eccedenza {trial.get('excess_pp', '—')} punti. Nessun comando alla wallbox.",
                f"Attesa a zero watt dal {trial.get('waiting_zero_at', '—')}. "
                f"Fine osservazione {trial.get('finished', '—')}.",
                "",
                "| Ora LBC UTC | LBC % | EVC % | Presa W | A bordo W |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        for row in trial["samples"]:
            fields = ("at", "lbc", "evc", "station_w", "ac_w")
            lines.append("| " + " | ".join(display(row[k]) for k in fields) + " |")
    lines.extend(
        [
            "",
            "## Criteri da valutare manualmente",
            "",
            "Compatibilità BLE, ELM e dati Renault, continuità JK, ingresso in inattività, "
            "risvegli ripetibili e ritorno spontaneo, assenza di anomalie energetiche e "
            "risvegli ECU indesiderati. Dati mancanti = esito indeterminato.",
        ]
    )
    return "\n".join(lines) + "\n"
