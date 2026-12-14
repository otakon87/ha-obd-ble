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
from custom_components.obd_ble.elm.transport import KNOWN_PROFILES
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

    def __init__(self):
        self.is_connected = False
        self.services = [
            SimpleNamespace(
                uuid=KNOWN_PROFILES[0].service_uuid,
                characteristics=[
                    SimpleNamespace(uuid="fff1", properties=["notify"]),
                    SimpleNamespace(uuid="fff2", properties=["write"]),
                ],
            )
        ]

    async def connect(self):
        self.is_connected = True

    async def start_notify(self, char, notify):
        assert char.uuid == "fff1"
        self.notify = notify

    async def write_gatt_char(self, char, data, response):
        assert self.is_connected and char.uuid == "fff2" and response
        cmd = data.decode().strip()
        assert cmd in self.replies or cmd.startswith("AT")
        packet = (self.replies.get(cmd, "OK") + "\r>").encode()
        self.notify(char, packet[:3])
        self.notify(char, packet[3:])

    async def disconnect(self):
        self.is_connected = False


async def run(folder):
    Path(folder, "custom_components").symlink_to(Path(obd_ble.__file__).resolve().parents[1])
    hass = HomeAssistant(folder)
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    assert await bootstrap.async_load_base_functionality(hass)
    # Isolate host services and radio, load the real sensor platform.
    hass.config.components.update({"bluetooth_adapters", "frontend", "http"})
    hass.config.skip_pip = True
    address = ":".join(["00"] * 6)
    adapter = Adapter()
    with (
        patch(
            "custom_components.obd_ble.twingo.bluetooth.async_ble_device_from_address",
            return_value=object(),
        ),
        patch("bleak.BleakClient", return_value=adapter) as connect,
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
        descriptions = await async_get_all_descriptions(hass)
        assert set(descriptions["obd_ble"]["twingo_test"]["fields"]) == {
            "config_entry_id",
            "bms_sensor",
            "stationary",
            "extended",
            "dashboard_soc",
            "dashboard_range",
            "dashboard_odometer",
        }

        assert entry.state is config_entries.ConfigEntryState.LOADED
        await hass.async_block_till_done()
        connect.assert_not_called()
        hass.states.async_set("sensor.test_bms", "52.3")
        response = await hass.services.async_call(
            "obd_ble",
            "twingo_test",
            {
                "config_entry_id": entry.entry_id,
                "bms_sensor": "sensor.test_bms",
                "stationary": True,
                "extended": True,
                "dashboard_soc": 62,
                "dashboard_range": 140,
                "dashboard_odometer": 12345,
            },
            blocking=True,
            return_response=True,
        )
        connect.assert_called_once()
    assert not adapter.is_connected
    assert response["status"] == "ok" and response["disconnect"] == "ok", response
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
    assert len(entities) == 19 and all(
        e.state not in ("unknown", "unavailable") for e in entities
    ), entities
    result = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    assert address not in json.dumps(result)
    print(f"Core {__version__}, {len(entities)} entità, 14 letture simulate, disconnessione OK")
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_stop(force=True)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        asyncio.run(run(str(Path(folder))))
