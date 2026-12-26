"""Sensors generated from the vehicle profile's PID table."""

from __future__ import annotations

import logging
from datetime import datetime

from habluetooth import get_manager
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ObdBleConfigEntry
from .charge_window import FIELDS
from .coordinator import ObdBleCoordinator
from .entity import ObdBleEntity
from .lab import SENSORS
from .twingo import _format_read_diagnostic
from .vehicles.renault_twingo import PRIMARY, SOURCES, UNCHANGED_FROM_A1

_LOGGER = logging.getLogger(__name__)


def _device_class(value: str | None) -> SensorDeviceClass | None:
    if value is None:
        return None
    try:
        return SensorDeviceClass(value)
    except ValueError:
        _LOGGER.warning("Unknown sensor device class %r", value)
        return None


def _state_class(value: str | None) -> SensorStateClass | None:
    if value is None:
        return None
    try:
        return SensorStateClass(value)
    except ValueError:
        _LOGGER.warning("Unknown sensor state class %r", value)
        return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ObdBleConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[ObdBleEntity] = []
    if coordinator.profile.manual_only:
        entities.append(ControlSensor(coordinator))
        entities.extend(ChargingSensor(coordinator, key) for key in FIELDS)
        entities.extend(LabSensor(coordinator, k, n, u) for k, (n, u) in SENSORS.items())

    for item in (*coordinator.profile.pids, *coordinator.profile.derived):
        description = SensorEntityDescription(
            key=item.key,
            name=item.name,
            native_unit_of_measurement=item.unit,
            device_class=_device_class(item.device_class),
            state_class=_state_class(item.state_class),
            icon=item.icon,
            entity_registry_enabled_default=item.enabled_default,
            entity_category=EntityCategory.DIAGNOSTIC
            if coordinator.profile.manual_only and item.key not in PRIMARY
            else None,
            suggested_display_precision=item.precision,
        )
        entities.append(ObdValueSensor(coordinator, description))

    if coordinator.profile.manual_only:
        entities.append(
            ObdValueSensor(
                coordinator,
                SensorEntityDescription(
                    key="adapter_voltage",
                    name="Ultima tensione adattatore",
                    native_unit_of_measurement="V",
                    device_class=SensorDeviceClass.VOLTAGE,
                    suggested_display_precision=1,
                ),
            )
        )
    else:
        entities.append(
            ObdAdapterVoltageSensor(
                coordinator,
                SensorEntityDescription(
                    key="adapter_voltage",
                    name="12V battery voltage",
                    native_unit_of_measurement="V",
                    device_class=SensorDeviceClass.VOLTAGE,
                    state_class=SensorStateClass.MEASUREMENT,
                    suggested_display_precision=1,
                ),
            )
        )
    entities.append(
        ObdLastPollSensor(
            coordinator,
            SensorEntityDescription(
                key="last_poll",
                name="Ultima lettura valida"
                if coordinator.profile.manual_only
                else "Last successful poll",
                device_class=SensorDeviceClass.TIMESTAMP,
                entity_category=EntityCategory.DIAGNOSTIC,
            ),
        )
    )

    async_add_entities(entities)


class ChargingSensor(ObdBleEntity, SensorEntity):
    """Ephemeral observations, never loaded from HA restore state."""

    def __init__(self, coord, key):
        super().__init__(coord, "charge_" + key)
        self.field = key
        name, unit, _ = FIELDS[key]
        self.entity_description = SensorEntityDescription(
            key=self._key,
            name=name + " (sperimentale)",
            native_unit_of_measurement=unit,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
        )

    @property
    def available(self):
        return self.field in self.coordinator.charge_window.samples

    @property
    def native_value(self):
        return self.coordinator.charge_window.samples.get(self.field)

    @property
    def extra_state_attributes(self):
        window = self.coordinator.charge_window
        return {
            **window.diagnostics(),
            "source": FIELDS[self.field][2],
            "sampled_at": window.stamps.get(self.field),
            "verified": False,
        }


class LabSensor(ObdBleEntity, SensorEntity):
    """Opt-in diagnostics, never restored from a different adapter."""

    def __init__(self, coord, key, name, unit):
        super().__init__(coord, "lab_" + key)
        self.field = key
        self.entity_description = SensorEntityDescription(
            key="lab_" + key,
            name=name,
            native_unit_of_measurement=unit,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
        )

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        if self.field == "age":
            from datetime import timedelta

            from homeassistant.core import callback
            from homeassistant.helpers.event import async_track_time_interval

            @callback
            def update(_):
                self.async_write_ha_state()

            self.async_on_remove(async_track_time_interval(self.hass, update, timedelta(minutes=1)))

    @property
    def native_value(self):
        return self.coordinator.lab.values().get(self.field)


class ObdValueSensor(ObdBleEntity, RestoreSensor):
    """A decoded PID or derived value; holds last reading across restarts."""

    def __init__(
        self, coordinator: ObdBleCoordinator, description: SensorEntityDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._restored_value: float | None = None
        self._restored_time: str | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.coordinator.data and self.coordinator.data.values.get(self._key) is not None:
            return
        if (stored := await self.async_get_last_sensor_data()) is not None and isinstance(
            stored.native_value, (int, float)
        ):
            if self.coordinator.profile.manual_only:
                if self._key == "adapter_voltage":
                    return  # Do not carry voltage from a replaced adapter.
                state = await self.async_get_last_state()
                if not state or not (stamp := state.attributes.get("sampled_at")):
                    return
                source = state.attributes.get("obd_source")
                if source is None:
                    if self._key not in UNCHANGED_FROM_A1:
                        return
                elif source != SOURCES[self._key]:
                    return
                self._restored_time = stamp
            self._restored_value = float(stored.native_value)

    @property
    def extra_state_attributes(self) -> dict | None:
        if not self.coordinator.profile.manual_only:
            return None
        stamp = self.coordinator.data.timestamps.get(self._key, self._restored_time)
        test = self.coordinator.last_test or {}
        return {
            "verified": False,
            "quality": (
                "riscontro_quadro"
                if self._key in {"odometer", "range"}
                else "stima_centralina"
                if self._key in {"soh_29", "soh"}
                else "calcolato"
                if self._key == "spread_mv"
                else "lettura"
                if self._key in PRIMARY or self._key == "adapter_voltage"
                else "sperimentale"
            ),
            "restored_sample": bool(stamp and self._key not in self.coordinator.data.timestamps),
            "obd_source": SOURCES[self._key],
            "sampled_at": stamp,
            "in_last_test": self._key in test.get("timestamps", {}),
        }

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if data and self._key == "adapter_voltage" and data.adapter_voltage is not None:
            return data.adapter_voltage
        if data is not None and (value := data.values.get(self._key)) is not None:
            return value
        return self._restored_value


class ObdAdapterVoltageSensor(ObdBleEntity, RestoreSensor):
    """The adapter's own measurement of the car's 12 V rail (ATRV)."""

    def __init__(
        self, coordinator: ObdBleCoordinator, description: SensorEntityDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._restored_value: float | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (stored := await self.async_get_last_sensor_data()) is not None and isinstance(
            stored.native_value, (int, float)
        ):
            self._restored_value = float(stored.native_value)

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if data is not None and data.adapter_voltage is not None:
            return data.adapter_voltage
        return self._restored_value


class ObdLastPollSensor(ObdBleEntity, RestoreSensor):
    """Timestamp of the last cycle that actually reached the adapter."""

    def __init__(
        self, coordinator: ObdBleCoordinator, description: SensorEntityDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._restored_value: datetime | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (stored := await self.async_get_last_sensor_data()) is not None and isinstance(
            stored.native_value, datetime
        ):
            self._restored_value = stored.native_value

    @property
    def native_value(self) -> datetime | None:
        data = self.coordinator.data
        if data is not None and data.last_success is not None:
            return data.last_success
        return self._restored_value


class ControlSensor(ObdBleEntity, SensorEntity):
    """No restored decisions and no direct calls to the EVSE."""

    _attr_name = "Gestione ricarica"
    _attr_icon = "mdi:ev-station"

    def __init__(self, coord):
        super().__init__(coord, "charge_control")
        self.entity_id = "sensor.twingo_gestione_ricarica"

    @property
    def native_value(self):
        return self.coordinator.control.state

    @property
    def extra_state_attributes(self):
        coord = self.coordinator
        stats = coord.lab.values()
        attrs = coord.control.snapshot()
        attrs.pop("state")
        attrs.update(
            {
                key: stats.get(key)
                for key in ("model", "ble", "elm", "errors", "last_link", "duration", "ecu")
            }
        )
        test = coord.last_test or {}
        if test.get("probe") == "battery29":
            vehicle = test.get("vehicle", {})
            attrs["esito_lettura"] = {
                "partial": "Parziale",
                "ok": "Completa",
                "no_data_stop": "Veicolo a riposo (nessuna risposta da EVC e LBC)",
                "no_values": "Nessun dato valido",
            }.get(test.get("status"), "Interrotta")
            attrs["diagnostica_lettura"] = _format_read_diagnostic(test)
            attrs["ultimo_tentativo"] = test.get("finished")
            attrs["misure_valide"] = len(vehicle.get("valid_fields", []))
            attrs["centraline_senza_dati"] = [
                ecu
                for ecu, info in vehicle.get("ecus", {}).items()
                if info["no_data"] and not info["valid"]
            ]
        attrs["adapter_status"] = (coord.last_adapter or {}).get("status")
        attrs["rssi_cache"] = None
        try:
            info = get_manager().async_last_service_info(coord.address, True)
            if info and isinstance(info.rssi, int):
                attrs["rssi_cache"] = info.rssi
        except (RuntimeError, AttributeError):
            pass
        return attrs
