"""Action to enter measurements by hand."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import ScaleCoordinator
from .entity import person_device_identifier
from .measurement import Baby, Person

SERVICE_ADD_MEASUREMENT = "add_measurement"
ATTR_TIMESTAMP = "timestamp"
ATTR_WEIGHT = "weight_kg"
ATTR_HEIGHT = "height_cm"
ATTR_HEAD_CIRCUMFERENCE = "head_circumference_cm"
VALUES = (ATTR_WEIGHT, ATTR_HEIGHT, ATTR_HEAD_CIRCUMFERENCE)


def _number(minimum: float, maximum: float) -> vol.All:
    return vol.All(vol.Coerce(float), vol.Range(min=minimum, max=maximum))


# Keep the ranges in step with services.yaml.
ADD_MEASUREMENT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): cv.string,
        vol.Optional(ATTR_TIMESTAMP): cv.datetime,
        vol.Optional(ATTR_WEIGHT): _number(0.5, 300),
        vol.Optional(ATTR_HEIGHT): _number(30, 250),
        vol.Optional(ATTR_HEAD_CIRCUMFERENCE): _number(20, 70),
    }
)


def _error(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def _find_person(
    hass: HomeAssistant, device_id: str
) -> tuple[ScaleCoordinator, Person | Baby]:
    registry = dr.async_get(hass)
    device = registry.async_get(device_id)
    if device is None:
        raise _error("unknown_device")
    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if any(
            d.id == device.id
            for d in dr.async_entries_for_config_entry(registry, entry.entry_id)
        )
    ]
    if not entries:
        raise _error("unknown_device")
    for entry in entries:
        if entry.state is not ConfigEntryState.LOADED:
            raise _error("not_loaded")
        coordinator: ScaleCoordinator = entry.runtime_data
        for person in (*coordinator.persons, *coordinator.babies):
            if (
                person_device_identifier(entry.entry_id, person.id)
                in device.identifiers
            ):
                return coordinator, person
    raise _error("not_a_person")


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    @callback
    def add_measurement(call: ServiceCall) -> None:
        coordinator, person = _find_person(hass, call.data[ATTR_DEVICE_ID])
        values = {key: call.data[key] for key in VALUES if key in call.data}
        if not values:
            raise _error("no_value")
        now = dt_util.utcnow()
        # Without a time zone: local time.
        timestamp = dt_util.as_utc(call.data.get(ATTR_TIMESTAMP, now))
        if timestamp > now:
            raise _error("future_timestamp")
        coordinator.add_manual_measurement(person, timestamp, **values)

    hass.services.async_register(
        DOMAIN, SERVICE_ADD_MEASUREMENT, add_measurement, schema=ADD_MEASUREMENT_SCHEMA
    )
