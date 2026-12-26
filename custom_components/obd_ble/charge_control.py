"""Opt-in Twingo charge supervision. Only HA's separate automation may pause AC."""

from __future__ import annotations

import logging
from datetime import timedelta
from math import isfinite
from time import monotonic

from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from .charge_trial import INPUTS, ChargeTrial
from .charge_window import valid_sensor, watts
from .const import CONF_BMS, CONF_METER

_LOGGER = logging.getLogger(__name__)
FIELDS = (*INPUTS, "target_entity", "cloud_sensor", "validated_sensor")
MODES = ("manual", "monitor", "automatic")
ALERT = "obd_ble_twingo_alert"


def number(state):
    if state is not None and not state.attributes.get("restored"):
        try:
            value = float(state.state)
            if isfinite(value):
                return value
        except (ValueError, TypeError):
            pass
    return None


class ChargeControl:
    """One generation per uninterrupted session. Never restore a decision."""

    sample_issue = staticmethod(ChargeTrial.sample_issue)

    def __init__(self, hass, entry, coord, execute):
        self.hass, self.entry, self.coord, self.execute = hass, entry, coord, execute
        self.cancel = []
        self.options = None
        self.busy = False
        self.generation = 0
        self.configure()

    @callback
    def close(self):
        for unsubscribe in self.cancel:
            unsubscribe()
        self.cancel.clear()
        self.reset()

    def reset(self):
        self.generation += 1
        self.start = self.previous = self.cloud_first = None
        self.due = self.loss = self.failures = 0
        self.pending = self.waiting = None
        self.blocked = self.conflict = False
        self.problem = None
        self.details = {"source": None, "soc": None, "eta_min": None, "sample_at": None}
        self.state = "inattiva"
        self.last_post = None
        self.last_tick = None

    @callback
    def configure(self):
        if self.options == self.entry.options:
            return
        self.close()
        self.options = dict(self.entry.options)
        self.mode = self.options.get("control_mode", "manual")
        if self.mode == "manual":
            return
        self.cancel = [
            async_track_state_change_event(
                self.hass, [self.options[k] for k in (CONF_METER, CONF_BMS, *FIELDS)], self.changed
            ),
            async_track_time_interval(self.hass, self.tick, timedelta(seconds=5)),
        ]

    def get(self, field):
        return self.hass.states.get(self.options[field])

    def value(self, field):
        state = self.get(field)
        return state.state if state and not state.attributes.get("restored") else None

    def target(self):
        value = number(self.get("target_entity"))
        return value if value in range(40, 101, 5) else None

    def charging(self):
        return (
            self.value("status_sensor") == "charging"
            and self.value("error_sensor") == "none"
            and self.value("mode_sensor") == "normal"
            and watts(self.get(CONF_METER), dt_util.utcnow()) is not None
            and self.target() is not None
        )

    def allowed(self):
        return (
            self.busy
            and self.generation == self.read_generation
            and self.charging()
            and self.target() == self.details["target"]
            and valid_sensor(self.get(CONF_BMS), dt_util.utcnow())
        )

    def snapshot(self):
        return {
            "mode": self.mode,
            "state": self.state,
            **self.details,
            "problem": self.problem,
            "failures": self.failures,
            "reading": self.busy,
        }

    def publish(self, state):
        self.state = state
        self.coord.async_update_listeners()

    def alert(self, problem):
        if problem != self.problem:
            self.problem = problem
            self.hass.bus.async_fire(
                ALERT,
                {
                    "entry_id": self.entry.entry_id,
                    "reason": problem,
                    "mode": self.mode,
                    "target": self.details.get("target"),
                },
            )

    @callback
    def changed(self, event):
        key = event.data["entity_id"]
        state = event.data.get("new_state")
        if key == self.options[CONF_BMS]:
            if not valid_sensor(state, dt_util.utcnow()):
                self.generation += 1
                self.previous = None
            return
        if key in (self.options["cloud_sensor"], self.options["validated_sensor"]):
            return
        if self.pending is not None and key != self.options["target_entity"]:
            return
        if key == self.options[CONF_METER] and watts(state, dt_util.utcnow()) is not None:
            self.waiting = None
            return
        expected = {
            self.options[k]: v for k, v in zip(INPUTS, ("charging", "none", "normal"), strict=True)
        }
        if self.start is not None and (
            key not in expected
            or not state
            or state.state != expected[key]
            or state.attributes.get("restored")
        ):
            self.end()
        if self.waiting is not None and (
            not state
            or (key == self.options[CONF_METER] and number(state) != 0)
            or (key == self.options["status_sensor"] and state.state != "waiting")
            or (key == self.options["target_entity"] and self.target() != 100)
            or (
                key in (self.options["error_sensor"], self.options["mode_sensor"])
                and state.state != expected[key]
            )
        ):
            self.waiting = None

    def end(self):
        self.reset()
        self.coord.charge_window.clear("fine_sessione")
        self.publish("inattiva")

    def cloud(self, now):
        raw = self.get("cloud_sensor")
        value = number(raw)
        if (
            value is None
            or value != number(self.get("validated_sensor"))
            or not 0 <= value <= 100
            or raw.last_reported < self.started_at
            or not 0 <= (now - raw.last_reported).total_seconds() <= 420
        ):
            return None
        # A first unchanged report could be the previous charge's final SOC.
        if self.cloud_first is None:
            self.cloud_first = raw.last_reported
        if (
            raw.last_changed < self.started_at
            and (raw.last_reported - self.cloud_first).total_seconds() < 60
        ):
            return None
        return value

    def decision(self, source, soc, sample_at):
        self.details.update(source=source, soc=soc, sample_at=sample_at)
        target = self.details["target"]
        if target == 100:
            self.publish("fine_affidata_auto")
        elif soc is not None and soc < target:
            self.publish("in_carica")
        elif self.mode == "automatic":
            self.pending = monotonic()
            self.requested_at = dt_util.utcnow()
            self.publish("richiesta_pausa")
        else:
            self.publish("soglia_osservata" if soc is not None else "dati_assenti")

    def fallback(self, now):
        soc = None if self.conflict else self.cloud(dt_util.utcnow())
        self.details.update(eta_min=None)
        if soc is not None:
            self.loss = 0
            self.alert("riserva_cloud")
            self.decision("renault_cloud", soc, self.get("cloud_sensor").last_reported.isoformat())
            return
        self.loss = self.loss or now
        self.details.update(source=None, soc=None, sample_at=None)
        self.alert("soc_discordanti" if self.conflict else "soc_assente")
        if (
            now - self.loss >= 900
            and self.options.get("loss_policy") == "pause"
            and self.target() != 100
        ):
            self.decision("protezione", None, None)
        else:
            self.publish("dati_assenti")

    @callback
    def tick(self, _):
        if self.mode == "manual" or self.busy:
            return
        now = monotonic()
        if self.last_tick is not None and now - self.last_tick > 20 and self.pending is None:
            self.waiting = None
            if self.start is not None and self.state != "pausa_fallita":
                self.end()
        self.last_tick = now
        status = self.value("status_sensor")
        power = self.get(CONF_METER)
        zero = (
            valid_sensor(power, dt_util.utcnow())
            and number(power) == 0
            and power.attributes.get("unit_of_measurement") in ("W", "kW")
        )
        if self.pending is not None:
            if self.target() != self.details["target"]:
                self.end()
            elif status == "paused" and zero and power.last_reported >= self.requested_at:
                self.pending = None
                self.start = None
                self.publish("pausa_confermata")
            elif now - self.pending >= 30:
                self.pending = None
                self.alert("pausa_non_confermata")
                self.publish("pausa_fallita")
            return
        if not self.charging():
            if self.start is not None:
                self.end()
            if status == "charging" and not zero and self.state != "wallbox_non_valida":
                self.alert("wallbox_non_valida")
                self.publish("wallbox_non_valida")
            elif status != "charging" and self.state == "wallbox_non_valida":
                self.end()
            if (
                status == "waiting"
                and zero
                and self.target() == 100
                and self.value("error_sensor") == "none"
                and self.value("mode_sensor") == "normal"
            ):
                self.waiting = self.waiting or now
                if now - self.waiting >= 60 and self.state != "attesa_0w":
                    self.publish("attesa_0w")
            else:
                self.waiting = None
                if self.state == "attesa_0w" or (
                    self.state == "pausa_confermata" and status != "paused"
                ):
                    self.end()
            return
        if self.state == "pausa_fallita":
            return
        if self.start is None or self.target() != self.details.get("target"):
            self.reset()
            self.start, self.started_at = now, dt_util.utcnow()
            self.due = now + 60
            self.details.update(target=self.target())
            self.publish("stabilizzazione")
            return
        if self.state == "stabilizzazione" and now < self.due:
            return
        if self.failures and now < self.due:
            self.fallback(now)
            return
        if now < self.due:
            return
        lab = self.coord.lab
        if lab.run or self.coord.trial.active or self.coord.test_active or lab.post_cancel:
            return
        if self.last_post is not None:
            post = self.last_post.get("post", {})
            if post.get("status") != "regolare" or post.get("slot") != "free":
                self.blocked = True
        if self.blocked or not valid_sensor(self.get(CONF_BMS), dt_util.utcnow()):
            self.failed()
            return
        self.busy = True
        self.read_generation = self.generation
        self.publish("lettura")
        self.hass.async_create_task(self.read())

    def failed(self):
        self.previous = None
        self.failures = min(4, self.failures + 1)
        self.due = monotonic() + min(960, 240 * 2 ** (self.failures - 1))
        self.fallback(monotonic())

    async def read(self):
        report = None
        try:
            if self.allowed():
                report = await self.execute(
                    {
                        "config_entry_id": self.entry.entry_id,
                        "probe": "charging29",
                        "parked_charging": True,
                        "stationary": False,
                        "extended": False,
                        "wake_authorized": False,
                        "reconnect": False,
                    },
                    self,
                )
        except ServiceValidationError:
            pass
        except Exception:
            _LOGGER.exception("Lettura automatica Twingo interrotta")
        finally:
            self.busy = False
        self.last_tick = monotonic()
        if self.start is None or self.mode == "manual":
            return
        if not self.charging() or self.target() != self.details.get("target"):
            self.end()
            return
        if report and self.coord.lab.data["sessions"]:
            self.last_post = self.coord.lab.data["sessions"][-1]
        window = self.coord.charge_window
        window._check()
        if report and self.sample_issue(report) == "soc_discordanti":
            self.conflict = True
        if (
            not report
            or self.sample_issue(report)
            or not window.samples
            or self.read_generation != self.generation
        ):
            self.failed()
            return
        soc = window.samples["soc_29"]
        now = monotonic()
        gap = self.target() - soc
        eta = None
        if self.previous and gap > 0:
            previous, t = self.previous
            if soc > previous and now > t:
                eta = round(gap * (now - t) / (soc - previous) / 60, 1)
        self.previous = soc, now
        self.details.update(eta_min=eta)
        self.failures = self.loss = 0
        self.conflict = False
        if self.problem:
            self.alert("lbc_ripristinata")
            self.problem = None
        self.due = now + (150 if 0 < gap <= 5 else self.options.get("read_interval", 300))
        if gap == 0 and self.target() == 100:
            self.due = float("inf")
        self.decision("lbc", soc, window.stamps["soc_29"])
