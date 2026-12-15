"""HA lifecycle with no actual BLE hardware."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.obd_ble.const import CONF_PROFILE, DOMAIN
from custom_components.obd_ble.diagnostics import async_get_config_entry_diagnostics
from custom_components.obd_ble.sensor import ObdValueSensor
from custom_components.obd_ble.twingo import SERVICE, _compare
from custom_components.obd_ble.vehicles.renault_twingo import SOURCES, TWINGO


async def test_manual_entry_and_bms_guard(hass):
    address = ":".join(["00"] * 6)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Twingo",
        unique_id=address,
        data={CONF_ADDRESS: address, CONF_PROFILE: TWINGO.key},
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.obd_ble.coordinator.ObdBleCoordinator.start_presence_tracking"
        ) as track,
        patch("custom_components.obd_ble.twingo.bluetooth.async_ble_device_from_address") as lookup,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert entry.runtime_data.update_interval is None
        await entry.runtime_data.async_refresh()
        track.assert_not_called()
        assert (
            len(hass.states.async_entity_ids("sensor"))
            == len(TWINGO.pids) + len(TWINGO.derived) + 2
        )
        assert not hass.states.async_entity_ids("binary_sensor")
        target = "sensor.test_bms"

        async def run(stationary=True):
            return await hass.services.async_call(
                DOMAIN,
                SERVICE,
                {"config_entry_id": entry.entry_id, "bms_sensor": target, "stationary": stationary},
                blocking=True,
                return_response=True,
            )

        with pytest.raises(vol.Invalid):
            await run(False)
        for state in ("unknown", "unavailable", "nan", "inf"):
            hass.states.async_set(target, state)
            with pytest.raises(ServiceValidationError):
                await run()
        lookup.assert_not_called()
        hass.states.async_set(target, "53.2")
        stamp = hass.states.get(target).last_reported
        with (
            patch(
                "custom_components.obd_ble.twingo.dt_util.utcnow",
                return_value=stamp + timedelta(seconds=21),
            ),
            pytest.raises(ServiceValidationError),
        ):
            await run()
        lookup.assert_not_called()
        lookup.return_value = None
        with pytest.raises(ServiceValidationError):
            await run()
        lookup.return_value = object()
        when = "2026-01-02T03:04:05+00:00"
        sample = {"values": {"soc": 55}, "timestamps": {"soc": when}}
        with patch("custom_components.obd_ble.twingo.run_sweep", return_value=sample) as sweep:
            assert await run() == sample
            with pytest.raises(ServiceValidationError):
                await run()
            sweep.assert_awaited_once()
            assert not sweep.await_args.kwargs["extended"]
        assert entry.runtime_data.data.last_success.isoformat() == when
        diag = await async_get_config_entry_diagnostics(hass, entry)
        assert address not in str(diag)
        assert diag["last_valid"] == {"soc": 55}
        soc = next(
            s for s in hass.states.async_all("sensor") if s.attributes.get("sampled_at") == when
        )
        assert soc.attributes["in_last_test"] and not soc.attributes["verified"]
        later = {"values": {}, "timestamps": {}, "status": "no_data_stop"}
        with (
            patch("custom_components.obd_ble.twingo.run_sweep", return_value=later),
            patch.object(hass.loop, "time", return_value=hass.loop.time() + 121),
        ):
            await run()
        old = hass.states.get(soc.entity_id)
        assert old.state == soc.state and old.attributes["sampled_at"] == when
        assert not old.attributes["in_last_test"]
        assert entry.runtime_data.data.last_success.isoformat() == when
        assert await hass.config_entries.async_unload(entry.entry_id)


def test_comparison_does_not_substitute_or_mix_sources():
    values = {"soc_lbc": 67.24, "range": 123, "odometer": 1000, "peb_odometer": 1001}
    comparisons = _compare(
        values, {"dashboard_soc": 67, "dashboard_range": 122, "dashboard_odometer": 1000}
    )
    assert comparisons["soc"] == {"dashboard": 67, "measured": None, "delta": None}
    assert comparisons["soc_lbc"]["delta"] == 0.24
    assert comparisons["range"]["delta"] == 1
    assert comparisons["odometer"]["delta"] == 0 and comparisons["peb_odometer"]["delta"] == 1
    assert "soc" not in values
    assert _compare(values, {}) == {}


@pytest.mark.parametrize(
    ("key", "source", "raw", "expected"),
    [
        ("soc", None, 0, "unknown"),
        ("soc", "7E4/015B", 22, "unknown"),
        ("soc", "7E4/222002", 33, "33.0"),
        ("soc_lbc", None, 34, "unknown"),
        ("range", None, 175, "175.0"),
        ("range", "7E4/0000", 135, "unknown"),
    ],
)
async def test_restore_sensor_after_upgrade(hass, key, source, raw, expected):
    address = ":".join(["00"] * 6)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Twingo",
        unique_id=address,
        data={CONF_ADDRESS: address, CONF_PROFILE: TWINGO.key},
    )
    entry.add_to_hass(hass)
    stamp = "2026-03-01T10:00:00+00:00"

    async def data(sensor):
        return SimpleNamespace(native_value=raw) if sensor._key == key else None

    async def state(sensor):
        return SimpleNamespace(attributes={"obd_source": source, "sampled_at": stamp})

    with (
        patch.object(ObdValueSensor, "async_get_last_sensor_data", data),
        patch.object(ObdValueSensor, "async_get_last_state", state),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        restored = next(
            s
            for s in hass.states.async_all("sensor")
            if s.attributes.get("obd_source") == SOURCES[key]
        )
        assert restored.state == expected
        assert restored.attributes["sampled_at"] == (None if expected == "unknown" else stamp)
        assert not restored.attributes["in_last_test"]
        assert await hass.config_entries.async_unload(entry.entry_id)
