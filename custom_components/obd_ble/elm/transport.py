"""BLE GATT serial transport for ELM327-style OBD adapters.

The adapter exposes a UART-like service: one characteristic we write commands
to and one that notifies response bytes. Vendors disagree on which UUID is
which (Veepeak documentation and community projects contradict each other on
FFF1/FFF2 direction), so characteristics are selected by their GATT
properties. Guarded connections additionally require a known service and UUID pair.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic

import bleak
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection

from .adapters import AUTO, LAYOUTS, VGATE, Layout, resolve, uuid128

_LOGGER = logging.getLogger(__name__)

NOTIFY_PROPERTIES = frozenset({"notify", "indicate"})
WRITE_PROPERTIES = frozenset({"write", "write-without-response"})

DEFAULT_READ_TIMEOUT = 5.0
CONNECT_TIMEOUT = 12.0
RETRY_DELAY = 3.0


@dataclass(frozen=True)
class AdapterProfile:
    """Known GATT service for a BLE OBD adapter family."""

    name: str
    service_uuid: str


# Searched in order before falling back to scanning every service.
KNOWN_PROFILES: tuple[AdapterProfile, ...] = (
    AdapterProfile(
        name="Veepeak OBDCheck BLE/BLE+ (STN) and common FFF0 adapters",
        service_uuid="0000fff0-0000-1000-8000-00805f9b34fb",
    ),
    AdapterProfile(name=LAYOUTS[VGATE].label, service_uuid=uuid128(LAYOUTS[VGATE].service)),
    AdapterProfile(
        name="LeLink / HM-10 style FFE0 adapters",
        service_uuid="0000ffe0-0000-1000-8000-00805f9b34fb",
    ),
    AdapterProfile(
        name="Vgate iCar Pro BLE",
        service_uuid="e7810a71-73ae-499d-8c15-faa9aef0c3f2",
    ),
)

ADVERTISED_SERVICE_UUIDS: tuple[str, ...] = tuple(p.service_uuid for p in KNOWN_PROFILES)

DeviceFactory = Callable[[], Awaitable[BLEDevice | None]]


class BleTransportError(Exception):
    """Transport-level failure (connect, characteristic discovery, I/O)."""


class GuardStopped(BleTransportError):
    """External health guard tripped before a command."""


class BleDisconnectedError(BleTransportError):
    """The adapter dropped the connection mid-exchange."""


class BleSerialTransport:
    """Byte-stream interface over a BLE notify/write characteristic pair."""

    def __init__(
        self, device_factory: DeviceFactory, name: str = "OBD BLE adapter", *, model: str = AUTO
    ) -> None:
        self.guard: Callable[[], bool] | None = None
        self.model = model
        self.layout: Layout | None = None
        self.attempts = 0
        self.links = 0
        self.connected_at = None
        self.connect_s = None
        self.link_start = None
        self.connected_seconds = 0.0
        self.discovery_only = False
        self.auth = "unknown"
        self.on_link = None
        self.failure: str | None = None
        self.cleanup_uncertain = False
        self.gatt: dict = {}
        self._use_response = False
        self._device_factory = device_factory
        self._name = name
        self._client: bleak.BleakClient | None = None
        self._rx_char: BleakGATTCharacteristic | None = None
        self._tx_char: BleakGATTCharacteristic | None = None
        self._buffer = bytearray()
        self._data_event = asyncio.Event()
        self._disconnected = False

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    @property
    def characteristics(self) -> dict[str, str]:
        return {
            key: char.uuid
            for key, char in (("notify", self._rx_char), ("write", self._tx_char))
            if char is not None
        }

    async def connect_guarded(
        self, healthy: Callable[[], bool], retry: Callable[[], bool] | None = None
    ) -> None:
        """One optional reconnect during GATT setup, never replay a command."""
        self.guard = healthy
        for attempt in range(2):
            if not healthy():
                raise GuardStopped
            try:
                async with asyncio.timeout(CONNECT_TIMEOUT):
                    await self.connect(guarded=True)
                return
            except TimeoutError:
                raise
            except (BleakError, OSError) as exc:
                if self.authentication_error(exc):
                    raise
                if attempt or retry is None or not healthy():
                    raise
                async with asyncio.timeout(4):
                    await self.disconnect(strict=True)
                await asyncio.sleep(RETRY_DELAY)
                if not healthy():
                    raise GuardStopped from None
                if not retry():
                    raise
                self.layout = None
                self.gatt = {}

    async def connect(self, *, guarded: bool = False) -> None:
        device = await self._device_factory()
        if device is None:
            raise BleTransportError("BLE device not found / not in range")

        self._disconnected = False
        self._buffer.clear()
        self._data_event = asyncio.Event()

        if guarded:
            self.attempts += 1
            # One attempt via bleak-retry-connector to avoid bypassing HA's
            # Bluetooth wrapper while still preventing hidden retries.
            start = monotonic()
            client = await establish_connection(
                bleak.BleakClient,
                device,
                self._name,
                disconnected_callback=self._on_disconnect,
                max_attempts=1,
            )
            self._client = client
            self.connect_s = round(monotonic() - start, 3)
            self.connected_at = datetime.now(UTC).isoformat()
            self.link_start = monotonic()
            self.links += 1
            if self.on_link:
                self.on_link()
        else:
            client = await establish_connection(
                bleak.BleakClient, device, self._name, disconnected_callback=self._on_disconnect
            )
            self._client = client

        try:
            if guarded:
                try:
                    self.layout, self._rx_char, self._tx_char = resolve(client.services, self.model)
                except ValueError as err:
                    self.failure = str(err)
                    # Only report recognized GATT identifiers. Avoid names, MACs
                    # and arbitrary vendor data even on a mismatched peripheral.
                    self.gatt = {
                        "observed": [
                            {
                                "service": layout.service,
                                "characteristics": [
                                    {
                                        "id": uuid128(c.uuid)[4:8],
                                        "properties": sorted(
                                            set(c.properties)
                                            & (NOTIFY_PROPERTIES | WRITE_PROPERTIES)
                                        ),
                                    }
                                    for c in service.characteristics
                                    if uuid128(c.uuid)
                                    in {uuid128(layout.notify), uuid128(layout.write)}
                                ][:4],
                            }
                            for service in client.services
                            for layout in LAYOUTS.values()
                            if uuid128(service.uuid) == uuid128(layout.service)
                        ][:4]
                    }
                    raise BleTransportError(self.failure) from err
            else:
                self._rx_char, self._tx_char = self._resolve_characteristics(client)
            props = self._tx_char.properties
            self._use_response = "write-without-response" not in props or bool(
                self.layout and self.layout.prefer_response and "write" in props
            )
            if self.layout:
                self.gatt = {
                    "layout": self.layout.key,
                    "service": uuid128(self.layout.service),
                    **self.characteristics,
                    "write_response": self._use_response,
                    "notify_properties": sorted(set(self._rx_char.properties) & NOTIFY_PROPERTIES),
                    "write_properties": sorted(set(props) & WRITE_PROPERTIES),
                    "standby": self.layout.standby,
                    "wake": self.layout.wake,
                }

            if guarded and self.discovery_only:
                return

            def notify(char, data):
                # Discard late fragments from an abandoned connection.
                if self._client is client:
                    self._on_notify(char, data)

            await client.start_notify(self._rx_char, notify)
        except Exception:
            if not guarded:
                await self.disconnect()
            raise

    def authentication_error(self, err):
        """Classify explicit indications only. Never initiate pairing."""
        if any(
            x in str(err).lower()
            for x in (
                "authentication",
                "insufficient encryption",
                "not paired",
                "notauthorized",
                "not authorized",
                "pairing",
                "insufficient authorization",
            )
        ):
            self.auth = "auth_indication"
            return True
        return False

    def _end_link(self):
        if self.link_start is not None:
            self.connected_seconds += monotonic() - self.link_start
            self.link_start = None

    def _on_disconnect(self, _client: bleak.BleakClient) -> None:
        if _client is not self._client:
            return
        self._end_link()
        self._disconnected = True
        self._data_event.set()

    def _on_notify(self, _char: BleakGATTCharacteristic, data: bytearray) -> None:
        if self._disconnected or self._client is None:
            return
        if self.guard and len(self._buffer) + len(data) > 4096:
            self.failure = "response_too_large"
            self._buffer.clear()
            self._disconnected = True
            self._data_event.set()
            return
        self._buffer.extend(data)
        self._data_event.set()

    @staticmethod
    def _resolve_characteristics(
        client: bleak.BleakClient,
    ) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
        """Pick (rx, tx) characteristics by GATT properties.

        Known OBD services are preferred so a generic device with several
        UART-like services does not confuse the picker. The same
        characteristic may serve both directions (FFE1-style adapters).
        """
        services = list(client.services)
        known = {p.service_uuid.lower() for p in KNOWN_PROFILES}
        ordered = sorted(services, key=lambda s: s.uuid.lower() not in known)

        for service in ordered:
            rx = next(
                (c for c in service.characteristics if NOTIFY_PROPERTIES & set(c.properties)),
                None,
            )
            tx = next(
                (c for c in service.characteristics if WRITE_PROPERTIES & set(c.properties)),
                None,
            )
            if rx is not None and tx is not None:
                return rx, tx

        raise BleTransportError(
            "no service with a notify + write characteristic pair; "
            f"saw services: {[s.uuid for s in services]}"
        )

    async def write(self, data: bytes) -> None:
        client = self._client
        if self._disconnected or client is None or self._tx_char is None or not client.is_connected:
            raise BleDisconnectedError("not connected")

        use_response = self._use_response
        try:
            max_len = self._tx_char.max_write_without_response_size if not use_response else 20
        except Exception:
            max_len = 20
        if not max_len or max_len <= 0:
            max_len = 20

        for offset in range(0, len(data), max_len):
            if self.guard and not self.guard():
                raise GuardStopped
            await client.write_gatt_char(
                self._tx_char, data[offset : offset + max_len], response=use_response
            )

    async def read_until(
        self, terminator: bytes = b">", timeout: float = DEFAULT_READ_TIMEOUT
    ) -> bytes:
        """Read until ``terminator`` is seen; returns bytes including it."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout

        while True:
            index = self._buffer.find(terminator)
            if index != -1:
                end = index + len(terminator)
                chunk = bytes(self._buffer[:end])
                del self._buffer[:end]
                return chunk

            if self._disconnected:
                raise BleDisconnectedError("adapter disconnected while waiting for response")

            remaining = deadline - loop.time()
            if remaining <= 0:
                partial = bytes(self._buffer)
                raise TimeoutError(
                    f"no terminator {terminator!r} within {timeout}s; partial={partial!r}"
                )

            self._data_event.clear()
            try:
                await asyncio.wait_for(self._data_event.wait(), timeout=remaining)
            except TimeoutError:
                continue  # loop re-checks deadline and raises with partial data

    def clear_buffer(self) -> None:
        self._buffer.clear()

    async def disconnect(self, *, strict: bool = False) -> None:
        client = self._client
        self._client = None
        self._rx_char = None
        self._tx_char = None
        if client is None:
            return
        self.cleanup_uncertain = True
        try:
            await client.disconnect()
            if strict and client.is_connected:
                raise BleTransportError("disconnect not confirmed")
            self._end_link()
            self.cleanup_uncertain = False
        except Exception as err:
            if strict:
                raise
            _LOGGER.debug("Error during disconnect: %s", err)
