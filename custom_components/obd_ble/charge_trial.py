"""One explicitly authorised, bounded AC observation. No wallbox commands."""

from __future__ import annotations

import asyncio
import logging
from copy import deepcopy
from datetime import timedelta
from math import isfinite
from time import monotonic

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util

from .charge_window import GUARD_AGE, valid_sensor, watts
from .const import CONF_BMS, CONF_METER, CONF_PROFILE, DOMAIN
from .vehicles.renault_twingo import TWINGO

_LOGGER = logging.getLogger(__name__)
SERVICE = "twingo_charge_trial"
MAX_READS = 24
MAX_SECONDS = 7200
INPUTS = ("status_sensor", "error_sensor", "mode_sensor")


class ChargeTrial:
    """Never rearm after a pause, restart or failure, even if power returns."""

    def __init__(self, hass, entry, coord):
        self.hass = hass
        self.entry = entry
        self.coord = coord
        self.active = self.busy = False
        self.cancel = []
        self.result = {"state": "inattiva", "automatic_control": False}

    def snapshot(self):
        return {**deepcopy(self.result), "active": self.active, "reading": self.busy}

    def _save(self):
        # Persist only history. A restart never restores permission to connect.
        lab = self.coord.lab
        lab.data["last_trial"] = deepcopy(self.result)
        lab.persist()

    @callback
    def stop(self, reason="scaricamento"):
        if not self.active:
            return
        self.active = False
        for cancel in self.cancel:
            cancel()
        self.cancel.clear()
        self.result.update(state=reason, finished=dt_util.utcnow().isoformat())
        self._save()
        self.coord.charge_window.stop(reason)
        self.hass.bus.async_fire(
            "obd_ble_twingo_trial_finished",
            {
                "config_entry_id": self.entry.entry_id,
                "reason": reason,
                "reading": self.busy,
                "target": self.result["target"],
                "samples": len(self.result["samples"]),
            },
        )

    def _issue(self, entity, value, now):
        if not value or value.attributes.get("restored"):
            return "dato_assente"
        if entity == self.jk:
            return None if valid_sensor(value, now) else "jk_bms"
        if entity == self.meter:
            if watts(value, now) is not None:
                return None
            if (
                valid_sensor(value, now)
                and float(value.state) == 0
                and value.attributes.get("unit_of_measurement") in ("W", "kW")
            ):
                return "zero"
            return "potenza_non_valida"
        if entity == self.error:
            return None if value.state == "none" else "errore_wallbox"
        if entity == self.mode:
            return None if value.state == "normal" else "modalita_cambiata"
        return {"charging": None, "waiting": "attesa", "paused": "pausa", "idle": "scollegata"}.get(
            value.state, "stato_assente"
        )

    def _issues(self):
        now = dt_util.utcnow()
        return {
            issue
            for entity in self.ids
            if (issue := self._issue(entity, self.hass.states.get(entity), now))
        }

    @staticmethod
    def sample_issue(report):
        """Reject unreliable inputs before temporary sensors can publish a sample."""
        if (
            report["status"] != "ok"
            or report["adapter"]["slot_after"] != "free"
            or not report["bms"]["reported_during_test"]
        ):
            return "lettura_non_valida"
        lbc = report.get("probe_values", {}).get("soc_29")
        evc = report["values"].get("soc")
        if lbc is None or evc is None or not 0 < evc <= 100 or not abs(lbc - evc) <= 2:
            return "soc_discordanti"
        return None

    def allowed(self):
        return (
            self.active
            and not self.ending
            and monotonic() < self.deadline
            and monotonic() - self.last_check <= GUARD_AGE
            and not self._issues()
        )

    @callback
    def _check(self, event=None):
        if not self.active:
            return
        now = monotonic()
        if now >= self.deadline:
            self.stop("tempo_scaduto")
            return
        if now - self.last_check > GUARD_AGE:
            self.stop("controllo_interrotto")
            return
        self.last_check = now
        issues = self._issues()
        if event is not None:
            # Latch brief interruptions, even when HA already has a newer state.
            entity = event.data["entity_id"]
            value = event.data.get("new_state")
            issue = self._issue(entity, value, dt_util.utcnow())
            if issue:
                issues.add(issue)
            elif self.ending and (
                entity == self.meter or (self.stable is not None and entity == self.status)
            ):
                self.stop("ripresa")
                return
        failures = issues - {"zero", "attesa"}
        if failures:
            self.stop(sorted(failures)[0])
        elif issues or self.ending:
            if not self.ending:
                self.ending = True
                self.zero_at = now
                self.result.update(state="verifica_fine")
                self.coord.charge_window.stop("verifica_fine")
            if issues == {"zero", "attesa"}:
                if self.stable is None:
                    self.stable = now
                    self.result["waiting_zero_at"] = dt_util.utcnow().isoformat()
                elif now - self.stable >= 60:
                    self.stop("fine_osservata")
            elif self.stable is not None or not issues or now - self.zero_at >= 30:
                self.stop("fine_non_confermata")

    @callback
    def _tick(self, _):
        self._check()
        if not self.active or self.busy or self.ending or self.passive or monotonic() < self.due:
            return
        # The previous two-minute JK observation must have completed successfully.
        last = self.coord.lab.data["sessions"][-1]
        post = last.get("post", {})
        if post.get("status") != "regolare" or post.get("slot") != "free":
            self.stop("controllo_successivo_fallito")
            return
        self.busy = True
        self.hass.async_create_task(self._read())

    async def start(self, args, execute):
        if self.coord.control.mode != "manual":
            raise ServiceValidationError("Seleziona prima la modalità manuale.")
        if (
            self.active
            or self.busy
            or self.coord.test_active
            or self.coord.lab.run
            or self.coord.lab.post_cancel
        ):
            raise ServiceValidationError("Prova o controllo JK già in corso.")
        if not args.get("confirmed") or any(k not in args for k in (*INPUTS, "target")):
            raise ServiceValidationError(
                "Confermare le condizioni e scegliere soglia e sensori Prism."
            )
        self.jk = self.entry.options.get(CONF_BMS)
        self.meter = self.entry.options.get(CONF_METER)
        self.status, self.error, self.mode = (args[key] for key in INPUTS)
        self.ids = [self.jk, self.meter, self.status, self.error, self.mode]
        if len(set(self.ids)) != 5 or not all(i and i.startswith("sensor.") for i in self.ids):
            raise ServiceValidationError(
                "Servono cinque sensori distinti, inclusi JK e potenza configurati."
            )
        if self._issues():
            raise ServiceValidationError(
                "Verificare JK, potenza e Prism in carica normale senza errori."
            )
        if not isfinite(args["target"]):
            raise ServiceValidationError("Soglia non valida.")
        self.execute = execute
        self.last_check = monotonic()
        self.deadline = self.last_check + MAX_SECONDS
        self.result = {
            "state": "osservazione",
            "started": dt_util.utcnow().isoformat(),
            "automatic_control": False,
            "target": args["target"],
            "samples": [],
        }
        self.active = self.busy = True
        self.passive = self.ending = False
        self.stable = None
        self.cancel = [
            async_track_state_change_event(self.hass, self.ids, self._check),
            async_track_time_interval(self.hass, self._tick, timedelta(seconds=5)),
        ]
        self._save()
        await self._read()

    async def _read(self):
        try:
            self._check()
            if not self.active or self.ending:
                return
            report = await self.execute(
                {
                    "config_entry_id": self.entry.entry_id,
                    "probe": "charging29",
                    "stationary": False,
                    "parked_charging": True,
                    "wake_authorized": False,
                    "extended": False,
                    "reconnect": False,
                },
                self,
            )
            self._check()
            if not self.active or self.ending:
                return
            window = self.coord.charge_window
            issue = self.sample_issue(report)
            if issue or not window.samples:
                self.result["last_status"] = report["status"]
                self.stop(issue or "lettura_non_valida")
                return
            lbc = window.samples["soc_29"]
            evc = report["values"]["soc"]
            rows = self.result["samples"]
            target = self.result["target"]
            rows.append(
                {
                    "at": window.stamps["soc_29"],
                    "lbc": lbc,
                    "evc": evc,
                    "station_w": report["station_guard"]["end_w"],
                    "ac_w": window.samples["mains_w"],
                }
            )
            if lbc >= target:
                self.result.update(
                    first_at_or_above=rows[-1]["at"], excess_pp=round(lbc - target, 2)
                )
                self.passive = True
                self.result["state"] = "soglia_osservata"
                self.hass.bus.async_fire(
                    "obd_ble_twingo_trial_threshold",
                    {
                        "config_entry_id": self.entry.entry_id,
                        "target": target,
                        "automatic_control": False,
                        **rows[-1],
                    },
                )
            elif len(rows) >= MAX_READS:
                self.passive = True
                self.result["state"] = "limite_letture"
            else:
                self.due = monotonic() + (150 if target - lbc <= 5 else 300)
            self._save()
        except asyncio.CancelledError:
            self.stop("annullata")
            raise
        except ServiceValidationError as exc:
            self.result["detail"] = str(exc)
            self.stop("bloccata")
        except Exception:
            self.stop("errore")
            _LOGGER.exception("Prova di ricarica interrotta")
        finally:
            self.busy = False


def register_trial(hass, execute):
    async def action(call):
        args = call.data
        entry = hass.config_entries.async_get_entry(args["config_entry_id"])
        if (
            not entry
            or entry.domain != DOMAIN
            or entry.data.get(CONF_PROFILE) != TWINGO.key
            or entry.state is not ConfigEntryState.LOADED
        ):
            raise ServiceValidationError("Selezionare una Twingo attiva.")
        trial = entry.runtime_data.trial
        if args["operation"] == "start":
            await trial.start(args, execute)
        elif args["operation"] == "stop":
            trial.stop("stop_manuale")
        return trial.snapshot()

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE,
        action,
        supports_response=SupportsResponse.ONLY,
        schema=vol.Schema(
            {
                vol.Required("config_entry_id"): str,
                vol.Required("operation"): vol.In(("start", "status", "stop")),
                vol.Optional("confirmed", default=False): bool,
                vol.Optional("target"): vol.All(vol.Coerce(float), vol.Range(min=40, max=100)),
                **{vol.Optional(key): cv.entity_id for key in INPUTS},
            }
        ),
    )
