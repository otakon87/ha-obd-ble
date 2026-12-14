"""Config flow: BLE discovery or manual MAC, vehicle profile, poll options."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_ADAPTER,
    CONF_CHARGING_INTERVAL,
    CONF_IDLE_INTERVAL,
    CONF_PROFILE,
    CONF_VEHICLE_KEY,
    DEFAULT_CHARGING_INTERVAL_SECONDS,
    DEFAULT_IDLE_INTERVAL_SECONDS,
    DOMAIN,
    MIN_INTERVAL_SECONDS,
)
from .elm.adapters import AUTO, LAYOUTS, candidates
from .elm.transport import ADVERTISED_SERVICE_UUIDS
from .vehicles.registry import PROFILES

_MAC_RE = re.compile(r"^(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")

_OBD_NAME_HINTS = ("veepeak", "obd", "vlink", "elm")


def _adapter_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[
                SelectOptionDict(value=AUTO, label="Auto (GATT)"),
                *(SelectOptionDict(value=p.key, label=p.label) for p in LAYOUTS.values()),
            ],
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


def _profile_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[
                SelectOptionDict(value=profile.key, label=profile.name)
                for profile in PROFILES.values()
            ],
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


def _looks_like_obd(service_info: BluetoothServiceInfoBleak) -> bool:
    if candidates(service_info.name, service_info.service_uuids):
        return True
    known = {uuid.lower() for uuid in ADVERTISED_SERVICE_UUIDS}
    if {uuid.lower() for uuid in service_info.service_uuids} & known:
        return True
    name = (service_info.name or "").lower()
    return any(hint in name for hint in _OBD_NAME_HINTS)


def _device_label(service_info: BluetoothServiceInfoBleak) -> str:
    name = service_info.name or "Unknown"
    label = f"{name} ({service_info.address}) RSSI {service_info.rssi} dBm"
    if _looks_like_obd(service_info):
        label += " — likely OBD adapter"
        for key in candidates(name, service_info.service_uuids):
            label += f" · {LAYOUTS[key].label}?"
    if not service_info.connectable:
        label += " [not connectable]"
    return label


class ObdBleConfigFlow(ConfigFlow, domain=DOMAIN):
    """Per-car setup; unique id is the adapter MAC."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovery_info: BluetoothServiceInfoBleak | None = None

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """A matching adapter started advertising."""
        if not discovery_info.connectable:
            return self.async_abort(reason="not_connectable")
        if self._reserved(discovery_info.address):
            return self.async_abort(reason="already_configured")
        await self.async_set_unique_id(format_mac(discovery_info.address))
        self._abort_if_unique_id_configured()
        self._discovery_info = discovery_info
        self.context["title_placeholders"] = {"name": discovery_info.name or discovery_info.address}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the vehicle profile for a discovered adapter."""
        assert self._discovery_info is not None
        if user_input is not None:
            # The existing Twingo may have been reconfigured while this form was open.
            self._abort_if_unique_id_configured()
            if self._reserved(self._discovery_info.address):
                return self.async_abort(reason="already_configured")
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={
                    CONF_ADDRESS: self._discovery_info.address,
                    CONF_PROFILE: user_input[CONF_PROFILE],
                    CONF_ADAPTER: user_input.get(CONF_ADAPTER, AUTO),
                },
            )

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME): str,
                    vol.Required(CONF_PROFILE): _profile_selector(),
                    vol.Optional(CONF_ADAPTER, default=AUTO): _adapter_selector(),
                }
            ),
            description_placeholders={
                "name": self._discovery_info.name or self._discovery_info.address,
                "address": self._discovery_info.address,
            },
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manual setup: choose a discovered adapter or type a MAC."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip()
            if not _MAC_RE.match(address):
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                if self._reserved(address):
                    return self.async_abort(reason="already_configured")
                await self.async_set_unique_id(format_mac(address), raise_on_progress=False)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={
                        CONF_ADDRESS: address.upper().replace("-", ":"),
                        CONF_PROFILE: user_input[CONF_PROFILE],
                        CONF_ADAPTER: user_input.get(CONF_ADAPTER, AUTO),
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): self._devices(),
                    vol.Required(CONF_NAME): str,
                    vol.Required(CONF_PROFILE): _profile_selector(),
                    vol.Optional(CONF_ADAPTER, default=AUTO): _adapter_selector(),
                }
            ),
            errors=errors,
        )

    def _reserved(self, address: str, current: str | None = None) -> bool:
        # Legacy sensor IDs may still use the original address as their prefix.
        return any(
            key and format_mac(key) == format_mac(address) and e.data.get(CONF_ADDRESS) != current
            for e in self.hass.config_entries.async_entries(DOMAIN)
            if (key := e.data.get(CONF_VEHICLE_KEY))
        )

    def _devices(self, current: str | None = None) -> SelectSelector:
        # Unfiltered on purpose: listing every advertisement HA's Bluetooth stack can
        # see (including non-connectable proxy sightings) makes this step double as a
        # diagnostic — an empty list means HA has no working radio/proxy, not that the
        # adapter merely failed to match a filter.
        current_addresses = self._async_current_ids(include_ignore=False)
        if current:
            current_addresses.discard(format_mac(current))
        all_advertisements = bluetooth.async_discovered_service_info(self.hass, connectable=False)
        discovered = [
            service_info
            for service_info in all_advertisements
            if format_mac(service_info.address) not in current_addresses
            and not self._reserved(service_info.address, current)
        ]
        discovered.sort(key=lambda info: (not _looks_like_obd(info), -info.rssi))
        options = [
            SelectOptionDict(value=service_info.address, label=_device_label(service_info))
            for service_info in discovered
        ]

        return SelectSelector(
            SelectSelectorConfig(
                options=options, custom_value=True, mode=SelectSelectorMode.DROPDOWN
            )
        )

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        """Replace the adapter without creating a second car or polling interval."""
        entry = self._get_reconfigure_entry()
        if not PROFILES[entry.data[CONF_PROFILE]].manual_only:
            return self.async_abort(reason="manual_only")
        current = entry.data[CONF_ADDRESS]
        errors = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip()
            if not _MAC_RE.fullmatch(address):
                errors[CONF_ADDRESS] = "invalid_address"
            elif getattr(getattr(entry, "runtime_data", None), "test_active", False):
                errors["base"] = "test_active"
            else:
                address = address.upper().replace("-", ":")
                unique_id = format_mac(address)
                if self._reserved(address, current) or any(
                    e.entry_id != entry.entry_id and e.unique_id == unique_id
                    for e in self.hass.config_entries.async_entries(DOMAIN)
                ):
                    return self.async_abort(reason="already_configured")
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=unique_id,
                    data_updates={
                        CONF_ADDRESS: address,
                        CONF_ADAPTER: user_input[CONF_ADAPTER],
                        CONF_VEHICLE_KEY: entry.data.get(CONF_VEHICLE_KEY, current),
                    },
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS, default=current): self._devices(current),
                    vol.Required(
                        CONF_ADAPTER, default=entry.data.get(CONF_ADAPTER, AUTO)
                    ): _adapter_selector(),
                }
            ),
            errors=errors,
        )

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        profile = PROFILES.get(config_entry.data.get(CONF_PROFILE))
        return not (profile and profile.manual_only)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ObdBleOptionsFlow:
        return ObdBleOptionsFlow()


class ObdBleOptionsFlow(OptionsFlow):
    """Poll interval tuning."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            # The existing Twingo may have been reconfigured while this form was open.
            self._abort_if_unique_id_configured()
            if self._reserved(self._discovery_info.address):
                return self.async_abort(reason="already_configured")
            return self.async_create_entry(data=user_input)

        options = self.config_entry.options
        interval_selector = NumberSelector(
            NumberSelectorConfig(
                min=MIN_INTERVAL_SECONDS,
                max=3600,
                step=10,
                unit_of_measurement="s",
                mode=NumberSelectorMode.BOX,
            )
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_IDLE_INTERVAL,
                        default=options.get(CONF_IDLE_INTERVAL, DEFAULT_IDLE_INTERVAL_SECONDS),
                    ): interval_selector,
                    vol.Required(
                        CONF_CHARGING_INTERVAL,
                        default=options.get(
                            CONF_CHARGING_INTERVAL, DEFAULT_CHARGING_INTERVAL_SECONDS
                        ),
                    ): interval_selector,
                }
            ),
        )
