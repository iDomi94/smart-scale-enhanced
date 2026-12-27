"""Per-person sensors: the values of the newest measurement."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfLength, UnitOfMass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ScaleConfigEntry
from .const import signal_update
from .coordinator import PersonResult, ScaleCoordinator
from .entity import person_device
from .measurement import Baby, Person


@dataclass(frozen=True, kw_only=True)
class PersonSensorDescription(SensorEntityDescription):
    value_fn: Callable[[PersonResult], float | int | datetime | None]
    # Measurement field the value needs: taken from the newest measurement
    # that has it. "impedance_ohm" and "heart_rate" only exist with that
    # sensor configured.
    needs: str | None = None


def _kg(
    key: str, value_fn, needs: str | None = None, precision: int = 1
) -> PersonSensorDescription:
    return PersonSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        device_class=SensorDeviceClass.WEIGHT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=precision,
        value_fn=value_fn,
        needs=needs,
    )


def _cm(key: str, needs: str) -> PersonSensorDescription:
    return PersonSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=UnitOfLength.CENTIMETERS,
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda r: getattr(r.measurement, needs),
        needs=needs,
    )


def _pct(key: str, value_fn) -> PersonSensorDescription:
    return PersonSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=value_fn,
        needs="impedance_ohm",
    )


SIZE_SENSORS = (
    _cm("height", "height_cm"),
    _cm("head_circumference", "head_circumference_cm"),
)

LAST_MEASUREMENT = PersonSensorDescription(
    key="last_measurement",
    translation_key="last_measurement",
    device_class=SensorDeviceClass.TIMESTAMP,
    value_fn=lambda r: r.measurement.timestamp,
)

SENSORS: tuple[PersonSensorDescription, ...] = (
    _kg("weight", lambda r: r.measurement.weight_kg, "weight_kg"),
    *SIZE_SENSORS,
    PersonSensorDescription(
        key="impedance",
        translation_key="impedance",
        native_unit_of_measurement="Ω",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda r: r.measurement.impedance_ohm,
        needs="impedance_ohm",
    ),
    PersonSensorDescription(
        key="heart_rate",
        translation_key="heart_rate",
        native_unit_of_measurement="bpm",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda r: r.measurement.heart_rate,
        needs="heart_rate",
    ),
    PersonSensorDescription(
        key="bmi",
        translation_key="bmi",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda r: r.composition.bmi,
        needs="weight_kg",
    ),
    PersonSensorDescription(
        key="bmr",
        translation_key="bmr",
        native_unit_of_measurement=UnitOfEnergy.KILO_CALORIE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda r: r.composition.bmr,
        needs="weight_kg",
    ),
    PersonSensorDescription(
        key="visceral_fat",
        translation_key="visceral_fat",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda r: r.composition.visceral_fat,
        needs="weight_kg",
    ),
    _pct("body_fat", lambda r: r.composition.body_fat_pct),
    _pct("water", lambda r: r.composition.water_pct),
    _kg("lean_body_mass", lambda r: r.composition.lean_body_mass_kg, "impedance_ohm"),
    _kg("muscle_mass", lambda r: r.composition.muscle_mass_kg, "impedance_ohm"),
    _kg("bone_mass", lambda r: r.composition.bone_mass_kg, "impedance_ohm"),
    LAST_MEASUREMENT,
)

BABY_SENSORS: tuple[PersonSensorDescription, ...] = (
    _kg("weight", lambda r: r.measurement.weight_kg, "weight_kg", precision=2),
    *SIZE_SENSORS,
    LAST_MEASUREMENT,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ScaleConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        PersonSensor(entry.entry_id, coordinator, person, description)
        for person in coordinator.persons
        for description in SENSORS
        if (description.needs != "impedance_ohm" or coordinator.impedance_entity)
        and (description.needs != "heart_rate" or coordinator.heart_rate_entity)
    )
    async_add_entities(
        PersonSensor(entry.entry_id, coordinator, baby, description)
        for baby in coordinator.babies
        for description in BABY_SENSORS
    )


class PersonSensor(SensorEntity):
    """A value of a person's newest measurement (kept in the history, so it
    survives restarts and follows when measurements are deleted)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    entity_description: PersonSensorDescription

    def __init__(
        self,
        entry_id: str,
        coordinator: ScaleCoordinator,
        person: Person | Baby,
        description: PersonSensorDescription,
    ) -> None:
        self.entity_description = description
        self._entry_id = entry_id
        self._coordinator = coordinator
        self._person = person
        self._attr_unique_id = f"{entry_id}_{person.id}_{description.key}"
        self._attr_device_info = person_device(
            entry_id, person, coordinator.scale_device_id
        )
        self._update_value()

    def _update_value(self) -> None:
        result = self._coordinator.latest(self._person, self.entity_description.needs)
        self._attr_native_value = (
            self.entity_description.value_fn(result) if result else None
        )

    @callback
    def _handle_update(self) -> None:
        self._update_value()
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_update(self._entry_id), self._handle_update
            )
        )
