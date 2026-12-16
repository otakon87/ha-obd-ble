"""Esegui con python -m scripts.twingo_smoke su Core 2026.12.2, senza radio."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

from homeassistant import bootstrap, config_entries, loader
from homeassistant.const import __version__
from homeassistant.core import HomeAssistant
from homeassistant.helpers.service import async_get_all_descriptions

from custom_components import obd_ble
from custom_components.obd_ble import config_flow, diagnostics
from custom_components.obd_ble.elm.adapters import VEEPEAK, VGATE, uuid128
from custom_components.obd_ble.vehicles.renault_twingo import TWINGO


def lbc_reply(group: int, data: bytes) -> str:
    """Segmenta dati di prova in frame ISO-TP classici su 7BB."""
    message = bytes([0x61, group]) + data
    frames = [bytes([0x10, len(message)]) + message[:6]]
    for seq, pos in enumerate(range(6, len(message), 7), start=1):
        frames.append(bytes([0x20 | seq]) + message[pos : pos + 7])
    return "\r".join("7BB" + f.hex().upper() for f in frames)


class Adapter:
    """Risposte di fantasia. Nessuna scansione e nessun collegamento fisico."""

    replies: ClassVar[dict[str, str]] = {
        "ATI": "ELM327 v1.5",
        "22504A": "7930562504A6590",
        "225017": "7930462501701",
        "225026": "7930462502632",
        "229021": "18 DA F1 DB 05 62 90 21 0F 00 00 00",
        "229002": "18DAF1DB056290021770",
        "229003": "18DAF1DB056290032328",
        "229005": "18DAF1DB056290050FA0",
        "229131": "18DAF1DB0562913103C0",
        "229009": "18DAF1DB056290090EFC",
        "229007": "18DAF1DB056290070F04",
        "ATZ": "ELM327 v1.5",
        "ATRV": "13.2V",
        "220207": "76306620207003039",
        "222006": "763056220063390",
        "222002": "7EC056220020BB8",
        "223203": "7EC056232030320",
        "223204": "7EC056232047FCE",
        "222001": "7EC046220013C",
        "2233F2": "7EC046233F240",
        "223206": "7EC046232065A",
        "223451": "7EC05623451008C",
        "2270D7": "77E056270D70320",
        "22703C": "77E0662703C003039",
        "22700C": "77E0662700C008200",
        "2101": lbc_reply(1, (4875).to_bytes(2) + bytes(32) + (615000).to_bytes(4) + bytes(7)),
        "2104": lbc_reply(4, bytes(72) + bytes([58, 61, 64])),
    }

    def __init__(self, model=VEEPEAK):
        self.is_connected = False
        self.commands = []
        self.replies = dict(self.replies)
        self.replies.update({"22500D": "7930462500D01", "22900D": "18DAF1DB0762900D0000B98C"})
        for i in range(2, 7):
            self.replies[f"22902{i}"] = f"18DAF1DB0562902{i}{0x0EFC + i:04X}"
        for i in range(2, 5):
            self.replies[f"22913{i}"] = f"18DAF1DB0562913{i}{0x03C0 + i * 8:04X}"
        if model == VGATE:
            self.replies["ATI"] = "ELM327 v2.3"
            self.replies["ATZ"] = "ELM327 v2.3"
            self.rx = uuid128("2af0")
            self.tx = uuid128("2af1")
            service = uuid128("18f0")
        else:
            self.rx = "fff1"
            self.tx = "fff2"
            service = uuid128("fff0")
        self.services = [
            SimpleNamespace(
                uuid=service,
                characteristics=[
                    SimpleNamespace(uuid=self.rx, properties=["notify"]),
                    SimpleNamespace(uuid=self.tx, properties=["write", "read"]),
                ],
            )
        ]

    async def connect(self):
        self.is_connected = True

    async def start_notify(self, char, notify):
        assert char.uuid == self.rx
        self.notifier = char
        self.notify = notify

    async def write_gatt_char(self, char, data, response):
        assert self.is_connected and char.uuid == self.tx and response
        cmd = data.decode().strip()
        self.commands.append(cmd)
        assert cmd in self.replies or cmd.startswith("AT")
        packet = (self.replies.get(cmd, "OK") + "\r>").encode()
        self.notify(self.notifier, packet[:3])
        self.notify(self.notifier, packet[3:])

    async def disconnect(self):
        self.is_connected = False


async def run(folder, probe="none", model=VEEPEAK):
    Path(folder, "custom_components").symlink_to(Path(obd_ble.__file__).resolve().parents[1])
    hass = HomeAssistant(folder)
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    assert await bootstrap.async_load_base_functionality(hass)
    # Isolate host services and radio, load the real sensor platform.
    hass.config.components.update({"bluetooth_adapters", "frontend", "http"})
    hass.config.skip_pip = True
    address = ":".join(["00"] * 6)
    parked = probe == "parked"
    if parked:
        probe = "charging29"
    adapter = Adapter(model)
    if probe in ("charging11", "charging29"):
        adapter.replies = dict(adapter.replies, **{"222001": "793056220010E10"})
    with (
        patch(
            "custom_components.obd_ble.twingo.bluetooth.async_ble_device_from_address",
            return_value=object(),
        ),
        patch("bleak.BleakClient", return_value=adapter) as connect,
        patch("custom_components.obd_ble.twingo._slot_state", return_value="free"),
    ):
        with patch(
            "custom_components.obd_ble.config_flow.bluetooth.async_discovered_service_info",
            return_value=[],
        ):
            flow = await hass.config_entries.flow.async_init("obd_ble", context={"source": "user"})
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"],
                user_input={"profile": TWINGO.key, "address": address, "name": "Twingo"},
            )
        entry = result["result"]
        assert not config_flow.ObdBleConfigFlow.async_supports_options_flow(entry)
        await hass.async_block_till_done()
        if model == VGATE:
            # Replace a configured Veepeak, with no second vehicle or BLE setup.
            old_ids = set(hass.states.async_entity_ids("sensor"))
            with patch(
                "custom_components.obd_ble.config_flow.bluetooth.async_discovered_service_info",
                return_value=[],
            ):
                change = await hass.config_entries.flow.async_init(
                    "obd_ble", context={"source": "reconfigure", "entry_id": entry.entry_id}
                )
                changed = await hass.config_entries.flow.async_configure(
                    change["flow_id"],
                    user_input={"address": "11:22:33:44:55:66", "adapter_model": "auto"},
                )
            assert changed["reason"] == "reconfigure_successful", changed
            await hass.async_block_till_done()
            assert entry.runtime_data.address == "11:22:33:44:55:66"
            assert len(old_ids) == 35 and set(hass.states.async_entity_ids("sensor")) == old_ids
        descriptions = await async_get_all_descriptions(hass)
        assert set(descriptions["obd_ble"]["twingo_test"]["fields"]) == {
            "config_entry_id",
            "bms_sensor",
            "stationary",
            "parked_charging",
            "station_power_sensor",
            "extended",
            "dashboard_soc",
            "station_power_w",
            "probe",
            "reconnect",
            "dashboard_range",
            "dashboard_odometer",
        }

        assert entry.state is config_entries.ConfigEntryState.LOADED
        await hass.async_block_till_done()
        connect.assert_not_called()
        hass.states.async_set("sensor.test_bms", "52.3")
        if parked:
            hass.states.async_set("sensor.test_wallbox", "6.1", {"unit_of_measurement": "kW"})
        response = await hass.services.async_call(
            "obd_ble",
            "twingo_test",
            {
                "config_entry_id": entry.entry_id,
                "bms_sensor": "sensor.test_bms",
                "extended": probe == "none",
                "probe": probe,
                **(
                    {"parked_charging": True, "station_power_sensor": "sensor.test_wallbox"}
                    if parked
                    else {
                        "stationary": True,
                        "dashboard_soc": 62,
                        **(
                            {"station_power_w": 6100}
                            if probe in ("charging11", "charging29")
                            else {}
                        ),
                        "dashboard_range": 140,
                        "dashboard_odometer": 12345,
                    }
                ),
            },
            blocking=True,
            return_response=True,
        )
        connect.assert_called_once()
    assert not adapter.is_connected
    assert response["status"] == "ok" and response["disconnect"] == "ok", response
    assert response["adapter"]["gatt"]["layout"] == model
    print(f"Simulazione {model}, {probe}")
    if probe == "adapter":
        assert adapter.commands == ["ATI", "ATRV"]
        assert not response["values"] and not response["vehicle"]["attempted"]
        assert response["vehicle"]["status"] == "not_tested"
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_stop(force=True)
        return
    if probe != "none":
        if parked:
            assert response["reads"][0]["request"] == "22504A"
            assert set(response["comparison"]) == {"mains_w"}
            assert response["station_guard"] == {"start_w": 6100, "end_w": 6100, "stopped": False}
        else:
            assert response["comparison"]["soc"]["delta"] == -2
        if probe in ("battery29", "quick29", "cells29"):
            assert response["protocol"] == "restored"
            assert response["comparison"]["soc_29"]["delta"] == -2
            assert len(response["reads"]) == {"battery29": 12, "quick29": 9, "cells29": 14}[probe]
        if probe in ("charging11", "charging29"):
            assert response["probe_values"]["mains_w"] == 6000
            assert len(response["reads"]) == (11 if probe == "charging11" else 14)
            assert response["comparison"]["mains_w"]["delta"] == -100
            assert response["checks"]["dc_w_signed"] == -5000
            assert response["charging"]["mains_type"] == "ac_single"
        result = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        assert result["last_test"]["probe_values"] == response["probe_values"]
        if probe == "charging11":
            assert result["last_valid"].keys().isdisjoint(response["probe_values"])
        elif probe == "charging29":
            assert response["protocol"] == "restored"
            assert response["checks"]["lbc_dc_w_signed"] == -5000
            assert result["vehicle"]["charging"] == response["charging"]
            assert result["last_valid"] == response["values"] | {
                "soc_29": 60,
                "soh_29": 90,
                "pack_v": 400,
            }
            assert result["last_valid"].keys().isdisjoint(response["diagnostic_timestamps"])
        else:
            assert result["last_valid"] == response["values"] | response["probe_values"] | {
                "spread_mv": 7.812
            }
            from custom_components.obd_ble.vehicles.renault_twingo import SOURCES

            readings = {s.attributes.get("obd_source"): s for s in hass.states.async_all("sensor")}
            for key, value in result["last_valid"].items():
                state = readings[SOURCES[key]]
                assert state.attributes["in_last_test"] and not state.attributes["verified"]
                assert state.attributes["sampled_at"] == response["timestamps"][key]
                assert abs(float(state.state) - value) < 0.0001, state
        assert len(hass.states.async_entity_ids("sensor")) == 36 + int(parked)
        print(f"Core {__version__}, {probe}, diagnostica e disconnessione OK")
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_stop(force=True)
        return
    assert response["values"]["hv_current"] == -12.5
    assert response["values"]["hv_voltage"] == 400
    assert response["values"]["soc"] == 60
    entities = [
        state for state in hass.states.async_all("sensor") if state.entity_id != "sensor.test_bms"
    ]
    assert response["values"]["soc_lbc"] == 61.5
    assert response["comparison"]["soc_lbc"]["delta"] == -0.5
    assert response["comparison"]["soc"]["delta"] == -2
    assert response["comparison"]["range"]["delta"] == 0
    assert response["comparison"]["odometer"]["delta"] == 0
    assert response["flow_control"] == "restored"
    assert len(response["reads"]) == 14
    assert len(entities) == 35
    assert sum(e.state != "unknown" for e in entities) == 19
    assert all(e.state != "unavailable" for e in entities)
    result = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    assert address not in json.dumps(result)
    print(f"Core {__version__}, {len(entities)} entità, 14 letture simulate, disconnessione OK")
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_stop(force=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--probe",
        choices=(
            "parked",
            "none",
            "adapter",
            "battery29",
            "charging11",
            "charging29",
            "cells29",
            "quick29",
        ),
        default="none",
    )
    parser.add_argument("--model", choices=(VEEPEAK, VGATE), default=VEEPEAK)
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        asyncio.run(run(str(Path(folder)), args.probe, args.model))
