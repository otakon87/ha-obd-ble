"""Manual HA action. One shared proxy slot, guarded by a live JK BMS sensor."""

from __future__ import annotations

import asyncio
import math
from dataclasses import replace
from datetime import datetime
from math import isfinite

import voluptuous as vol
from habluetooth import get_manager
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util

from .const import CONF_ADAPTER, CONF_PROFILE, DOMAIN
from .elm.adapters import AUTO
from .elm.transport import BleSerialTransport
from .vehicles.renault_twingo import CHARGING_PROBES, PROBES, SPREAD, TWINGO
from .vehicles.twingo_sweep import run_sweep

SERVICE = "twingo_test"
COOLDOWN = 120
BMS_MAX_AGE = 20


def _slot_state(address: str) -> str:
    """A read-only hint about HA's last connectable route. It is not a reservation."""
    try:
        manager = get_manager()
        info = manager.async_last_service_info(address, True)
        if info and info.source:
            for allocation in manager.async_current_allocations(info.source) or ():
                if allocation.slots > 0:
                    return "free" if allocation.free > 0 else "busy"
    except (AttributeError, RuntimeError):
        pass
    return "unknown"


def _cooldown(failures: int) -> int:
    return COOLDOWN * 2 ** min(3, max(0, failures - 1))


def _healthy(hass: HomeAssistant, entity_id: str) -> bool:
    state = hass.states.get(entity_id)
    if state is None or state.attributes.get("restored") or not entity_id.startswith("sensor."):
        return False
    try:
        numeric = isfinite(float(state.state))
    except ValueError:
        return False
    age = (dt_util.utcnow() - state.last_reported).total_seconds()
    return numeric and 0 <= age <= BMS_MAX_AGE


def _station_watts(hass: HomeAssistant, entity_id: str) -> float | None:
    """Read an existing dedicated AC power sensor. Never request an update."""
    if not _healthy(hass, entity_id):
        return None
    state = hass.states.get(entity_id)
    factor = {"W": 1, "kW": 1000}.get(state.attributes.get("unit_of_measurement"))
    if factor is None:
        return None
    watts = float(state.state) * factor
    return watts if 0 < watts <= 25000 else None


def _compare(values: dict, data: dict) -> dict:
    """Compare only fresh samples. Never fill missing measurements from the dashboard."""
    comparison = {}
    for reference, keys in (
        ("dashboard_soc", ("soc", "soc_lbc", "soc_29")),
        ("dashboard_range", ("range",)),
        ("dashboard_odometer", ("odometer", "peb_odometer")),
    ):
        if reference not in data:
            continue
        for key in keys:
            value = values.get(key)
            comparison[key] = {
                "dashboard": data[reference],
                "measured": value,
                "delta": round(value - data[reference], 4) if value is not None else None,
            }
    return comparison


def _fresh_samples(report: dict) -> dict:
    """Only accepted readings from this sweep may update the HA snapshot."""
    samples = report["values"].copy()
    stamps = report["timestamps"]
    for key, value in report.get("probe_values", {}).items():
        if key in stamps:
            samples[key] = value
    if SPREAD.key in stamps:
        samples[SPREAD.key] = report["checks"][SPREAD.key]
    return samples


def register_test(hass: HomeAssistant) -> None:
    lock = asyncio.Lock()
    ready = 0.0
    failures = 0

    async def test(call: ServiceCall) -> dict:
        nonlocal ready, failures
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.data.get(CONF_PROFILE) != TWINGO.key
            or entry.state is not ConfigEntryState.LOADED
        ):
            raise ServiceValidationError("Seleziona una Twingo configurata e attiva.")
        if lock.locked():
            raise ServiceValidationError("Prova già in corso.")
        remaining = math.ceil(ready - hass.loop.time())
        if remaining > 0:
            raise ServiceValidationError(f"Attendi altri {remaining} secondi prima di riprovare.")
        if call.data["extended"] and call.data["probe"] != "none":
            raise ServiceValidationError(
                "Disattiva la prova estesa per selezionare una prova mirata."
            )
        parked = call.data["parked_charging"]
        if parked == call.data["stationary"]:
            raise ServiceValidationError(
                "Conferma una sola condizione, quadro acceso oppure ricarica a quadro spento."
            )
        meter = call.data.get("station_power_sensor")
        reference = call.data.get("station_power_w")
        if parked:
            if (
                call.data["probe"] != "charging29"
                or call.data["reconnect"]
                or not meter
                or meter == call.data["bms_sensor"]
                or reference is not None
            ):
                raise ServiceValidationError(
                    "A quadro spento seleziona charging29 e un sensore di potenza della wallbox "
                    "distinto dal JK. Disattiva la riconnessione e ometti la potenza manuale."
                )
            reference = _station_watts(hass, meter)
            if reference is None:
                raise ServiceValidationError(
                    "Serve potenza AC positiva della wallbox in W o kW aggiornata entro 20 s."
                )
        elif meter:
            raise ServiceValidationError("Il sensore wallbox richiede la prova a quadro spento.")
        if reference is not None and (
            call.data["probe"] not in CHARGING_PROBES or not isfinite(reference)
        ):
            raise ServiceValidationError(
                "La potenza misurata alla presa è ammessa solo per una prova di ricarica."
            )
        coordinator = entry.runtime_data

        sensor_id = call.data["bms_sensor"]

        station_stopped = False

        def healthy() -> bool:
            nonlocal station_stopped
            if (
                entry.state is not ConfigEntryState.LOADED
                or entry.runtime_data is not coordinator
                or not _healthy(hass, sensor_id)
            ):
                return False
            if parked and _station_watts(hass, meter) is None:
                station_stopped = True
            return not station_stopped

        if not healthy():
            raise ServiceValidationError("Sensore JK BMS non numerico o fermo da oltre 20 s.")
        slot = _slot_state(coordinator.address)
        model = entry.data.get(CONF_ADAPTER, AUTO)

        def lookup():
            return bluetooth.async_ble_device_from_address(
                hass, coordinator.address, connectable=True
            )

        if parked and slot == "unknown":
            coordinator.last_adapter = {
                "status": "slot_unknown",
                "slot_before": slot,
                "attempts": 0,
                "selected": model,
            }
            raise ServiceValidationError(
                "A quadro spento è necessario uno slot BLE libero confermato."
            )
        if slot == "busy" or lookup() is None:
            coordinator.last_adapter = {
                "status": "slot_busy" if slot == "busy" else "unavailable",
                "slot_before": slot,
                "attempts": 0,
                "selected": model,
            }
            raise ServiceValidationError(
                "Slot Bluetooth occupato."
                if slot == "busy"
                else "Adattatore BLE assente o non connettibile."
            )

        async def factory():
            slot_now = _slot_state(coordinator.address)
            allowed = slot_now == "free" if parked else slot_now != "busy"
            return lookup() if healthy() and allowed else None

        def retry():
            state = hass.states.get(sensor_id)
            return (
                healthy()
                and state is not None
                and state.last_reported > before
                and _slot_state(coordinator.address) == "free"
            )

        before = hass.states.get(sensor_id).last_reported
        async with lock:
            coordinator.test_active = True
            success = False
            try:
                report = await run_sweep(
                    BleSerialTransport(factory, model=model),
                    retry=retry if call.data["reconnect"] else None,
                    healthy=healthy,
                    extended=call.data["extended"],
                    probe=call.data["probe"],
                    parked_charging=parked,
                )
                success = (
                    report.get("status") in ("ok", "partial")
                    and report.get("disconnect") == "ok"
                    and healthy()
                    and report.get("protocol") != "unconfirmed"
                    and all(r["status"] != "no_data" for r in report.get("reads", ()))
                )
            finally:
                coordinator.test_active = False
                failures = 0 if success else min(4, failures + 1)
                ready = hass.loop.time() + _cooldown(failures)
        report.setdefault("adapter", {}).update(
            slot_before=slot, cooldown_seconds=_cooldown(failures), consecutive_failures=failures
        )
        coordinator.last_adapter = report["adapter"]
        report["comparison"] = (
            {}
            if report.get("probe") == "adapter"
            else _compare(report["values"] | report.get("probe_values", {}), call.data)
        )
        if parked:
            report["station_guard"] = {
                "start_w": reference,
                "end_w": _station_watts(hass, meter),
                "stopped": station_stopped,
            }
            if station_stopped:
                report["status"] = "station_stop"
                if report["stage"] == "obd":
                    report["vehicle"]["status"] = "station_stop"
                elif report["adapter"]["status"] == "bms_stop":
                    report["adapter"]["status"] = "station_stop"
        if reference is not None and "charging" in report:
            measured = report["charging"]["mains_w"]
            report["comparison"]["mains_w"] = {
                "station_w": reference,
                "measured": measured,
                "delta": round(measured - reference, 2) if measured is not None else None,
            }
        after = hass.states.get(sensor_id)
        report["bms"] = {
            "max_age_s": BMS_MAX_AGE,
            "reported_during_test": bool(after and after.last_reported > before),
            "healthy_at_end": _healthy(hass, sensor_id),
        }
        if not report["bms"]["healthy_at_end"]:
            report["status"] = "bms_stop"
        if entry.state is ConfigEntryState.LOADED and entry.runtime_data is coordinator:
            coordinator.last_test = report
            if report.get("stage") == "obd":
                coordinator.last_vehicle = {
                    k: report[k]
                    for k in (
                        "started",
                        "finished",
                        "probe",
                        "reads",
                        "values",
                        "timestamps",
                        "probe_values",
                        "diagnostic_timestamps",
                        "charging",
                        "station_guard",
                        "parked_charging",
                        "checks",
                        "comparison",
                        "not_attempted",
                    )
                    if k in report
                }
                coordinator.last_vehicle.update(report["vehicle"])
            prev = coordinator.data
            times = prev.timestamps | report["timestamps"]
            fresh = _fresh_samples(report)
            latest = max((times[key] for key in fresh), default=None)
            coordinator.async_set_updated_data(
                replace(
                    prev,
                    values=prev.values | fresh,
                    timestamps=times,
                    adapter_voltage=report.get("adapter_voltage", prev.adapter_voltage),
                    last_success=datetime.fromisoformat(latest) if latest else prev.last_success,
                )
            )
        return report

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE,
        test,
        schema=vol.Schema(
            {
                vol.Required("config_entry_id"): str,
                vol.Required("bms_sensor"): cv.entity_id,
                vol.Optional("stationary", default=False): bool,
                vol.Optional("parked_charging", default=False): bool,
                vol.Optional("station_power_sensor"): cv.entity_id,
                vol.Optional("extended", default=False): bool,
                vol.Optional("probe", default="none"): vol.In((*PROBES, "adapter")),
                vol.Optional("reconnect", default=False): bool,
                vol.Optional("station_power_w"): vol.All(
                    vol.Coerce(float), vol.Range(min=0, max=25000)
                ),
                vol.Optional("dashboard_soc"): vol.All(
                    vol.Coerce(float), vol.Range(min=0, max=100)
                ),
                vol.Optional("dashboard_range"): vol.All(
                    vol.Coerce(float), vol.Range(min=0, max=999)
                ),
                vol.Optional("dashboard_odometer"): vol.All(
                    vol.Coerce(float), vol.Range(min=0, max=999999)
                ),
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
