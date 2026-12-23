"""Device info shared by the platforms."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN
from .measurement import Baby, Person


def scale_device(entry_id: str, title: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name=title,
        manufacturer="Smart Scale Enhanced",
        model="Scale",
    )


def person_device(entry_id: str, person: Person | Baby) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry_id}_{person.id}")},
        name=person.name,
        manufacturer="Smart Scale Enhanced",
        model="Baby" if isinstance(person, Baby) else "Person",
        via_device=(DOMAIN, entry_id),
    )
