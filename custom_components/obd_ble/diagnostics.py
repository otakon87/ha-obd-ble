"""Diagnostics dump: decoded snapshot + raw ELM transcript.

The transcript is the tool for verifying PID formulas and adding new
vehicles — download diagnostics while the car is awake and every raw
response line is in there.
"""

from __future__ import annotations

from time import monotonic
from typing import Any

from habluetooth import get_manager
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from . import ObdBleConfigEntry
from .const import CONF_ADAPTER, CONF_VIN
from .elm.adapters import AUTO, LAYOUTS

REDACT = {CONF_ADDRESS, CONF_VIN}


def _passive_status(address: str) -> dict:
    """Snapshot of the existing HA Bluetooth cache. Never infer ignition or sleep."""
    status = {
        "last_advertisement_age_s": None,
        "power_state": "unknown",
        "wake_command_enabled": False,
    }
    try:
        info = get_manager().async_last_service_info(address, True)
        if info and info.time:
            status["last_advertisement_age_s"] = max(0, round(monotonic() - info.time))
    except (RuntimeError, AttributeError):
        pass
    return status


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ObdBleConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    data = coordinator.data
    if coordinator.profile.manual_only:
        selected = entry.data.get(CONF_ADAPTER, AUTO)
        detected = (coordinator.last_adapter or {}).get("gatt", {}).get("layout")
        profile = LAYOUTS.get(detected or selected)
        return {
            "adapter": {
                "selected": selected,
                "status": "not_tested",
                "standby": profile.standby if profile else "unknown",
                "wake": profile.wake if profile else "unknown",
                **(coordinator.last_adapter or {}),
                **_passive_status(coordinator.address),
            },
            "lab": {
                "active": bool(coordinator.lab.run),
                "values": coordinator.lab.values(),
                "last_observation": coordinator.lab.live,
            },
            "vehicle": coordinator.last_vehicle or {"status": "not_tested"},
            "charge_trial": coordinator.trial.snapshot(),
            "charge_control": coordinator.control.snapshot(),
            "local_charge": coordinator.charge_window.diagnostics(),
            "profile": coordinator.profile.key,
            "verified": False,
            "last_test": coordinator.last_test,
            "last_valid": data.values,
            "timestamps": data.timestamps,
        }
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), REDACT),
            "options": dict(entry.options),
        },
        "profile": coordinator.profile.key,
        "snapshot": None
        if data is None
        else {
            "values": data.values,
            "adapter_voltage": data.adapter_voltage,
            "present": data.present,
            "car_awake": data.car_awake,
            "charging": data.charging,
            "last_success": data.last_success.isoformat() if data.last_success else None,
        },
        "transcript": [
            {"cmd": cmd, "response": response} for cmd, response in coordinator.last_transcript
        ],
    }
