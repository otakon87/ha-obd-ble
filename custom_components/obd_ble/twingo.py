"""Manual HA action. One shared proxy slot, guarded by a live JK BMS sensor."""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import replace
from datetime import datetime
from time import time

import voluptuous as vol
from habluetooth import get_manager
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util

from .charge_trial import register_trial
from .charge_window import GUARD_AGE, valid_sensor, watts
from .const import CONF_ADAPTER, CONF_BMS, CONF_METER, CONF_PROFILE, DOMAIN
from .elm.adapters import AUTO
from .elm.transport import BleSerialTransport
from .lab_report import mark
from .vehicles.renault_twingo import CHARGING_PROBES, PROBES, SPREAD, TWINGO
from .vehicles.twingo_sweep import run_sweep

SERVICE = "twingo_test"
COOLDOWN = 120
BMS_MAX_AGE = GUARD_AGE
_LOGGER = logging.getLogger(__name__)


def _format_read_diagnostic(result: dict) -> str:
    """Summarize BLE, ELM327 and ECU outcomes for a Twingo read attempt."""
    adapter = result.get("adapter") or {}
    parts: list[str] = []

    if adapter.get("links", 0) > 0:
        connect_s = adapter.get("connect_s")
        parts.append(f"BLE OK ({connect_s:.2f}s)" if isinstance(connect_s, (int, float)) else "BLE OK")
    else:
        ble_status = adapter.get("status") or "errore"
        ble_error = adapter.get("error")
        parts.append(f"BLE {ble_status} ({ble_error})" if ble_error else f"BLE {ble_status}")

    identity = adapter.get("identity")
    voltage = result.get("adapter_voltage")
    if voltage is None:
        voltage = adapter.get("voltage")
    if identity:
        if isinstance(voltage, (int, float)):
            parts.append(f"ELM OK ({identity}, {voltage}V)")
        else:
            parts.append(f"ELM OK ({identity})")
    elif adapter.get("links", 0) > 0:
        parts.append(f"ELM {adapter.get('status') or 'non_identificato'}")

    vehicle = result.get("vehicle") or {}
    ecus = vehicle.get("ecus") or {}
    no_data_ecus = [
        name for name, info in ecus.items() if info.get("no_data") and not info.get("valid")
    ]
    if no_data_ecus:
        parts.append(f"{'/'.join(no_data_ecus)} NO DATA")
    elif result.get("stage") == "obd" or result.get("status"):
        parts.append(f"OBD {result.get('status') or 'sconosciuto'}")

    return " · ".join(parts)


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
    return entity_id.startswith("sensor.") and valid_sensor(
        hass.states.get(entity_id), dt_util.utcnow()
    )


def _station_watts(hass: HomeAssistant, entity_id: str) -> float | None:
    if not entity_id.startswith("sensor."):
        return None
    return watts(hass.states.get(entity_id), dt_util.utcnow())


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
        return await execute(call.data)

    async def execute(data, trial=None) -> dict:
        nonlocal ready, failures
        entry = hass.config_entries.async_get_entry(data["config_entry_id"])
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.data.get(CONF_PROFILE) != TWINGO.key
            or entry.state is not ConfigEntryState.LOADED
        ):
            raise ServiceValidationError("Seleziona una Twingo configurata e attiva.")
        if entry.runtime_data.trial.active and trial is None:
            raise ServiceValidationError("Terminare prima la prova di ricarica.")
        if lock.locked():
            raise ServiceValidationError("Prova già in corso.")
        remaining = math.ceil(ready - hass.loop.time())
        if remaining > 0:
            raise ServiceValidationError(f"Attendi altri {remaining} secondi prima di riprovare.")
        if data["extended"] and data["probe"] != "none":
            raise ServiceValidationError(
                "Disattiva la prova estesa per selezionare una prova mirata."
            )
        parked = data["parked_charging"]
        lab = entry.runtime_data.lab
        gatt = data["probe"] == "gatt"
        if gatt != data["wake_authorized"] or (gatt and (parked or data["reconnect"])):
            raise ServiceValidationError("La prova D richiede solo la conferma dedicata.")
        sensor_id = data.get(CONF_BMS, entry.options.get(CONF_BMS))
        if not sensor_id or sensor_id != entry.options.get(CONF_BMS, sensor_id):
            raise ServiceValidationError("Seleziona il sensore JK configurato nelle opzioni.")
        meter = data.get(CONF_METER)
        if parked:
            meter = meter or entry.options.get(CONF_METER)
            if meter != entry.options.get(CONF_METER, meter):
                raise ServiceValidationError("Usa il sensore wallbox configurato nelle opzioni.")
        reference = data.get("station_power_w")
        if parked:
            if (
                data["probe"] != "charging29"
                or data["reconnect"]
                or not meter
                or meter == sensor_id
                or reference is not None
            ):
                raise ServiceValidationError(
                    "Per la modalità AC seleziona charging29 e un sensore di potenza della wallbox "
                    "distinto dal JK. Disattiva la riconnessione e ometti la potenza manuale."
                )
            reference = _station_watts(hass, meter)
            if reference is None:
                raise ServiceValidationError(
                    "Serve potenza AC positiva della wallbox in W o kW aggiornata entro 20 s."
                )
        elif meter:
            raise ServiceValidationError("Il sensore wallbox richiede la modalità AC.")
        if reference is not None and (
            data["probe"] not in CHARGING_PROBES or not math.isfinite(reference)
        ):
            raise ServiceValidationError(
                "La potenza misurata alla presa è ammessa solo per una prova di ricarica."
            )
        coordinator = entry.runtime_data

        station_stopped = False
        jk_stopped = False

        @callback
        def on_change(event):
            # Latch even a short interruption between two ELM requests.
            nonlocal station_stopped, jk_stopped
            state = event.data.get("new_state")
            if event.data["entity_id"] == sensor_id:
                jk_stopped |= not valid_sensor(state, dt_util.utcnow())
            elif parked:
                station_stopped |= watts(state, dt_util.utcnow()) is None

        def healthy() -> bool:
            nonlocal station_stopped
            if (
                entry.state is not ConfigEntryState.LOADED
                or entry.runtime_data is not coordinator
                or (trial is not None and not trial.allowed())
                or jk_stopped
                or not _healthy(hass, sensor_id)
            ):
                return False
            if parked and _station_watts(hass, meter) is None:
                station_stopped = True
            return not station_stopped

        lab.check_test({**data, CONF_BMS: sensor_id})
        coordinator.charge_window.clear()
        coordinator.async_update_listeners()
        if not healthy():
            lab.rejected("jk_unavailable")
            raise ServiceValidationError("Sensore JK BMS non numerico o fermo da oltre 20 s.")
        slot = _slot_state(coordinator.address)
        model = entry.data.get(CONF_ADAPTER, AUTO)

        def lookup():
            return bluetooth.async_ble_device_from_address(
                hass, coordinator.address, connectable=True
            )

        if slot == "unknown":
            lab.rejected("slot_unknown")
            coordinator.last_adapter = {
                "status": "slot_unknown",
                "slot_before": slot,
                "attempts": 0,
                "selected": model,
            }
            raise ServiceValidationError("È necessario uno slot BLE libero confermato.")
        if slot == "busy" or lookup() is None:
            lab.rejected("slot_busy" if slot == "busy" else "unavailable")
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
            allowed = slot_now == "free"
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
            unsubscribe = async_track_state_change_event(
                hass, [sensor_id, meter] if parked else [sensor_id], on_change
            )
            coordinator.test_active = True
            success = False
            clean_asleep = False
            try:
                if gatt:
                    mark(lab.run, "D", time())
                    lab.persist()
                lab.transport = BleSerialTransport(factory, model=model)
                lab.transport.on_link = coordinator.async_update_listeners
                coordinator.async_update_listeners()
                report = await run_sweep(
                    lab.transport,
                    retry=retry if data["reconnect"] else None,
                    healthy=healthy,
                    extended=data["extended"],
                    probe=data["probe"],
                    parked_charging=parked,
                )
                success = (
                    report.get("status") in ("ok", "partial")
                    and report.get("disconnect") == "ok"
                    and healthy()
                    and report.get("protocol") != "unconfirmed"
                    and all(r["status"] != "no_data" for r in report.get("reads", ()))
                )
                clean_asleep = (
                    report.get("status") == "no_data_stop"
                    and report.get("disconnect") == "ok"
                    and healthy()
                    and report.get("protocol") != "unconfirmed"
                    and report.get("adapter", {}).get("status") == "ready"
                )
            finally:
                unsubscribe()
                lab.transport = None
                coordinator.test_active = False
                coordinator.async_update_listeners()
                failures = 0 if (success or clean_asleep) else min(4, failures + 1)
                ready = hass.loop.time() + _cooldown(failures)
        report.setdefault("adapter", {}).update(
            slot_before=slot,
            slot_after=_slot_state(coordinator.address),
            cooldown_seconds=_cooldown(failures),
            consecutive_failures=failures,
        )
        coordinator.last_adapter = report["adapter"]
        report["comparison"] = (
            {}
            if report.get("probe") in ("adapter", "gatt")
            else _compare(report["values"] | report.get("probe_values", {}), data)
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
            "healthy_at_end": _healthy(hass, sensor_id) and not jk_stopped,
        }
        if not report["bms"]["healthy_at_end"]:
            report["status"] = "bms_stop"
        if (
            trial is not None
            and not trial.allowed()
            and report["status"] == "bms_stop"
            and report["bms"]["healthy_at_end"]
        ):
            # The shared guard also stops for a cancelled trial or a wallbox transition.
            report["status"] = "trial_stop"
            for part in ("vehicle", "adapter"):
                if report[part].get("status") == "bms_stop":
                    report[part]["status"] = "trial_stop"
        if entry.state is ConfigEntryState.LOADED and entry.runtime_data is coordinator:
            if report.get("finished"):
                lab.record(report, sensor_id, _slot_state)
            coordinator.last_test = report
            if parked and (trial is None or (trial.allowed() and not trial.sample_issue(report))):
                coordinator.charge_window.accept(report, meter, sensor_id)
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

    async def read(call: ServiceCall) -> dict:
        result = await execute(
            {
                "config_entry_id": call.data["config_entry_id"],
                "probe": "battery29",
                "stationary": False,
                "wake_authorized": False,
                "parked_charging": False,
                "extended": False,
                "reconnect": False,
            }
        )
        diag = _format_read_diagnostic(result)
        if result.get("disconnect") != "ok" or result.get("protocol") == "unconfirmed":
            raise ServiceValidationError(
                f"Chiusura della sessione incerta ({diag}). "
                "Controlla adattatore e proxy prima di riprovare."
            )
        if result.get("status") == "no_data_stop":
            if result.get("adapter", {}).get("status") == "ready":
                ecus_no_data = [
                    name
                    for name, info in (result.get("vehicle", {}).get("ecus") or {}).items()
                    if info.get("no_data") and not info.get("valid")
                ]
                summary = (
                    "Veicolo a riposo: nessuna risposta da EVC e LBC. "
                    f"I dati precedenti restano invariati. ({diag})"
                )
                _LOGGER.info("%s", summary)
                return {
                    "status": "vehicle_asleep",
                    "summary": summary,
                    "diagnostic": diag,
                    "adapter_voltage": result.get("adapter_voltage"),
                    "ecus_no_data": ecus_no_data,
                }
            raise ServiceValidationError(f"Lettura interrotta ({diag}).")
        if result.get("status") == "no_values":
            raise ServiceValidationError(f"Nessuna misura valida da EVC e LBC ({diag}).")
        if result.get("status") not in ("ok", "partial"):
            raise ServiceValidationError(
                f"Lettura interrotta. Esito {result.get('status')} ({diag})."
            )
        return {
            "status": result.get("status"),
            "diagnostic": diag,
            "valid_fields": result.get("vehicle", {}).get("valid_fields", []),
        }

    hass.data.setdefault(DOMAIN, {})["twingo_execute"] = execute
    async_register_admin_service(
        hass,
        DOMAIN,
        "twingo_read",
        read,
        schema=vol.Schema({vol.Required("config_entry_id"): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    register_trial(hass, execute)
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE,
        test,
        schema=vol.Schema(
            {
                vol.Required("config_entry_id"): str,
                vol.Optional(CONF_BMS): cv.entity_id,
                vol.Optional("stationary", default=False): bool,
                vol.Optional("wake_authorized", default=False): bool,
                vol.Optional("parked_charging", default=False): bool,
                vol.Optional("station_power_sensor"): cv.entity_id,
                vol.Optional("extended", default=False): bool,
                vol.Optional("probe", default="none"): vol.In((*PROBES, "adapter", "gatt")),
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
