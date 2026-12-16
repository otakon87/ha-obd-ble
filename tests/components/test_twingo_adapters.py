"""Adapter selection, bounded connections and HA identity with no real radio."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.obd_ble import diagnostics, twingo
from custom_components.obd_ble.elm import transport
from custom_components.obd_ble.elm.adapters import AUTO, VEEPEAK, VGATE, candidates, uuid128
from custom_components.obd_ble.vehicles import twingo_sweep
from custom_components.obd_ble.vehicles.renault_twingo import TWINGO
from scripts.twingo_smoke import Adapter

MAC = "AA:BB:CC:DD:EE:FF"
OTHER = "11:22:33:44:55:66"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(transport, "RETRY_DELAY", 0)
    monkeypatch.setattr(twingo_sweep, "GAP_SECONDS", 0)


@pytest.mark.parametrize(
    ("name", "services", "keys"),
    [
        ("IOS-Vlink", [], [VGATE]),
        ("iCar Pro 2S", [], [VGATE]),
        ("Vgate", [], [VGATE]),
        (None, ["18F0"], [VGATE]),
        ("VEEPEAK", [], [VEEPEAK]),
        ("X", [uuid128("fff0")], [VEEPEAK]),
        ("JK BMS", [], []),
        ("unknown", ["fff0", "18f0"], [VEEPEAK, VGATE]),
    ],
)
def test_candidates(name, services, keys):
    assert candidates(name, services) == keys


async def run(*adapters, model=AUTO, probe="adapter", retry=None, healthy=lambda: True):
    link = transport.BleSerialTransport(AsyncMock(return_value=object()), model=model)
    with patch("bleak.BleakClient", side_effect=adapters):
        return await twingo_sweep.run_sweep(
            link, extended=False, healthy=healthy, probe=probe, retry=retry
        )


@pytest.mark.parametrize("model", [VEEPEAK, VGATE])
@pytest.mark.parametrize("manual", [True, False])
@pytest.mark.parametrize(
    "probe", ["adapter", "none", "battery29", "charging11", "charging29", "cells29", "quick29"]
)
async def test_two_models(model, manual, probe):
    dev = Adapter(model)
    if probe in ("charging11", "charging29"):
        dev.replies["222001"] = "793056220010E10"
    dev.services.insert(
        0, SimpleNamespace(uuid="unknown", characteristics=dev.services[0].characteristics)
    )
    result = await run(dev, model=model if manual else AUTO, probe=probe)
    assert result["status"] == "ok"
    assert result["adapter"]["gatt"]["layout"] == model
    assert result["adapter"]["attempts"] == 1
    assert result["disconnect"] == "ok" and not dev.is_connected
    if model == VGATE:
        assert "fff0" not in result
        assert result["adapter"]["gatt"]["wake"] == "unverified"
        assert result["adapter"]["gatt"]["standby"] == "unverified"
    if probe == "adapter":
        assert dev.commands == ["ATI", "ATRV"]
        assert result["values"] == {} and result["reads"] == []
        assert result["vehicle"]["status"] == "not_tested"
    else:
        assert result["vehicle"]["attempted"]
        assert result["values"]["soc"] == 60


@pytest.mark.parametrize(
    ("problem", "error"),
    [
        ("wrong", "model_mismatch"),
        ("old_chars", "invalid_characteristics"),
        ("vendor", "unsupported_service"),
        ("properties", "invalid_characteristics"),
        ("ambiguous", "ambiguous_layout"),
        ("duplicate", "invalid_characteristics"),
    ],
)
async def test_no_guessing_or_retries(problem, error):
    dev = Adapter(VGATE)
    svc = dev.services[0]
    if problem == "old_chars":
        svc.characteristics[0].uuid = "18f1"
    if problem == "vendor":
        svc.uuid = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f"
    if problem == "properties":
        svc.characteristics[-1].properties = ["read"]
    if problem == "ambiguous":
        dev.services += Adapter().services
    if problem == "duplicate":
        svc.characteristics.append(svc.characteristics[0])
    report = await run(dev, model=VEEPEAK if problem == "wrong" else AUTO, retry=lambda: True)
    assert report["adapter"]["error"] == error
    assert report["adapter"]["attempts"] == 1
    assert dev.commands == [] and not dev.is_connected


@pytest.mark.parametrize(
    ("model", "both", "response"),
    [(VGATE, True, True), (VEEPEAK, True, False), (VGATE, False, False)],
)
async def test_write_policy(model, both, response):
    dev = Adapter(model)
    tx = dev.services[0].characteristics[1]
    tx.properties = ["write-without-response"] + (["write"] if both else [])
    send = dev.write_gatt_char

    async def write(char, data, response):
        assert response == expected
        await send(char, data, True)

    expected = response
    dev.write_gatt_char = write
    assert (await run(dev))["status"] == "ok"


async def test_veepeak_reversed():
    dev = Adapter()
    dev.services[0].characteristics[0].uuid = dev.rx = "fff2"
    dev.services[0].characteristics[1].uuid = dev.tx = "fff1"
    result = await run(dev)
    assert result["fff0"] == {"notify": "fff2", "write": "fff1"}


@pytest.mark.parametrize("model", [VEEPEAK, VGATE])
@pytest.mark.parametrize("retry", [None, False, True])
async def test_one_reconnect(model, retry):
    first, second = Adapter(model), Adapter(model)
    first.start_notify = AsyncMock(side_effect=BleakError("private"))
    first.disconnect = AsyncMock(wraps=first.disconnect)
    result = await run(first, second, retry=None if retry is None else lambda: retry)
    assert "private" not in json.dumps(result)
    assert result["adapter"]["attempts"] == (2 if retry else 1)
    first.disconnect.assert_awaited_once()
    assert first.commands == [] and not first.is_connected and not second.is_connected
    assert second.commands == (["ATI", "ATRV"] if retry else [])


@pytest.mark.parametrize("failure", ["disconnect", "timeout", "bms", "write", "second"])
async def test_no_loop(failure, monkeypatch):
    first, second = Adapter(VGATE), Adapter(VGATE)
    flag = True

    async def drop(*args):
        nonlocal flag
        flag = False
        raise BleakError()

    first.connect = AsyncMock(side_effect=BleakError())
    if failure == "disconnect":
        first.disconnect = AsyncMock(side_effect=BleakError())
    if failure == "timeout":
        monkeypatch.setattr(transport, "CONNECT_TIMEOUT", 0.025)
        first.connect = asyncio.Event().wait
    if failure == "bms":
        first.connect = drop
    if failure == "write":
        first.connect = Adapter.connect.__get__(first)
        first.write_gatt_char = AsyncMock(side_effect=BleakError())
    if failure == "second":
        second.connect = AsyncMock(side_effect=BleakError())
    result = await run(first, second, retry=lambda: True, healthy=lambda: flag)
    assert result["adapter"]["attempts"] == (2 if failure == "second" else 1)
    assert result["disconnect"] == ("unconfirmed" if failure == "disconnect" else "ok")
    assert result["status"] != "ok" and second.commands == []


def test_progression():
    assert [twingo._cooldown(n) for n in range(7)] == [120, 120, 240, 480, 960, 960, 960]


@pytest.mark.parametrize(
    ("slots", "free", "state"), [(1, 0, "busy"), (1, 1, "free"), (0, 0, "unknown")]
)
def test_proxy(slots, free, state):
    manager = Mock()
    manager.async_last_service_info.return_value = SimpleNamespace(source="proxy")
    manager.async_current_allocations.return_value = [SimpleNamespace(slots=slots, free=free)]
    with patch.object(twingo, "get_manager", return_value=manager):
        assert twingo._slot_state(MAC) == state
    manager.async_current_allocations.assert_called_once_with("proxy")


async def setup(hass):
    entry = MockConfigEntry(
        domain="obd_ble",
        title="Twingo",
        unique_id=MAC.lower(),
        data={"profile": TWINGO.key, "address": MAC},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_swap_and_return(hass):
    with (
        patch("bleak.BleakClient") as radio,
        patch(
            "custom_components.obd_ble.config_flow.bluetooth.async_discovered_service_info",
            return_value=[],
        ),
    ):
        entry = await setup(hass)
        registry = er.async_get(hass)
        devices = dr.async_get(hass)
        device = devices.async_get_device(identifiers={("obd_ble", MAC)})
        devices.async_update_device(
            device.id, merge_connections={(dr.CONNECTION_BLUETOOTH, MAC.lower())}
        )

        def ids():
            return {
                (e.entity_id, e.unique_id, e.device_id)
                for e in er.async_entries_for_config_entry(registry, entry.entry_id)
            }

        before = ids()
        assert len(before) == 35
        for address, model in [(OTHER, VGATE), (MAC, VEEPEAK)]:
            form = await hass.config_entries.flow.async_init(
                "obd_ble", context={"source": "reconfigure", "entry_id": entry.entry_id}
            )
            result = await hass.config_entries.flow.async_configure(
                form["flow_id"], user_input={"address": address, "adapter_model": model}
            )
            assert result["reason"] == "reconfigure_successful"
            await hass.async_block_till_done()
            assert entry.runtime_data.address == address and entry.data["adapter_model"] == model
            assert entry.unique_id == address.lower()
            assert ids() == before
            assert not devices.async_get(device.id).connections
        radio.assert_not_called()
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_slot_and_separate_diagnostics(hass):
    entry = await setup(hass)
    sensor = "sensor.test_bms"
    hass.states.async_set(sensor, "50")

    async def invoke(probe):
        return await hass.services.async_call(
            "obd_ble",
            "twingo_test",
            {
                "config_entry_id": entry.entry_id,
                "stationary": True,
                "bms_sensor": sensor,
                "probe": probe,
            },
            blocking=True,
            return_response=True,
        )

    with (
        patch.object(twingo, "_slot_state", return_value="busy") as state,
        patch(
            "custom_components.obd_ble.twingo.bluetooth.async_ble_device_from_address",
            return_value=object(),
        ),
        patch("bleak.BleakClient", side_effect=[Adapter(), Adapter()]) as radio,
    ):
        with pytest.raises(ServiceValidationError):
            await invoke("adapter")
        radio.assert_not_called()
        diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        assert diag["adapter"]["status"] == "slot_busy"
        state.return_value = "free"
        result = await invoke("none")
        assert result["adapter"]["cooldown_seconds"] == 120
        with pytest.raises(ServiceValidationError):
            await invoke("none")
        with patch.object(hass.loop, "time", return_value=hass.loop.time() + 121):
            await invoke("adapter")
        diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        assert diag["vehicle"]["values"]["soc"] == 60
        assert diag["last_test"]["reads"] == []
        assert diag["adapter"]["power_state"] == "unknown"
        assert not diag["adapter"]["wake_command_enabled"]
        assert MAC.lower() not in json.dumps(diag).lower()
        assert radio.call_count == 2
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("name", "uuid", "model"), [("IOS-Vlink", "18f0", VGATE), ("VEEPEAK", "fff0", VEEPEAK)]
)
async def test_bluetooth_discovery_passive(hass, name, uuid, model):
    info = SimpleNamespace(
        address=MAC, name=name, connectable=True, service_uuids=[uuid128(uuid)], rssi=-65
    )
    with patch("bleak.BleakClient") as radio:
        flow = await hass.config_entries.flow.async_init(
            "obd_ble", context={"source": "bluetooth"}, data=info
        )
        assert flow["step_id"] == "confirm"
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"],
            user_input={"profile": TWINGO.key, "name": "Twingo", "adapter_model": model},
        )
        await hass.async_block_till_done()
        entry = result["result"]
        assert entry.data["adapter_model"] == model and entry.runtime_data.update_interval is None
        radio.assert_not_called()
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_duplicate_swap_and_guard(hass):
    with patch(
        "custom_components.obd_ble.config_flow.bluetooth.async_discovered_service_info",
        return_value=[],
    ):
        entry = await setup(hass)
        MockConfigEntry(
            domain="obd_ble",
            unique_id=OTHER.lower(),
            data={"address": OTHER, "profile": TWINGO.key},
        ).add_to_hass(hass)
        form = await hass.config_entries.flow.async_init(
            "obd_ble", context={"source": "reconfigure", "entry_id": entry.entry_id}
        )
        entry.runtime_data.test_active = True
        data = {"adapter_model": VGATE, "address": OTHER}
        busy = await hass.config_entries.flow.async_configure(form["flow_id"], user_input=data)
        assert busy["errors"] == {"base": "test_active"}
        entry.runtime_data.test_active = False
        result = await hass.config_entries.flow.async_configure(form["flow_id"], user_input=data)
        assert result["reason"] == "already_configured"
        assert entry.runtime_data.address == MAC
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("fresh", "slot", "attempts"),
    [(True, "free", 2), (False, "free", 1), (True, "unknown", 1), (True, "busy", 1)],
)
async def test_retry_uses_fresh_jk_and_slot(hass, fresh, slot, attempts):
    entry = await setup(hass)
    hass.states.async_set("sensor.jk", "1")
    first = Adapter()
    second = Adapter()

    async def fail():
        if fresh:
            hass.states.async_set("sensor.jk", "2")
        availability.return_value = slot
        raise BleakError()

    first.connect = fail
    with (
        patch.object(twingo, "_slot_state", return_value="free") as availability,
        patch(
            "custom_components.obd_ble.twingo.bluetooth.async_ble_device_from_address",
            return_value=object(),
        ),
        patch("bleak.BleakClient", side_effect=[first, second]) as radio,
    ):
        result = await hass.services.async_call(
            "obd_ble",
            "twingo_test",
            {
                "config_entry_id": entry.entry_id,
                "stationary": True,
                "bms_sensor": "sensor.jk",
                "probe": "adapter",
                "reconnect": True,
            },
            blocking=True,
            return_response=True,
        )
        assert radio.call_count == attempts == result["adapter"]["attempts"]
        assert result["status"] == ("ok" if attempts == 2 else "BleakError")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_failure_sequence_and_reset(hass):
    entry = await setup(hass)
    hass.states.async_set("sensor.jk", "1")
    with (
        patch.object(twingo, "_slot_state", return_value="free"),
        patch(
            "custom_components.obd_ble.twingo.bluetooth.async_ble_device_from_address",
            return_value=object(),
        ),
        patch("bleak.BleakClient") as radio,
    ):
        now = hass.loop.time()
        for delay in (120, 240, 480, 960, 960, 120):
            dev = Adapter()
            if radio.call_count < 5:
                dev.connect = AsyncMock(side_effect=BleakError())
            radio.return_value = dev
            with patch.object(hass.loop, "time", return_value=now):
                result = await hass.services.async_call(
                    "obd_ble",
                    "twingo_test",
                    {
                        "config_entry_id": entry.entry_id,
                        "stationary": True,
                        "bms_sensor": "sensor.jk",
                        "probe": "adapter",
                    },
                    blocking=True,
                    return_response=True,
                )
                assert result["adapter"]["cooldown_seconds"] == delay
            now += delay + 1
        assert result["adapter"]["consecutive_failures"] == 0
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_stop_if_jk_stalls_between_commands():
    adapter = Adapter(VGATE)
    report = await run(adapter, healthy=lambda: not adapter.commands)
    assert adapter.commands == ["ATI"]
    assert report["status"] == "bms_stop"
    assert report["disconnect"] == "ok"


async def test_large_unsupported_reply_not_logged():
    dev = Adapter(VGATE)
    dev.replies["ATI"] = "PRIVATE" * 601
    report = await run(dev)
    assert report["adapter"]["error"] == "response_too_large"
    assert "PRIVATE" not in json.dumps(report)
    assert report["reads"] == [] and not dev.is_connected


async def test_late_notification_not_accepted():
    first, second = Adapter(), Adapter()

    async def fail(char, notify):
        first.notify = notify
        raise BleakError()

    first.start_notify = fail
    original = second.write_gatt_char

    async def send(char, data, response):
        first.notify(char, b"BAD\r>")
        await original(char, data, response)

    second.write_gatt_char = send
    result = await run(first, second, retry=lambda: True)
    assert result["status"] == "ok"
    assert result["adapter"]["attempts"] == 2


async def test_lbc_samples_never_mix_sweeps(hass):
    from custom_components.obd_ble.vehicles.renault_twingo import SOURCES

    entry = await setup(hass)
    hass.states.async_set("sensor.jk", "10")
    first = Adapter()
    second = Adapter()
    second.replies["229009"] = "18DAF1DB056290090EFA"
    second.replies["229007"] = "NO DATA"

    def state(key):
        return next(
            s
            for s in hass.states.async_all("sensor")
            if s.attributes.get("obd_source") == SOURCES[key]
        )

    async def invoke(probe):
        return await hass.services.async_call(
            "obd_ble",
            "twingo_test",
            {
                "config_entry_id": entry.entry_id,
                "bms_sensor": "sensor.jk",
                "stationary": True,
                "dashboard_soc": 59,
                "probe": probe,
            },
            blocking=True,
            return_response=True,
        )

    with (
        patch.object(twingo, "_slot_state", return_value="free"),
        patch(
            "custom_components.obd_ble.twingo.bluetooth.async_ble_device_from_address",
            return_value=object(),
        ),
        patch("bleak.BleakClient", side_effect=[first, second]) as radio,
    ):
        full = await invoke("cells29")
        assert full["comparison"]["soc_29"]["delta"] == 1
        assert full["comparison"]["soc_lbc"]["measured"] is None
        assert state("soc_lbc").state == "unknown"
        assert state("spread_mv").attributes["in_last_test"]
        assert state("spread_mv").attributes["unit_of_measurement"] == "mV"
        assert state("temp_4_c").attributes["in_last_test"]
        with patch.object(hass.loop, "time", return_value=hass.loop.time() + 121):
            reduced = await invoke("quick29")
        assert reduced["status"] == "partial"
        assert "spread_mv" not in reduced["checks"]
        assert state("cell_min_v").attributes["in_last_test"]
        for key in ("spread_mv", "cell_max_v", "temp_4_c"):
            assert not state(key).attributes["in_last_test"]
            assert state(key).attributes["sampled_at"] == full["timestamps"][key]
        assert float(state("spread_mv").state) == full["checks"]["spread_mv"]
        assert radio.call_count == 2
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_charging_reference_never_fills_missing_power(hass):
    import voluptuous as vol

    entry = await setup(hass)
    hass.states.async_set("sensor.jk", "5")
    adapter = Adapter()
    adapter.replies["22504A"] = "NO DATA"

    async def invoke(probe, power, extended=False):
        return await hass.services.async_call(
            "obd_ble",
            "twingo_test",
            {
                "config_entry_id": entry.entry_id,
                "bms_sensor": "sensor.jk",
                "stationary": True,
                "extended": extended,
                "station_power_w": power,
                "probe": probe,
            },
            blocking=True,
            return_response=True,
        )

    with (
        patch.object(twingo, "_slot_state", return_value="free"),
        patch(
            "custom_components.obd_ble.twingo.bluetooth.async_ble_device_from_address",
            return_value=object(),
        ),
        patch("bleak.BleakClient", return_value=adapter) as radio,
    ):
        for invalid in (-1, float("nan"), 25001, float("inf")):
            with pytest.raises((vol.Invalid, ServiceValidationError)):
                await invoke("charging29", invalid)
        with pytest.raises(ServiceValidationError):
            await invoke("battery29", 2200)
        with pytest.raises(ServiceValidationError):
            await invoke("charging29", 2200, True)
        radio.assert_not_called()
        result = await invoke("charging29", 2200)
        assert result["comparison"]["mains_w"] == {
            "station_w": 2200,
            "measured": None,
            "delta": None,
        }
        diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        assert diag["vehicle"]["charging"]["mains_w"] is None
        assert "mains_w" not in diag["last_valid"]
        assert "pack_current_a" not in diag["last_valid"]
        assert diag["last_valid"]["soh_29"] == 90
        radio.assert_called_once()
    assert await hass.config_entries.async_unload(entry.entry_id)


def parked_data(entry):
    return {
        "config_entry_id": entry.entry_id,
        "bms_sensor": "sensor.jk",
        "probe": "charging29",
        "parked_charging": True,
        "station_power_sensor": "sensor.evse",
    }


async def test_parked_requires_exclusive_confirmation_and_live_wallbox(hass):
    entry = await setup(hass)
    hass.states.async_set("sensor.jk", "1")
    watts = {"unit_of_measurement": "W"}
    hass.states.async_set("sensor.evse", "5100", watts)

    async def invoke(**changes):
        return await hass.services.async_call(
            "obd_ble",
            "twingo_test",
            parked_data(entry) | changes,
            blocking=True,
            return_response=True,
        )

    with (
        patch.object(twingo, "_slot_state", return_value="free") as slot,
        patch(
            "custom_components.obd_ble.twingo.bluetooth.async_ble_device_from_address",
            return_value=object(),
        ),
        patch("bleak.BleakClient") as radio,
    ):
        for invalid in (
            {"stationary": True},
            {"parked_charging": False},
            {"probe": "none"},
            {"probe": "charging11"},
            {"probe": "battery29"},
            {"probe": "adapter"},
            {"extended": True},
            {"reconnect": True},
            {"station_power_w": 5100},
            {"station_power_sensor": "sensor.jk"},
            {"station_power_sensor": "sensor.missing"},
        ):
            with pytest.raises(ServiceValidationError):
                await invoke(**invalid)
        for value, attrs in (
            ("0", watts),
            ("-1", watts),
            ("unknown", watts),
            ("nan", watts),
            ("unavailable", watts),
            ("25001", watts),
            ("5100", watts | {"restored": True}),
            ("23", {"unit_of_measurement": "A"}),
            ("1", {"unit_of_measurement": "kWh"}),
        ):
            hass.states.async_set("sensor.evse", value, attrs)
            with pytest.raises(ServiceValidationError):
                await invoke()
        hass.states.async_set("sensor.evse", "5100", watts)
        from datetime import timedelta

        with (
            patch.object(
                twingo.dt_util,
                "utcnow",
                return_value=hass.states.get("sensor.evse").last_reported + timedelta(seconds=21),
            ),
            pytest.raises(ServiceValidationError, match="wallbox"),
        ):
            await invoke()
        for state in ("unknown", "busy"):
            slot.return_value = state
            with pytest.raises(ServiceValidationError):
                await invoke()
        radio.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("ok", "ok"),
        ("station", "station_stop"),
        ("jk", "bms_stop"),
        ("zero", "charge_unconfirmed"),
        ("absent", "charge_unconfirmed"),
        ("silence", "no_data_stop"),
        ("nrc", "nrc_stop"),
        ("invalid", "charge_unconfirmed"),
    ],
)
async def test_parked_charge_only(hass, scenario, expected):
    entry = await setup(hass)
    hass.states.async_set("sensor.jk", "5")
    hass.states.async_set("sensor.evse", "5100", {"unit_of_measurement": "W"})
    dev = Adapter()
    dev.replies["222001"] = "793056220010DF0"
    dev.replies["22504A"] = {
        "zero": "7930562504A4E20",
        "silence": "NO DATA",
        "nrc": "793037F2231",
        "invalid": "7930562504AFFFF",
    }.get(scenario, "7930562504A61F4")
    if scenario == "absent":
        dev.replies["22500D"] = "7930462500D00"
    writer = dev.write_gatt_char

    async def write(char, data, response):
        await writer(char, data, response)
        if data.strip() == b"229002" and scenario in ("station", "jk"):
            entity = "sensor.jk" if scenario == "jk" else "sensor.evse"
            hass.states.async_set(entity, "unavailable")

    dev.write_gatt_char = write
    with (
        patch.object(twingo, "_slot_state", return_value="free"),
        patch(
            "custom_components.obd_ble.twingo.bluetooth.async_ble_device_from_address",
            return_value=object(),
        ),
        patch("bleak.BleakClient", return_value=dev) as radio,
    ):
        result = await hass.services.async_call(
            "obd_ble", "twingo_test", parked_data(entry), blocking=True, return_response=True
        )
        assert result["status"] == expected
        assert result["disconnect"] == "ok" and not dev.is_connected
        radio.assert_called_once()
        assert result["reads"][0]["request"] == "22504A"
        assert result["parked_charging"]
        assert result["station_guard"]["stopped"] == (scenario == "station")
        assert result["bms"]["healthy_at_end"] == (scenario != "jk")
        if scenario == "ok":
            assert len(result["reads"]) == 14 and result["protocol"] == "restored"
            assert result["comparison"] == {
                "mains_w": {"station_w": 5100, "measured": 5076, "delta": -24}
            }
            assert result["charging"]["phase1_a"] == 23
            assert result["station_guard"]["end_w"] == 5100
            diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            assert diag["vehicle"]["station_guard"] == result["station_guard"]
            assert "sensor.evse" not in json.dumps(diag)
        elif scenario in ("station", "jk"):
            assert dev.commands[-1] == "229002" and result["protocol"] == "unconfirmed"
        else:
            assert all(row["tx"] == "792" for row in result["reads"])
            assert "ATSP7" not in dev.commands
            assert len(result["reads"]) == (5 if scenario == "absent" else 1)
        with pytest.raises(ServiceValidationError, match="Attendi"):
            await hass.services.async_call(
                "obd_ble", "twingo_test", parked_data(entry), blocking=True, return_response=True
            )
    assert await hass.config_entries.async_unload(entry.entry_id)
