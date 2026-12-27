"""Device info shared by the platforms."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN
from .measurement import Baby, Person


def person_device_identifier(entry_id: str, key: str) -> tuple[str, str]:
    return (DOMAIN, f"{entry_id}_{key}")


def scale_device(entry_id: str, title: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name=title,
        manufacturer="Smart Scale Enhanced",
        model="Scale",
    )


def person_device(
    entry_id: str, person: Person | Baby, scale_device_id: str
) -> DeviceInfo:
    info = DeviceInfo(
        identifiers={person_device_identifier(entry_id, person.id)},
        name=person.name,
        manufacturer="Smart Scale Enhanced",
        model="Baby" if isinstance(person, Baby) else "Person",
    )
    # Older Home Assistant versions only know via_device; newer ones deprecate
    # it and refuse it when a renamed entity is added again.
    if "via_device_id" in DeviceInfo.__annotations__:
        info["via_device_id"] = scale_device_id
    else:
        info["via_device"] = (DOMAIN, entry_id)
    return info
