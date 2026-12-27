"""Measurement lists: one per person and one for unassigned measurements.

A to-do list entity gives a list view and deleting single entries in the
Home Assistant UI; deleting an entry deletes the measurement.
"""

from __future__ import annotations

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import ScaleConfigEntry
from .body_composition import BodyComposition
from .const import UNASSIGNED, signal_update
from .coordinator import ScaleCoordinator
from .entity import person_device, scale_device
from .measurement import SOURCE_MANUAL, Baby, Measurement, Person

LABELS = {
    "de": {
        "fat": "Fett",
        "muscle": "Muskeln",
        "water": "Wasser",
        "bmi": "BMI",
        "height": "Größe",
        "head": "Kopf",
        "manual": "manuell",
    },
    "en": {
        "fat": "Fat",
        "muscle": "Muscle",
        "water": "Water",
        "bmi": "BMI",
        "height": "Height",
        "head": "Head",
        "manual": "manual",
    },
}


def _num(value: float, digits: int, language: str) -> str:
    text = f"{value:.{digits}f}"
    return text.replace(".", ",") if language == "de" else text


def _summary(measurement: Measurement, language: str) -> str:
    if measurement.weight_kg is not None:
        return f"{_num(measurement.weight_kg, 2, language)} kg"
    parts = []
    if measurement.height_cm is not None:
        parts.append(f"{_num(measurement.height_cm, 1, language)} cm")
    if measurement.head_circumference_cm is not None:
        head = _num(measurement.head_circumference_cm, 1, language)
        parts.append(f"{LABELS.get(language, LABELS['en'])['head']} {head} cm")
    return " · ".join(parts)


def _description(
    measurement: Measurement, composition: BodyComposition | None, language: str
) -> str:
    labels = LABELS.get(language, LABELS["en"])
    parts = []
    if measurement.height_cm is not None:
        parts.append(f"{labels['height']} {_num(measurement.height_cm, 1, language)} cm")
    if measurement.head_circumference_cm is not None:
        head = _num(measurement.head_circumference_cm, 1, language)
        parts.append(f"{labels['head']} {head} cm")
    if measurement.impedance_ohm:
        parts.append(f"{_num(measurement.impedance_ohm, 1, language)} Ω")
    if measurement.heart_rate:
        parts.append(f"{measurement.heart_rate} bpm")
    if composition is not None:
        parts.append(f"{labels['bmi']} {_num(composition.bmi, 1, language)}")
        if composition.body_fat_pct is not None:
            parts.append(f"{labels['fat']} {_num(composition.body_fat_pct, 1, language)} %")
        if composition.muscle_mass_kg is not None:
            parts.append(
                f"{labels['muscle']} {_num(composition.muscle_mass_kg, 1, language)} kg"
            )
        if composition.water_pct is not None:
            parts.append(f"{labels['water']} {_num(composition.water_pct, 1, language)} %")
    if measurement.source == SOURCE_MANUAL:
        parts.append(labels["manual"])
    return " · ".join(parts)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ScaleConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[MeasurementList] = [
        MeasurementList(entry.entry_id, entry.title, coordinator, person)
        for person in (*coordinator.persons, *coordinator.babies)
    ]
    entities.append(MeasurementList(entry.entry_id, entry.title, coordinator, None))
    async_add_entities(entities)


class MeasurementList(TodoListEntity):
    """The measurements of one person (or the unassigned ones), newest first."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_supported_features = TodoListEntityFeature.DELETE_TODO_ITEM

    def __init__(
        self,
        entry_id: str,
        title: str,
        coordinator: ScaleCoordinator,
        person: Person | Baby | None,
    ) -> None:
        self._entry_id = entry_id
        self._coordinator = coordinator
        self._person = person
        self._key = person.id if person else UNASSIGNED
        if person is None:
            self._attr_translation_key = "unassigned"
            self._attr_device_info = scale_device(entry_id, title)
        else:
            self._attr_translation_key = "measurements"
            self._attr_device_info = person_device(
                entry_id, person, coordinator.scale_device_id
            )
        self._attr_unique_id = f"{entry_id}_{self._key}_measurements"

    @property
    def todo_items(self) -> list[TodoItem]:
        language = (self.hass.config.language or "en").split("-")[0]
        items = []
        for measurement in self._coordinator.measurements(self._key):
            composition = (
                self._coordinator.composition(self._person, measurement)
                if self._person
                else None
            )
            items.append(
                TodoItem(
                    uid=measurement.id,
                    summary=_summary(measurement, language),
                    status=TodoItemStatus.NEEDS_ACTION,
                    due=dt_util.as_local(measurement.timestamp),
                    description=_description(measurement, composition, language),
                )
            )
        return items

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        self._coordinator.delete_measurements(self._key, set(uids))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_update(self._entry_id), self._handle_update
            )
        )
