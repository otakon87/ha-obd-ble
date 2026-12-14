"""Renault Twingo III Electric. Ipotesi e fonti in docs/TWINGO_TEST.md."""

from __future__ import annotations

from collections.abc import Callable

from .base import PidDefinition, VehicleProfile, s16, u16

EVC = (0x7E4, 0x7EC)
TDB = (0x743, 0x763)
PEB = (0x75A, 0x77E)
LBC = (0x79B, 0x7BB)


def _signal(
    key: str,
    name: str,
    ecu: tuple[int, int],
    request: str,
    size: int,
    read: Callable[[bytes], float],
    unit: str,
    device: str | None,
    low: float,
    high: float,
    *,
    flag: int = 0,
    precision: int = 1,
) -> PidDefinition:
    def decode(payload: bytes) -> float:
        if len(payload) != size or (flag and not payload[0] & flag):
            raise ValueError("Lunghezza errata o segnale non supportato")
        value = read(payload)
        if not low <= value <= high:
            raise ValueError("Valore fuori intervallo")
        return value

    return PidDefinition(
        key=key,
        name=name + " (da verificare)",
        mode=int(request[:2], 16),
        pid=int(request[2:], 16),
        pid_bytes=len(request) // 2 - 1,
        tx_header=ecu[0],
        rx_header=ecu[1],
        decode=decode,
        unit=unit,
        device_class=device,
        precision=precision,
        verified=False,
        state_class=None,
    )


def _distance(data: bytes) -> int:
    return int.from_bytes(data, "big")


def _temperature(data: bytes) -> float:
    return u16(data) / 16 - 40


# 019A carries two independent support flags and requires ISO-TP reassembly.
STANDARD = (
    _signal(
        "odometer",
        "Contachilometri",
        TDB,
        "220207",
        3,
        _distance,
        "km",
        "distance",
        0,
        999999,
        precision=0,
    ),
    _signal(
        "aux_voltage",
        "Tensione quadro",
        TDB,
        "222006",
        2,
        lambda p: u16(p) / 1000,
        "V",
        "voltage",
        6,
        18,
        precision=2,
    ),
    _signal("soc", "SOC OBD", EVC, "015B", 1, lambda p: p[0] * 100 / 255, "%", "battery", 0, 100),
    _signal(
        "hv_voltage",
        "Tensione batteria HV",
        EVC,
        "019A",
        6,
        lambda p: u16(p, 2) / 64,
        "V",
        "voltage",
        150,
        500,
        flag=2,
    ),
    _signal(
        "hv_current",
        "Corrente batteria HV",
        EVC,
        "019A",
        6,
        lambda p: s16(p, 4) / 10,
        "A",
        "current",
        -500,
        500,
        flag=4,
    ),
    _signal(
        "peb_voltage",
        "Tensione HV vista dal PEB",
        PEB,
        "2270D7",
        2,
        lambda p: u16(p) / 2,
        "V",
        "voltage",
        150,
        500,
    ),
    _signal(
        "peb_odometer",
        "Distanza EVC vista dal PEB",
        PEB,
        "22703C",
        3,
        _distance,
        "km",
        "distance",
        0,
        999999,
        precision=0,
    ),
    _signal(
        "inverter_temp",
        "Temperatura inverter",
        PEB,
        "22700C",
        3,
        lambda p: int.from_bytes(p, "big") / 512 - 40,
        "°C",
        "temperature",
        -40,
        160,
    ),
)

# Cross-model hypotheses. Never substitute them for an OBD measurement.
CANDIDATES = (
    _signal(
        "soh",
        "SOH EVC ipotesi Zoe",
        EVC,
        "223206",
        1,
        lambda p: p[0],
        "%",
        None,
        1,
        100,
        precision=0,
    ),
    _signal(
        "range",
        "Autonomia ipotesi Zoe",
        EVC,
        "223451",
        2,
        u16,
        "km",
        "distance",
        0,
        450,
        precision=0,
    ),
    _signal(
        "soc_lbc",
        "SOC LBC ipotesi Zoe",
        LBC,
        "229002",
        2,
        lambda p: u16(p) / 100,
        "%",
        "battery",
        0,
        100,
    ),
    _signal(
        "soh_lbc",
        "SOH LBC ipotesi Zoe",
        LBC,
        "229003",
        2,
        lambda p: u16(p) / 100,
        "%",
        None,
        1,
        100,
    ),
    _signal(
        "battery_temp",
        "Temperatura media batteria ipotesi Zoe",
        LBC,
        "229012",
        2,
        _temperature,
        "°C",
        "temperature",
        -40,
        90,
    ),
    _signal(
        "battery_temp_min",
        "Temperatura minima batteria ipotesi Zoe",
        LBC,
        "229013",
        2,
        _temperature,
        "°C",
        "temperature",
        -40,
        90,
    ),
    _signal(
        "battery_temp_max",
        "Temperatura massima batteria ipotesi Zoe",
        LBC,
        "229014",
        2,
        _temperature,
        "°C",
        "temperature",
        -40,
        90,
    ),
)

TWINGO = VehicleProfile(
    key="renault_twingo_electric",
    manufacturer="Renault",
    model="Twingo III Electric 22 kWh",
    name="Renault Twingo III Electric 22 kWh (sperimentale, solo test manuale)",
    pids=STANDARD + CANDIDATES,
    manual_only=True,
)
