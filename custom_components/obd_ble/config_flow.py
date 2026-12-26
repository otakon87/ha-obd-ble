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
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .charge_control import FIELDS as CONTROL_FIELDS
from .charge_control import MODES
from .charge_window import FIELDS
from .const import (
    CONF_ADAPTER,
    CONF_BMS,
    CONF_CHARGING_INTERVAL,
    CONF_IDLE_INTERVAL,
    CONF_METER,
    CONF_PROFILE,
    CONF_VEHICLE_KEY,
    DEFAULT_CHARGING_INTERVAL_SECONDS,
    DEFAULT_IDLE_INTERVAL_SECONDS,
    DOMAIN,
    MIN_INTERVAL_SECONDS,
)
from .elm.adapters import AUTO, LAYOUTS, candidates
from .elm.transport import ADVERTISED_SERVICE_UUIDS
from .lab import SENSORS
from .vehicles.registry import PROFILES
from .vehicles.renault_twingo import TWINGO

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
            runtime = getattr(entry, "runtime_data", None)
            if not _MAC_RE.fullmatch(address):
                errors[CONF_ADDRESS] = "invalid_address"
            elif (
                getattr(getattr(runtime, "trial", None), "active", False)
                or getattr(runtime, "test_active", False)
                or getattr(getattr(runtime, "lab", None), "run", None)
            ):
                errors["base"] = "test_active"
            else:
                address = address.upper().replace("-", ":")
                unique_id = format_mac(address)
                if self._reserved(address, current) or any(
                    e.entry_id != entry.entry_id and e.unique_id == unique_id
                    for e in self.hass.config_entries.async_entries(DOMAIN)
                ):
                    return self.async_abort(reason="already_configured")
                return self.async_update_and_abort(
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
        return True

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ObdBleOptionsFlow:
        return ObdBleOptionsFlow()


class ObdBleOptionsFlow(OptionsFlow):
    """Poll interval tuning."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self.config_entry.data.get(CONF_PROFILE) == TWINGO.key:
            return self.async_show_menu(
                step_id="init", menu_options=["settings", "battery", "charge", "control"]
            )
        if user_input is not None:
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

    def _apply_group(self, coordinator, keys, choice):
        """Only change the selected group on explicit request. Respect user disables."""
        if choice == "keep":
            return
        registry = er.async_get(self.hass)
        for key in keys:
            uid = f"{coordinator.vehicle_key}_{key}"
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, uid)
            entity = registry.async_get(entity_id) if entity_id else None
            if not entity or entity.config_entry_id != self.config_entry.entry_id:
                continue
            if entity.disabled_by not in (None, er.RegistryEntryDisabler.INTEGRATION):
                continue
            target = None if choice == "enable" else er.RegistryEntryDisabler.INTEGRATION
            if entity.disabled_by != target:
                registry.async_update_entity(entity_id, disabled_by=target)

    async def async_step_settings(self, user_input=None):
        entry = self.config_entry
        coord = getattr(entry, "runtime_data", None)
        if not coord or not coord.profile.manual_only:
            return self.async_abort(reason="not_ready")
        if coord.trial.active or coord.test_active or coord.lab.run or coord.lab.post_cancel:
            return self.async_abort(reason="busy")
        errors = {}
        groups = {
            "charge_fields": ["charge_" + k for k in FIELDS],
            "experiments": [p.key for p in TWINGO.pids if not p.enabled_default],
            "diagnostics": ["lab_" + k for k in SENSORS],
        }
        if user_input is not None:
            jk = user_input[CONF_BMS]
            station = user_input.get(CONF_METER)
            state = self.hass.states.get(station) if station else None
            if station == jk:
                errors[CONF_METER] = "same_sensor"
            elif station and (
                not state or state.attributes.get("unit_of_measurement") not in ("W", "kW")
            ):
                errors[CONF_METER] = "power_unit"
            elif not self.hass.states.get(jk):
                errors[CONF_BMS] = "missing"
            else:
                for name, keys in groups.items():
                    self._apply_group(coord, keys, user_input.get(name, "keep"))
                coord.charge_window.stop("opzioni_modificate")
                options = {k: user_input[k] for k in (CONF_BMS, CONF_METER) if user_input.get(k)}
                previous = dict(entry.options)
                previous.pop(CONF_METER, None)
                if "control_mode" in previous and (
                    station != entry.options.get(CONF_METER) or jk != entry.options.get(CONF_BMS)
                ):
                    previous["control_mode"] = "manual"
                return self.async_create_entry(data=previous | options)
        sensor = EntitySelector(EntitySelectorConfig(domain="sensor"))
        choice = SelectSelector(
            SelectSelectorConfig(options=["keep", "enable", "disable"], translation_key="group")
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_BMS): sensor,
                vol.Optional(CONF_METER): sensor,
                **{vol.Optional(name, default="keep"): choice for name in groups},
            }
        )
        return self.async_show_form(
            step_id="settings",
            errors=errors,
            data_schema=self.add_suggested_values_to_schema(schema, user_input or entry.options),
        )

    async def async_step_battery(self, user_input=None):
        return await self._read(False, user_input)

    async def async_step_charge(self, user_input=None):
        return await self._read(True, user_input)

    async def _read(self, parked, user_input):
        entry = self.config_entry
        if (
            entry.data.get(CONF_PROFILE) != TWINGO.key
            or not entry.options.get(CONF_BMS)
            or (parked and not entry.options.get(CONF_METER))
        ):
            return self.async_abort(reason="setup_first")
        if user_input is not None and user_input.get("confirm") is True:
            if self._read_address != entry.data[CONF_ADDRESS]:
                return self.async_abort(reason="not_ready")
            try:
                result = await self.hass.services.async_call(
                    DOMAIN,
                    "twingo_test",
                    {
                        "config_entry_id": entry.entry_id,
                        "probe": "charging29" if parked else "battery29",
                        "parked_charging": parked,
                    },
                    blocking=True,
                    return_response=True,
                )
            except HomeAssistantError as exc:
                return self.async_abort(
                    reason="blocked", description_placeholders={"error": str(exc)}
                )
            return self.async_abort(
                reason="read_result",
                description_placeholders={
                    "status": str(result["status"]),
                    "count": str(sum(r["status"] == "ok" for r in result["reads"])),
                    "disconnect": str(result["disconnect"]),
                },
            )
        self._read_address = entry.data[CONF_ADDRESS]
        return self.async_show_form(
            step_id="charge" if parked else "battery",
            errors={"confirm": "confirmation"} if user_input is not None else {},
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
        )

    async def async_step_control(self, user_input=None):
        entry = self.config_entry
        coord = getattr(entry, "runtime_data", None)
        if not coord or not coord.profile.manual_only:
            return self.async_abort(reason="not_ready")
        if coord.trial.active or coord.lab.run or coord.test_active or coord.control.busy:
            return self.async_abort(reason="busy")
        if not entry.options.get(CONF_BMS) or not entry.options.get(CONF_METER):
            return self.async_abort(reason="setup_first")
        errors = {}
        if user_input is not None:
            options = dict(entry.options) | user_input
            ids = [options.get(k) for k in (CONF_BMS, CONF_METER, *CONTROL_FIELDS)]
            if options["control_mode"] == "manual":
                return self.async_create_entry(data=options)
            if not all(i and self.hass.states.get(i) for i in ids):
                errors["base"] = "missing"
            elif len(set(ids)) != len(ids):
                errors["base"] = "same_sensor"
            else:
                return self.async_create_entry(data=options)
        schema = vol.Schema(
            {
                vol.Required("control_mode", default="manual"): SelectSelector(
                    SelectSelectorConfig(options=list(MODES), translation_key="control_mode")
                ),
                **{
                    vol.Optional(k): EntitySelector(
                        EntitySelectorConfig(
                            domain="input_number" if k == "target_entity" else "sensor"
                        )
                    )
                    for k in CONTROL_FIELDS
                },
                vol.Required("read_interval", default=300): NumberSelector(
                    NumberSelectorConfig(min=150, max=600, step=30, unit_of_measurement="s")
                ),
                vol.Required("loss_policy", default="alert"): SelectSelector(
                    SelectSelectorConfig(options=["alert", "pause"], translation_key="loss_policy")
                ),
            }
        )
        return self.async_show_form(
            step_id="control",
            errors=errors,
            data_schema=self.add_suggested_values_to_schema(schema, user_input or entry.options),
        )
