"""OBD BLE Vehicle Monitor: poll a car over a Bluetooth LE OBD-II adapter."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .charge_control import ChargeControl
from .charge_trial import ChargeTrial
from .charge_window import ChargeWindow
from .const import (
    CONF_ADAPTER,
    CONF_CHARGING_INTERVAL,
    CONF_IDLE_INTERVAL,
    CONF_PROFILE,
    DEFAULT_CHARGING_INTERVAL_SECONDS,
    DEFAULT_IDLE_INTERVAL_SECONDS,
    DOMAIN,
    FRONTEND_CARD_FILENAME,
    FRONTEND_URL_BASE,
    FRONTEND_VERSION,
)
from .coordinator import ObdBleCoordinator
from .elm.adapters import AUTO
from .lab import Lab, register_lab, storage
from .twingo import register_test
from .vehicles.registry import get_profile

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]

type ObdBleConfigEntry = ConfigEntry[ObdBleCoordinator]

_FRONTEND_REGISTERED = "frontend_registered"


async def _async_register_frontend(hass: HomeAssistant) -> None:
    """Serve the bundled dashboard card and load it on every dashboard.

    add_extra_js_url means installing the integration installs the card —
    no manual Lovelace resource management.
    """
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get(_FRONTEND_REGISTERED):
        return
    domain_data[_FRONTEND_REGISTERED] = True
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                FRONTEND_URL_BASE,
                str(Path(__file__).parent / "frontend"),
                cache_headers=True,
            )
        ]
    )
    add_extra_js_url(hass, f"{FRONTEND_URL_BASE}/{FRONTEND_CARD_FILENAME}?v={FRONTEND_VERSION}")


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    register_test(hass)
    register_lab(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ObdBleConfigEntry) -> bool:
    profile = get_profile(entry.data[CONF_PROFILE])
    coordinator = ObdBleCoordinator(hass, entry, profile)
    if profile.manual_only:
        coordinator.charge_window = ChargeWindow(hass, coordinator)
        entry.async_on_unload(coordinator.charge_window.clear)
        coordinator.trial = ChargeTrial(hass, entry, coordinator)
        entry.async_on_unload(coordinator.trial.stop)
        coordinator.lab = Lab(hass, entry, coordinator)
        await coordinator.lab.setup()
        coordinator.control = ChargeControl(
            hass, entry, coordinator, hass.data[DOMAIN]["twingo_execute"]
        )
        entry.async_on_unload(coordinator.control.close)
        # Retire only our legacy BLE connection, retaining the device identifier.
        registry = dr.async_get(hass)
        identifier = (DOMAIN, coordinator.vehicle_key)
        if hasattr(registry, "async_get_device_by_identifier"):
            device = registry.async_get_device_by_identifier(identifier, entry.entry_id)
        else:
            device = registry.async_get_device(identifiers={identifier})
            if device and device.config_entries != {entry.entry_id}:
                device = None
        if device:
            old = {(dr.CONNECTION_BLUETOOTH, dr.format_mac(coordinator.vehicle_key))}
            if old & device.connections:
                registry.async_update_device(device.id, new_connections=device.connections - old)
    else:
        await _async_register_frontend(hass)
        entry.async_on_unload(coordinator.start_presence_tracking())

    # First refresh returns quickly with an empty snapshot when the car is
    # away — setup must not depend on the vehicle being home.
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    platforms = [Platform.SENSOR] if profile.manual_only else PLATFORMS
    await hass.config_entries.async_forward_entry_setups(entry, platforms)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ObdBleConfigEntry) -> None:
    """Reload only for real options changes.

    The coordinator also writes to entry.data at runtime (first VIN read),
    which fires this listener too — that must not bounce the integration.
    """
    coordinator = entry.runtime_data
    if coordinator.profile.manual_only:
        if coordinator.address != entry.data[
            CONF_ADDRESS
        ] or coordinator.lab.model != entry.data.get(CONF_ADAPTER, AUTO):
            await hass.config_entries.async_reload(entry.entry_id)
            return
        if coordinator.control.options != entry.options:
            coordinator.control.configure()
            coordinator.async_update_listeners()
        return
    requested = (
        timedelta(seconds=entry.options.get(CONF_IDLE_INTERVAL, DEFAULT_IDLE_INTERVAL_SECONDS)),
        timedelta(
            seconds=entry.options.get(CONF_CHARGING_INTERVAL, DEFAULT_CHARGING_INTERVAL_SECONDS)
        ),
    )
    if requested == coordinator.applied_options:
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ObdBleConfigEntry) -> bool:
    platforms = [Platform.SENSOR] if entry.runtime_data.profile.manual_only else PLATFORMS
    if entry.runtime_data.profile.manual_only and entry.runtime_data.test_active:
        return False
    unloaded = await hass.config_entries.async_unload_platforms(entry, platforms)
    if unloaded and entry.runtime_data.profile.manual_only:
        entry.runtime_data.trial.stop()
        await entry.runtime_data.lab.unload()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ObdBleConfigEntry) -> None:
    await storage(hass, entry).async_remove()
