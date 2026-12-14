"""Conservative BLE layouts. Names and advertised services are hints only."""

from __future__ import annotations

from dataclasses import dataclass

AUTO = "auto"
VEEPEAK = "veepeak"
VGATE = "vgate_icar_pro_2s"


def uuid128(value: str) -> str:
    value = value.lower()
    if len(value) == 4:
        return f"0000{value}-0000-1000-8000-00805f9b34fb"
    return value


@dataclass(frozen=True)
class Layout:
    key: str
    label: str
    service: str
    notify: str
    write: str
    names: tuple[str, ...]
    allow_reverse: bool = False
    prefer_response: bool = True
    # Capability metadata only. No driver sends sleep/wake commands.
    standby: str = "unknown"
    wake: str = "unknown"


LAYOUTS = {
    VEEPEAK: Layout(
        VEEPEAK,
        "Veepeak BLE",
        "fff0",
        "fff1",
        "fff2",
        ("veepeak", "obdcheck"),
        allow_reverse=True,
        prefer_response=False,
    ),
    VGATE: Layout(
        VGATE,
        "Vgate iCar Pro 2S",
        "18f0",
        "2af0",
        "2af1",
        ("ios-vlink", "vgate", "icar pro", "icarpro"),
        standby="unverified",
        wake="unverified",
    ),
}


def candidates(name: str | None, uuids: list[str]) -> list[str]:
    """Passive advertisement hints, never authorization to connect."""
    services = {uuid128(uuid) for uuid in uuids}
    return [
        p.key
        for p in LAYOUTS.values()
        if (name or "").casefold().startswith(p.names) or uuid128(p.service) in services
    ]


def resolve(services, selected: str):
    """Require one unambiguous layout on one service and matching properties."""
    found = []
    observed = []
    for service in services:
        for layout in LAYOUTS.values():
            if uuid128(service.uuid) != uuid128(layout.service):
                continue
            observed.append(layout.key)
            if selected not in (AUTO, layout.key):
                continue
            chars = list(service.characteristics)
            for rx, tx in ((layout.notify, layout.write), (layout.write, layout.notify)):
                notify = [
                    c
                    for c in chars
                    if uuid128(c.uuid) == uuid128(rx)
                    and {"notify", "indicate"}.intersection(c.properties)
                ]
                write = [
                    c
                    for c in chars
                    if uuid128(c.uuid) == uuid128(tx)
                    and {"write", "write-without-response"}.intersection(c.properties)
                ]
                if len(notify) == len(write) == 1:
                    found.append((layout, notify[0], write[0]))
                    break
                if not layout.allow_reverse:
                    break
    if len(found) == 1:
        return found[0]
    if found:
        raise ValueError("ambiguous_layout")
    if observed and selected != AUTO and selected not in observed:
        raise ValueError("model_mismatch")
    raise ValueError("invalid_characteristics" if observed else "unsupported_service")
