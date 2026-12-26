"""Collaudo locale su richiesta. Nessun client BLE in questo modulo."""

from __future__ import annotations

import hashlib
from copy import deepcopy
from datetime import timedelta
from math import isfinite
from time import monotonic, time

import voluptuous as vol
from habluetooth import get_manager
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store

from .const import CONF_ADAPTER, CONF_PROFILE, DOMAIN
from .elm.adapters import AUTO
from .lab_report import (
    PHASES,
    checkpoint,
    epoch,
    iso,
    mark,
    new_run,
    observe,
    packet,
    radio_state,
    summary,
)
from .vehicles.renault_twingo import TWINGO

SIGNALS = {"soc": "%", "aux": "V", "dcdc": None, "ecu": None, "power": "W"}
SENSORS = {
    "model": ("Modello adattatore", None),
    "presence": ("Presenza BLE osservata", None),
    "rssi": ("RSSI ultimo annuncio", "dBm"),
    "last_ble": ("Ultimo annuncio ricevuto", None),
    "last_link": ("Ultima connessione BLE", None),
    "ble": ("Stato BLE", None),
    "elm": ("Ultima verifica ELM327", None),
    "ecu": ("Ultima verifica centraline", None),
    "age": ("Tempo da ultima comunicazione", "s"),
    "links": ("Connessioni BLE", None),
    "retries": ("Riconnessioni tentate", None),
    "errors": ("Sessioni con errori", None),
    "standby": ("Standby presunto", None),
    "reason": ("Motivo stima standby", None),
    "confidence": ("Attendibilità stima standby", None),
    "duration": ("Durata ultima sessione", "s"),
    "detection": ("Tempo di rilevamento BLE", "s"),
    "quiet": ("Tempo al silenzio BLE", "s"),
}


def storage(hass, entry):
    return Store(hass, 1, f"{DOMAIN}.lab.{entry.entry_id}", private=True)


def read(hass, entity, unit):
    state = hass.states.get(entity)
    if not state or state.attributes.get("restored"):
        return None
    if unit is None:
        if state.state not in ("on", "off"):
            return None
        value = int(state.state == "on")
    else:
        if unit and state.attributes.get("unit_of_measurement") != unit:
            return None
        try:
            value = float(state.state)
        except ValueError:
            return None
        if not isfinite(value):
            return None
    return {"at": iso(state.last_reported.timestamp()), "value": value}


class Lab:
    def __init__(self, hass, entry, coord):
        self.hass = hass
        self.coord = coord
        self.store = storage(hass, entry)
        self.model = entry.data.get(CONF_ADAPTER, AUTO)
        self.address = coord.address
        self.unsub = []
        self.stream = False
        self.source = None
        self.last_save = 0
        self.transport = None
        self.stats = {}
        self.data = {}
        self.config = {}
        self.run = None
        self.live = {}
        self.post_cancel = None

    async def setup(self):
        saved = await self.store.async_load() or {}
        self.data = saved.get("report", {"origin": "HA", "schema": 1, "sessions": [], "runs": []})
        trial = self.data.get("last_trial")
        if trial and "finished" not in trial:
            trial["state"] = "interrotta"
        if saved.get("address") == self.address:
            self.stats = saved["stats"]
            self.config = saved["config"]
            if self.config:
                self.run = self.data["runs"][-1]
                self.run["interruptions"].append([self.run.get("last_tick"), iso(time())])
                self.run.update(continuous_since=None, incomplete_window=True, last_tick=None)
                self.listen()
        elif saved.get("config"):
            self.data["runs"][-1]["end"] = iso(time())
            self.data["runs"][-1]["complete"] = False

    def snapshot(self):
        return deepcopy(
            {
                "address": self.address,
                "stats": self.stats,
                "config": self.config,
                "report": self.data,
            }
        )

    def persist(self):
        self.store.async_delay_save(self.snapshot, 1)
        self.last_save = time()

    async def unload(self):
        self.detach()
        if self.post_cancel:
            self.post_cancel()
            self.post_cancel = None
        if self.data["runs"] or self.data["sessions"] or self.data.get("last_trial"):
            await self.store.async_save(self.snapshot())

    def detach(self):
        while self.unsub:
            self.unsub.pop()()
        self.stream = False
        self.source = None

    def listen(self):
        self.since = monotonic()
        try:
            # Unlike discovery callbacks, receives unchanged advertisements too.
            unregister = get_manager().async_register_advertisement_callback(
                self.receive, self.address
            )
        except (AttributeError, RuntimeError):
            self.stream = False
        else:
            self.stream = True
            self.unsub.append(unregister)
        self.unsub.append(async_track_time_interval(self.hass, self.tick, timedelta(seconds=5)))
        self.tick()

    @callback
    def receive(self, info):
        if not self.run or info.address.upper() != self.address.upper():
            return
        clock = monotonic()
        if not info.time or not self.since <= info.time <= clock + 0.1:
            return
        raw = getattr(info, "raw", None)
        body = (
            raw
            or repr(
                (
                    sorted(info.service_uuids),
                    sorted(info.service_data.items()),
                    sorted(info.manufacturer_data.items()),
                )
            ).encode()
        )
        packet(
            self.run,
            "proxy" if info.source == self.source else "other",
            time() - max(0, clock - info.time),
            info.rssi,
            hashlib.sha256(body).hexdigest()[:16],
            bool(raw),
        )

    def bluetooth(self):
        proxy = {"scanning": None, "free": None, "slots": None}
        self.source = None
        cache = {"present": None, "age_s": None, "rssi": None}
        try:
            manager = get_manager()
            info = manager.async_last_service_info(self.address, False)
            cache["present"] = bool(info)
            if info and info.time:
                age = monotonic() - info.time
                cache.update(age_s=round(age, 2) if age >= 0 else None, rssi=info.rssi)
            scanners = [
                s
                for s in manager.async_current_scanners()
                if s.name.split(" (")[0].casefold() == self.config["proxy"].casefold()
            ]
            if len(scanners) == 1:
                s = scanners[0]
                self.source = s.source
                proxy["scanning"] = bool(s.scanning)
                for x in manager.async_current_allocations(s.source) or ():
                    proxy.update(free=x.free, slots=x.slots)
        except (RuntimeError, AttributeError):
            pass
        return proxy, cache

    @callback
    def tick(self, _dt=None, *, final=False):
        r = self.run
        if not r:
            return
        proxy, cache = self.bluetooth()
        signals = {
            k: read(self.hass, self.config[k], unit)
            for k, unit in SIGNALS.items()
            if k in self.config
        }
        jk = read(self.hass, self.config["bms_sensor"], "")
        now = time()
        age = round(now - epoch(jk["at"]), 3) if jk else None
        health = {
            "reported": jk["at"] if jk else None,
            "age_s": age,
            "healthy": age is not None and 0 <= age <= 20,
        }
        prev = len(r["samples"])
        observe(r, now, proxy, self.stream, health, signals)
        checkpoint(r, now, proxy, self.stream, cache, health, signals, final)
        self.live = {
            "at": iso(now),
            "proxy": proxy,
            "cache": cache,
            "jk": health,
            "stream": self.stream,
            "presence": radio_state(r, now)[0],
        }
        if r["end"]:
            self.stats.update(
                {
                    k: v
                    for k, v in self.values().items()
                    if k in ("last_ble", "rssi", "detection", "quiet")
                }
            )
            self.detach()
            self.run = None
            self.config = {}
        if not self.run or prev != len(r["samples"]) or now - self.last_save >= 300:
            self.persist()
        if not self.run or prev != len(r["samples"]) or now - getattr(self, "last_ui", 0) >= 60:
            self.last_ui = now
            self.coord.async_update_listeners()

    def start(self, args):
        if self.coord.control.mode != "manual":
            raise ServiceValidationError("Seleziona prima la modalità manuale.")
        if self.run or not args.get("confirmed") or "bms_sensor" not in args or "phase" not in args:
            raise ServiceValidationError(
                "Confermare le condizioni, fase e sensore JK. Una fase alla volta."
            )
        phase = args["phase"]
        now = start = time()
        reference = "manual"
        if "cover" in args:
            cover = self.hass.states.get(args["cover"])
            if not cover or cover.state != "closed" or cover.attributes.get("restored"):
                raise ServiceValidationError("Chiusura della saracinesca non disponibile.")
            start = cover.last_changed.timestamp()
            reference = "cover"
        if not 0 <= now - start < 86400:
            raise ServiceValidationError("Riferimento fuori dalla finestra di 24 ore.")
        if not args["bms_sensor"].startswith("sensor.") or not self.hass.states.get(
            args["bms_sensor"]
        ):
            raise ServiceValidationError("Selezionare un sensore numerico JK.")
        self.config = {k: args[k] for k in (*SIGNALS, "bms_sensor", "proxy") if k in args}
        label = "nessuno" if phase == "baseline" else self.stats.get("layout", self.model)
        self.run = new_run(phase, label, start, now, reference)
        self.data["runs"] = [*self.data["runs"][-7:], self.run]
        self.listen()
        self.persist()

    def check_test(self, args):
        gatt = args["probe"] == "gatt"
        if not self.run:
            if gatt:
                raise ServiceValidationError("Avviare prima la fase wake.")
            return
        phase = self.run["phase"]
        if (
            args["bms_sensor"] != self.config["bms_sensor"]
            or args["reconnect"]
            or not (
                (
                    phase == "wake"
                    and gatt
                    and args.get("wake_authorized")
                    and not any(e["event"] == "D" for e in self.run["events"])
                )
                or (phase == "charge" and args["parked_charging"] and args["probe"] == "charging29")
            )
        ):
            raise ServiceValidationError("Connessione vietata durante questa fase.")
        proxy, _ = self.bluetooth()
        if not proxy["scanning"] or not proxy["slots"] or not proxy["free"]:
            self.rejected("proxy_unavailable")
            raise ServiceValidationError("Proxy JK o slot non disponibile.")

    def rejected(self, code):
        if self.run and self.run["phase"] == "wake":
            event = mark(self.run, "D", time())
            event["errors"].append(code)
            self.persist()

    def watch(self, row, sensor, slot):
        if self.post_cancel:
            self.post_cancel()
        clock = monotonic()
        post = row["post"] = {"status": "incompleto", "invalid": 0, "checks": 0, "max_age_s": None}

        @callback
        def check(_):
            jk = read(self.hass, sensor, "")
            age = round(time() - epoch(jk["at"]), 3) if jk else None
            post["checks"] += 1
            if age is not None:
                post["max_age_s"] = max(age, post["max_age_s"] or 0)
            if age is None or not 0 <= age <= 20:
                post["invalid"] += 1
            if monotonic() - clock >= 120:
                post["slot"] = slot(self.address)
                post["status"] = (
                    "anomalia"
                    if post["invalid"]
                    else ("regolare" if post["checks"] >= 23 else "incompleto")
                )
                self.post_cancel()
                self.post_cancel = None
                self.persist()

        self.post_cancel = async_track_time_interval(self.hass, check, timedelta(seconds=5))

    def record(self, r, sensor, slot):
        a = r["adapter"]
        gatt = a.get("gatt", {})
        elapsed = round(epoch(r["finished"]) - epoch(r["started"]), 3)
        ok = r["disconnect"] == "ok"
        links = a.get("links", 0)
        s = self.stats
        if gatt.get("layout"):
            s["layout"] = gatt["layout"]
        row = {
            "at": r["started"],
            "model": s.get("layout", self.model),
            "duration_s": elapsed,
            "status": r["status"],
            "probe": r["probe"],
            "attempts": a["attempts"],
            "links": links,
            "elm": int(bool(a.get("identity"))),
            "reads": len(r["reads"]),
            "valid": sum(i["status"] == "ok" for i in r["reads"]),
            "released": int(ok),
            "slot_after": a["slot_after"],
            "jk_ok": r["bms"]["healthy_at_end"],
            "adapter": deepcopy(a),
            "commands": [line["cmd"] for line in r.get("transcript", [])],
            "requests": [{"request": i["request"], "status": i["status"]} for i in r["reads"]],
            "values": r["values"] | r.get("probe_values", {}),
            "vehicle": r["vehicle"],
            "bms": r["bms"],
        }
        self.data["sessions"] = [*self.data["sessions"][-63:], row]
        s.update(
            duration=elapsed,
            ble="disconnesso" if ok else "chiusura incerta",
            links=s.get("links", 0) + links,
            retries=s.get("retries", 0) + max(0, a["attempts"] - 1),
            errors=s.get("errors", 0) + int(not ok or r["status"] != "ok"),
        )
        if links:
            s["last_link"] = a["connected_at"]
            s["communication"] = max(
                [
                    a["connected_at"],
                    *r.get("timestamps", {}).values(),
                    *r.get("diagnostic_timestamps", {}).values(),
                ]
            )
        self.watch(row, sensor, slot)
        if r["probe"] != "gatt":
            s["elm"] = "identificato" if a.get("identity") else "non verificato"
            if r["reads"]:
                s["ecu"] = r["vehicle"]["status"]
        if self.run:
            self.run["activity"].append(row["at"])
            if self.run["phase"] == "wake":
                ev = self.run["events"][-1]
                ev["connect_s"] = a.get("connect_s")
                if r["status"] != "ok" or not ok:
                    ev["errors"].append([r["status"], r["disconnect"]])
                if links and ok:
                    mark(self.run, "F", epoch(r["finished"]), "connesso")
            self.tick()
        self.persist()

    def values(self):
        r = self.run
        current = self.transport
        s = self.stats
        out = {
            **s,
            "model": s.get("layout", self.model),
            "standby": "indeterminato",
            "reason": "nessuna osservazione in corso",
            "confidence": "insufficiente",
        }
        if current:
            out["ble"] = "connesso" if current.is_connected else "tentativo in corso"
        if s.get("communication"):
            out["age"] = max(0, int(time() - epoch(s["communication"])))
        if r:
            for field in ("last_ble", "rssi", "detection", "quiet"):
                out.pop(field, None)
            out["presence"], out["reason"] = radio_state(r, time())
            if out["presence"] == "silenzio_osservato" and r["phase"] in (
                "passive",
                "integrated",
                "wake",
            ):
                out.update(standby="possibile inattività radio", confidence="bassa")
            if r["radio"]:
                last = max(r["radio"].values(), key=lambda x: x["last"])
                out.update(rssi=last["rssi"], last_ble=last["last"])
            for event in r["events"]:
                if "first_ble_s" in event:
                    out["detection"] = event["first_ble_s"]
                if event["return_s"] is not None:
                    out["quiet"] = event["return_s"]
        return out


def register_lab(hass):
    async def action(call):
        args = call.data
        entry = hass.config_entries.async_get_entry(args["config_entry_id"])
        if (
            not entry
            or entry.domain != DOMAIN
            or entry.data.get(CONF_PROFILE) != TWINGO.key
            or (entry.state is not ConfigEntryState.LOADED)
        ):
            raise ServiceValidationError("Selezionare una Twingo attiva.")
        lab = entry.runtime_data.lab
        op = args["operation"]
        if op == "export":
            return {"report": deepcopy(lab.data), "markdown": summary(lab.data)}
        if lab.coord.test_active or lab.coord.trial.active:
            raise ServiceValidationError("Attendere la fine della prova.")
        if op == "start":
            lab.start(args)
        elif not lab.run:
            raise ServiceValidationError("Nessuna osservazione attiva.")
        elif op == "event":
            if lab.run["phase"] != "wake" or not args.get("event"):
                raise ServiceValidationError("Indicare un evento della fase wake.")
            mark(lab.run, args["event"], time())
            lab.persist()
        else:
            lab.tick(final=True)
        return {"active": bool(lab.run), "last": lab.live}

    async_register_admin_service(
        hass,
        DOMAIN,
        "twingo_lab",
        action,
        supports_response=SupportsResponse.ONLY,
        schema=vol.Schema(
            {
                vol.Required("config_entry_id"): str,
                vol.Required("operation"): vol.In(("start", "event", "stop", "export")),
                vol.Optional("phase"): vol.In(PHASES),
                vol.Optional("confirmed", default=False): bool,
                vol.Optional("bms_sensor"): cv.entity_id,
                vol.Optional("proxy", default="jk-bms"): vol.All(str, vol.Length(min=1, max=64)),
                vol.Optional("cover"): vol.All(cv.entity_id, vol.Match(r"^cover\.")),
                vol.Optional("event"): vol.In(("A", "B", "C", "E")),
                **{vol.Optional(k): cv.entity_id for k in SIGNALS},
            }
        ),
    )
