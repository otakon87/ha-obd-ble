"""Signal validity and malformed ISO-TP fixtures."""

from dataclasses import replace

import pytest
from elm.obd import ObdDecodeError, assemble_isotp_messages, extract_payload, parse_frame_line
from vehicles.registry import get_profile

PROFILE = get_profile("renault_twingo_electric")
PIDS = {p.key: p for p in PROFILE.pids}


def test_manual_only():
    assert PROFILE.manual_only and len(PIDS) == 32
    assert all(not pid.verified and pid.rx_header is not None for pid in PROFILE.pids)
    with pytest.raises(ValueError):
        replace(PROFILE.pids[0], rx_header=0x800)


@pytest.mark.parametrize(
    ("key", "raw", "expected"),
    [
        ("odometer", "012345", 74565),
        ("soc", "1388", 100),
        ("soc", "0BB8", 60),
        ("hv_current", "7FB0", -20),
        ("hv_current", "8050", 20),
        ("hv_voltage", "0320", 400),
        ("soh", "60", 96),
        ("range", "00A0", 160),
        ("battery_temp_min", "00" * 72 + "202731", -8),
        ("inverter_temp", "008200", 25),
        ("peb_voltage", "02BC", 350),
        ("aux_voltage", "30D4", 12.5),
    ],
)
def test_decode(key, raw, expected):
    data = bytes.fromhex(raw)
    assert PIDS[key].decode(data) == pytest.approx(expected)
    for invalid in (data[:-1], data + b"\x00"):
        with pytest.raises(ValueError):
            PIDS[key].decode(invalid)


@pytest.mark.parametrize(
    ("key", "raw"),
    [
        ("hv_current", "0000"),
        ("soc", "0000"),
        ("soc", "00"),
        ("soc", "1389"),
        ("hv_voltage", "0000"),
        ("hv_voltage", "FFFF"),
        ("hv_current", "FFFF"),
        ("odometer", "FFFFFF"),
        ("soc_lbc", "2711"),
        ("soh", "FF"),
        ("range", "FFFF"),
        ("battery_temp", "00" * 72 + "403D41"),
        ("battery_temp", "00" * 75),
        ("soc_lbc", "00" * 45),
        ("soc_lbc", "00" * 34 + "FFFFFFFF" + "00" * 7),
    ],
)
def test_invalid_signals(key, raw):
    with pytest.raises(ValueError):
        PIDS[key].decode(bytes.fromhex(raw))


def test_corrupt_isotp():
    assert parse_frame_line("8000162") is None
    assert parse_frame_line("76308" + "00" * 8) is None
    for parts in (["10"], ["1001610000000000", "2100"], ["1008419A06006400", "21FF"]):
        assert not assemble_isotp_messages([(0x7EC, bytes.fromhex(f)) for f in parts], 0x7EC)
    with pytest.raises(ObdDecodeError):
        extract_payload([bytes.fromhex("7F0131")], 0x22, 0x3206, 2)


def test_long_lbc_payloads():
    data = (5030).to_bytes(2) + bytes(32) + (578123).to_bytes(4) + bytes(7)
    assert PIDS["soc_lbc"].decode(data) == pytest.approx(57.8123)
    assert PIDS["lbc_current"].decode(data) == 3
    for wrong in (data[:-1], data + b"\x00"):
        with pytest.raises(ValueError):
            PIDS["soc_lbc"].decode(wrong)
