"""Manual HA action. One shared proxy slot, guarded by a live JK BMS sensor."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime
from math import isfinite

import voluptuous as vol
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util

from .const import CONF_PROFILE, DOMAIN
from .elm.transport import BleSerialTransport
from .vehicles.renault_twingo import PROBES, TWINGO
from .vehicles.twingo_sweep import run_sweep

SERVICE = "twingo_test"
COOLDOWN = 120
BMS_MAX_AGE = 20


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


def register_test(hass: HomeAssistant) -> None:
    lock = asyncio.Lock()
    ready = 0.0

    async def test(call: ServiceCall) -> dict:
        nonlocal ready
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.data.get(CONF_PROFILE) != TWINGO.key
            or entry.state is not ConfigEntryState.LOADED
        ):
            raise ServiceValidationError("Seleziona una Twingo configurata e attiva.")
        if lock.locked() or hass.loop.time() < ready:
            raise ServiceValidationError("Prova in corso o pausa di 120 secondi.")
        if call.data["extended"] and call.data["probe"] != "none":
            raise ServiceValidationError(
                "Disattiva la prova estesa per selezionare una prova mirata."
            )
        coordinator = entry.runtime_data

        sensor_id = call.data["bms_sensor"]

        def healthy() -> bool:
            return entry.state is ConfigEntryState.LOADED and _healthy(hass, sensor_id)

        if not healthy():
            raise ServiceValidationError("Sensore JK BMS non numerico o fermo da oltre 20 s.")
        device = bluetooth.async_ble_device_from_address(
            hass, coordinator.address, connectable=True
        )
        if device is None:
            raise ServiceValidationError("Veepeak assente o non connettibile.")

        async def factory():
            return device

        before = hass.states.get(sensor_id).last_reported
        async with lock:
            try:
                report = await run_sweep(
                    BleSerialTransport(factory),
                    healthy=healthy,
                    extended=call.data["extended"],
                    probe=call.data["probe"],
                )
            finally:
                ready = hass.loop.time() + COOLDOWN
        report["comparison"] = _compare(
            report["values"] | report.get("probe_values", {}), call.data
        )
        after = hass.states.get(sensor_id)
        report["bms"] = {
            "max_age_s": BMS_MAX_AGE,
            "reported_during_test": bool(after and after.last_reported > before),
            "healthy_at_end": _healthy(hass, sensor_id),
        }
        if not report["bms"]["healthy_at_end"]:
            report["status"] = "bms_stop"
        if entry.state is ConfigEntryState.LOADED:
            coordinator.last_test = report
            prev = coordinator.data
            times = prev.timestamps | report["timestamps"]
            latest = max((times[key] for key in report["values"]), default=None)
            coordinator.async_set_updated_data(
                replace(
                    prev,
                    values=prev.values | report["values"],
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
                vol.Required("stationary"): vol.All(bool, vol.In([True])),
                vol.Optional("extended", default=False): bool,
                vol.Optional("probe", default="none"): vol.In(tuple(PROBES)),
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
