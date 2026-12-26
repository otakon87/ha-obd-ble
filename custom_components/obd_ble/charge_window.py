"""Short-lived local observations. No radio, cloud, retained SOC or wallbox control."""

from __future__ import annotations

from datetime import datetime, timedelta
from math import isfinite

from homeassistant.core import callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

MAX_AGE = 120
GUARD_AGE = 20
FIELDS = {
    "soc_29": ("SOC LBC in carica", "%", "18DADBF1/229002"),
    "mains_w": ("Potenza AC a bordo", "W", "792/22504A"),
    "phase1_a": ("Corrente AC fase 1", "A", "792/222001"),
}


def valid_sensor(state, now):
    if not state or state.attributes.get("restored"):
        return False
    try:
        return (
            isfinite(float(state.state))
            and 0 <= (now - state.last_reported).total_seconds() <= GUARD_AGE
        )
    except (ValueError, TypeError):
        return False


def watts(state, now):
    if not valid_sensor(state, now):
        return None
    scale = {"W": 1, "kW": 1000}.get(state.attributes.get("unit_of_measurement"))
    if not scale:
        return None
    value = float(state.state) * scale
    return value if 0 < value <= 25000 else None


class ChargeWindow:
    """A sample cannot become valid again after any stop or interruption."""

    def __init__(self, hass, coordinator):
        self.hass = hass
        self.coordinator = coordinator
        self.cancel = []
        self.reason = "nessuna_lettura"
        self.samples = {}
        self.stamps = {}
        self.deadline = None

    @callback
    def clear(self, reason="nuova_lettura"):
        for unsub in self.cancel:
            unsub()
        self.cancel.clear()
        self.samples = {}
        self.stamps = {}
        self.reason = reason
        self.deadline = None

    @callback
    def stop(self, reason):
        self.clear(reason)
        self.coordinator.async_update_listeners()

    @callback
    def _expire(self, _):
        self.stop("scaduta")

    @callback
    def _check(self, event=None):
        now = dt_util.utcnow()
        if self.deadline is None:
            return
        if now >= self.deadline:
            self.stop("scaduta")
            return
        # Check the triggering event too, in case zero was followed by positive power.
        if event is not None:
            state = event.data.get("new_state")
            if event.data["entity_id"] == self.meter and watts(state, now) is None:
                self.stop("wallbox")
                return
            if not valid_sensor(state, now):
                self.stop("dato_assente")
                return
        if watts(self.hass.states.get(self.meter), now) is None:
            self.stop("wallbox")
        elif not valid_sensor(self.hass.states.get(self.bms), now):
            self.stop("jk_bms")

    @callback
    def accept(self, report, meter, bms):
        self.clear("prova_non_valida")
        if not (
            report.get("parked_charging")
            and report.get("probe") == "charging29"
            and report.get("status") == "ok"
            and report.get("disconnect") == "ok"
            and report.get("protocol") == "restored"
            and report.get("station_guard", {}).get("stopped") is False
            and report.get("bms", {}).get("healthy_at_end")
            and report.get("charging", {}).get("mains_present") == 1
            and report["charging"].get("mains_type") in ("ac_single", "ac_two", "ac_three")
        ):
            return
        values = report.get("probe_values", {})
        stamps = report.get("timestamps", {}) | report.get("diagnostic_timestamps", {})
        now = dt_util.utcnow()
        try:
            samples = {key: float(values[key]) for key in FIELDS}
            times = [datetime.fromisoformat(stamps[key]) for key in FIELDS]
            if not (
                all(isfinite(x) for x in samples.values())
                and 0 < samples["soc_29"] <= 100
                and samples["mains_w"] > 0
                and samples["phase1_a"] > 0
                and datetime.fromisoformat(report["started"]) <= min(times)
                and max(times) <= datetime.fromisoformat(report["finished"]) <= now
            ):
                return
            deadline = min(times) + timedelta(seconds=MAX_AGE)
        except (KeyError, ValueError, TypeError, OverflowError):
            return
        self.meter, self.bms = meter, bms
        self.deadline = deadline
        self._check()
        if self.deadline is None:
            return
        self.reason = "campione_recente"
        self.samples = samples
        self.stamps = {key: stamps[key] for key in FIELDS}

        @callback
        def verify(_):
            self._check()

        self.cancel = [
            async_track_state_change_event(self.hass, [meter, bms], self._check),
            async_track_time_interval(self.hass, verify, timedelta(seconds=5)),
            async_call_later(self.hass, (deadline - now).total_seconds(), self._expire),
        ]

    def diagnostics(self):
        return {
            "reason": self.reason,
            "expires_at": self.deadline.isoformat() if self.deadline else None,
            "experimental": True,
            "automatic_control": False,
        }
