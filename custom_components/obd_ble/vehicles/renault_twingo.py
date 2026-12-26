"""Renault Twingo III Electric. Ipotesi e fonti in docs/TWINGO_TEST.md."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from .base import DerivedDefinition, PidDefinition, VehicleProfile, u16, u32

EVC = (0x7E4, 0x7EC)
TDB = (0x743, 0x763)
PEB = (0x75A, 0x77E)
LBC = (0x79B, 0x7BB)


# Primary means useful for display on this vehicle, not certified accuracy.
PRIMARY = {
    "soc_29": "SOC batteria LBC",
    "soc": "SOC EVC",
    "odometer": "Contachilometri",
    "range": "Autonomia stimata EVC",
    "soh_29": "SOH stimato dalla batteria LBC",
    "pack_v": "Tensione pacco LBC",
    "cell_min_v": "Tensione minima celle LBC",
    "cell_max_v": "Tensione massima celle LBC",
    "spread_mv": "Scarto tensione celle LBC",
}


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
    precision: int = 1,
) -> PidDefinition:
    def decode(payload: bytes) -> float:
        if len(payload) != size:
            raise ValueError("Lunghezza errata")
        value = read(payload)
        if not low <= value <= high:
            raise ValueError("Valore fuori intervallo")
        return value

    return PidDefinition(
        key=key,
        name=PRIMARY.get(key, name + " (sperimentale)"),
        enabled_default=key in PRIMARY,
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


def _lbc_temperature(index: int) -> Callable[[bytes], float]:
    def decode(data: bytes) -> float:
        # The complete 61 04 response includes two bytes before our payload.
        minimum, average, maximum = data[72:75]
        if not 0 <= minimum <= average <= maximum <= 130 or maximum == 0:
            raise ValueError("Terna di temperature LBC incoerente")
        return data[index] - 40

    return decode


# Keep the observed requests before unconfirmed identifiers on each ECU.
# Do not reuse the unsupported 015B or 019A, even as a fallback.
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
    _signal("range", "Autonomia EVC", EVC, "223451", 2, u16, "km", "distance", 0, 450, precision=0),
    _signal("soh", "SOH EVC", EVC, "223206", 1, lambda p: p[0], "%", None, 1, 100, precision=0),
    # A zero reply is ambiguous on this car. Keep it in the transcript only.
    _signal(
        "soc",
        "SOC batteria EVC",
        EVC,
        "222002",
        2,
        lambda p: u16(p) / 50,
        "%",
        "battery",
        0.02,
        100,
        precision=2,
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

# Cross-model hypotheses. Keep EVC and LBC readings distinct.
CANDIDATES = (
    _signal(
        "hv_voltage",
        "Tensione batteria HV EVC",
        EVC,
        "223203",
        2,
        lambda p: u16(p) / 2,
        "V",
        "voltage",
        150,
        500,
    ),
    _signal(
        "hv_current",
        "Corrente batteria HV EVC",
        EVC,
        "223204",
        2,
        lambda p: (u16(p) - 32768) / 4,
        "A",
        "current",
        -500,
        500,
        precision=2,
    ),
    _signal(
        "rack_temp",
        "Temperatura supporto batteria EVC",
        EVC,
        "222001",
        1,
        lambda p: p[0] - 40,
        "°C",
        "temperature",
        -39,
        90,
        precision=0,
    ),
    _signal(
        "evc_temp_max",
        "Temperatura massima batteria EVC",
        EVC,
        "2233F2",
        1,
        lambda p: p[0] - 40,
        "°C",
        "temperature",
        -39,
        90,
        precision=0,
    ),
    _signal(
        "soc_lbc",
        "SOC utente LBC",
        LBC,
        "2101",
        45,
        lambda p: u32(p, 34) / 10000,
        "%",
        "battery",
        0.0001,
        100,
        precision=2,
    ),
    _signal(
        "lbc_current",
        "Corrente batteria LBC",
        LBC,
        "2101",
        45,
        lambda p: (u16(p) - 5000) / 10,
        "A",
        "current",
        -499.9,
        500,
    ),
    *(
        _signal(
            key,
            f"Temperatura {label} batteria LBC",
            LBC,
            "2104",
            75,
            _lbc_temperature(index),
            "°C",
            "temperature",
            -40,
            90,
            precision=0,
        )
        for index, key, label in (
            (72, "battery_temp_min", "minima"),
            (73, "battery_temp", "media"),
            (74, "battery_temp_max", "massima"),
        )
    ),
)

LBC29 = (0x18DADBF1, 0x18DAF1DB)
BCB = (0x792, 0x793)


def _cell(data: bytes) -> float:
    return u16(data) / 1024


def _cell_signal(index: int) -> PidDefinition:
    return _signal(
        f"cell_{index}_v",
        f"Tensione cella {index} LBC",
        LBC29,
        f"22{0x9020 + index:04X}",
        2,
        _cell,
        "V",
        "voltage",
        2,
        4.5,
        precision=4,
    )


def _temperature_signal(index: int) -> PidDefinition:
    return _signal(
        f"temp_{index}_c",
        f"Temperatura sonda {index} LBC",
        LBC29,
        f"22{0x9130 + index:04X}",
        2,
        lambda p: u16(p) / 16 - 40,
        "°C",
        "temperature",
        -39,
        90,
        precision=2,
    )


# Keep the original battery29 order for comparison with a4.
CELLS = tuple(_cell_signal(i) for i in range(1, 7))
TEMPERATURES = tuple(_temperature_signal(i) for i in range(1, 5))
USER_SOC = _signal(
    "soc_29",
    "SOC utente LBC 29 bit",
    LBC29,
    "229002",
    2,
    lambda p: u16(p) / 100,
    "%",
    "battery",
    0.01,
    100,
    precision=2,
)
MINIMUM = _signal(
    "cell_min_v",
    "Tensione minima celle LBC",
    LBC29,
    "229009",
    2,
    _cell,
    "V",
    "voltage",
    2,
    4.5,
    precision=4,
)
MAXIMUM = _signal(
    "cell_max_v",
    "Tensione massima celle LBC",
    LBC29,
    "229007",
    2,
    _cell,
    "V",
    "voltage",
    2,
    4.5,
    precision=4,
)
BATTERY29 = (
    CELLS[0],
    USER_SOC,
    _signal(
        "soh_29",
        "SOH LBC 29 bit",
        LBC29,
        "229003",
        2,
        lambda p: u16(p) / 100,
        "%",
        None,
        1,
        100,
        precision=2,
    ),
    _signal(
        "pack_v",
        "Tensione pacco LBC",
        LBC29,
        "229005",
        2,
        lambda p: u16(p) / 10,
        "V",
        "voltage",
        150,
        500,
    ),
    TEMPERATURES[0],
    MINIMUM,
    MAXIMUM,
)
# Both bounds and all samples are from this session. Never infer pack size.
CELLS29 = (CELLS[0], USER_SOC, MINIMUM, MAXIMUM, *CELLS[1:], *TEMPERATURES)
CELL_KEYS = tuple(p.key for p in (MINIMUM, MAXIMUM, *CELLS))
LBC_SIGNALS = BATTERY29 + CELLS[1:] + TEMPERATURES[1:]


def cell_spread(samples: Mapping[str, float | None]) -> float | None:
    low, high = samples.get("cell_min_v"), samples.get("cell_max_v")
    if low is None or high is None or low > high:
        return None
    for cell in CELLS:
        value = samples.get(cell.key)
        if value is not None and not low <= value <= high:
            return None
    return round((high - low) * 1000, 3)


SPREAD = DerivedDefinition(
    key="spread_mv",
    name=PRIMARY["spread_mv"],
    compute=cell_spread,
    unit="mV",
    device_class="voltage",
    inputs=CELL_KEYS,
    state_class=None,
    precision=2,
)

TWINGO = VehicleProfile(
    key="renault_twingo_electric",
    manufacturer="Renault",
    model="Twingo III Electric 22 kWh",
    name="Renault Twingo III Electric 22 kWh",
    pids=STANDARD + CANDIDATES + LBC_SIGNALS,
    derived=(SPREAD,),
    manual_only=True,
)

# Key continuity is useful for HA dashboards, but cannot prove data continuity.
SOURCES = {p.key: f"{p.tx_header:03X}/{p.mode:02X}{p.pid:0{p.pid_bytes * 2}X}" for p in TWINGO.pids}
SOURCES[SPREAD.key] = "18DADBF1/229007-229009"
SOURCES["adapter_voltage"] = "ATRV"
UNCHANGED_FROM_A1 = frozenset(
    {
        "odometer",
        "aux_voltage",
        "range",
        "soh",
        "peb_voltage",
        "peb_odometer",
        "inverter_temp",
        "adapter_voltage",
    }
)

CHARGING11 = (
    _signal(
        "mains_w",
        "Potenza attiva di rete",
        BCB,
        "22504A",
        2,
        lambda p: u16(p) - 20000,
        "W",
        None,
        -300,
        25000,
    ),
    _signal("mains_type", "Tipo rete", BCB, "225017", 1, lambda p: p[0] & 7, "", None, 0, 4),
    _signal(
        "pilot_pct", "Duty cycle pilota", BCB, "225026", 1, lambda p: p[0] / 2, "%", None, 0, 100
    ),
    _signal(
        "phase1_a",
        "Corrente fase 1 RMS",
        BCB,
        "222001",
        2,
        lambda p: u16(p) / 16 - 200,
        "A",
        None,
        0,
        80,
    ),
)
# Only read while the user observes AC charging. These two hypotheses stay
# in the diagnostic report until they are checked against real measurements.
GRID_PRESENT = _signal(
    "mains_present",
    "Presenza tensione di rete",
    BCB,
    "22500D",
    1,
    lambda p: p[0],
    "",
    None,
    0,
    1,
    precision=0,
)
PACK_CURRENT = _signal(
    "pack_current_a",
    "Corrente istantanea LBC",
    LBC29,
    "22900D",
    4,
    lambda p: (u32(p) - 48000) / 40,
    "A",
    None,
    -500,
    500,
    precision=3,
)
# Both the battery and the charger use previously observed routes or
# explicit, read-only candidates. No extra TDB or PEB header changes.
CHARGING29 = (
    *CHARGING11,
    GRID_PRESENT,
    *(p for p in BATTERY29 if p.key in {"soc_29", "soh_29", "pack_v"}),
    PACK_CURRENT,
)
CHARGING_PROBES = frozenset({"charging11", "charging29"})
PROBES = {
    "none": (),
    "battery29": BATTERY29,
    "quick29": BATTERY29,
    "cells29": CELLS29,
    "charging11": CHARGING11,
    "charging29": CHARGING29,
}


def plan(extended: bool, probe: str) -> tuple[PidDefinition, ...]:
    if probe == "none":
        return STANDARD + CANDIDATES if extended else STANDARD
    if extended or probe not in PROBES:
        raise ValueError("Scegli una sola prova")
    if probe == "battery29":
        # Probe both primary controllers before optional cluster and PEB reads.
        # Keep the older quick29, cells29 and charging sequences independent.
        fields = {p.key: p for p in (*STANDARD, *BATTERY29)}
        order = (
            "soc",
            "range",
            "soh",
            "soc_29",
            "soh_29",
            "pack_v",
            "temp_1_c",
            "cell_min_v",
            "cell_max_v",
            "cell_1_v",
            "odometer",
            "peb_voltage",
        )
        return tuple(fields[key] for key in order)
    if probe == "charging29":
        # Start with a known EVC reply. Interleave known references so a
        # single unsupported EVC measurement need not hide the BCB results.
        evc = {p.key: p for p in STANDARD + CANDIDATES if p.tx_header == EVC[0]}
        order = ("soc", "hv_voltage", "range", "hv_current", "soh")
        return tuple(evc[key] for key in order) + CHARGING29
    keys = {"odometer", "range", "soh", "soc", "peb_voltage"}
    if probe == "cells29":
        keys = {"soc"}
    elif probe == "quick29":
        keys = {"soc", "range"}
    elif probe == "charging11":
        keys.update(("hv_voltage", "hv_current"))
    return tuple(p for p in TWINGO.pids if p.key in keys) + PROBES[probe]
