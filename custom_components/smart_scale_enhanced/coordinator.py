"""Turn the scale's sensor updates into per-person measurements."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
import logging
from typing import Any
import uuid

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_REPORTED, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    EventStateReportedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .body_composition import BodyComposition, compute
from .const import (
    CONF_HEART_RATE_ENTITY,
    CONF_IMPEDANCE_ENTITY,
    CONF_PERSONS,
    CONF_TOLERANCE,
    CONF_WEIGHT_ENTITY,
    DEFAULT_TOLERANCE_KG,
    DOMAIN,
    EVENT_MEASUREMENT,
    LEAD_SECONDS,
    MAX_HISTORY,
    QUIET_SECONDS,
    UNASSIGNED,
    signal_update,
)
from .measurement import (
    Assignment,
    Measurement,
    Person,
    assign_person,
    reference_weight,
    same_values,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1


@dataclass
class PersonResult:
    """A measurement of a person with the values computed from it."""

    measurement: Measurement
    composition: BodyComposition


def _number(state: State | None) -> float | None:
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
        return None
    try:
        return float(state.state)
    except ValueError:
        return None


class ScaleCoordinator:
    """Collect weighings from the scale's sensors, assign and keep them."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry_id = entry.entry_id
        data = {**entry.data, **entry.options}
        self.weight_entity: str = data[CONF_WEIGHT_ENTITY]
        self.impedance_entity: str | None = data.get(CONF_IMPEDANCE_ENTITY)
        self.heart_rate_entity: str | None = data.get(CONF_HEART_RATE_ENTITY)
        self.persons = [Person.from_dict(p) for p in entry.options.get(CONF_PERSONS, [])]
        self.tolerance = float(entry.options.get(CONF_TOLERANCE, DEFAULT_TOLERANCE_KG))
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        # person id or UNASSIGNED -> measurements, oldest first
        self.history: dict[str, list[Measurement]] = {}
        self._weighing_start: datetime | None = None
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._unsubs: list[CALLBACK_TYPE] = []

    # --- lifecycle -----------------------------------------------------------

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        keys = {p.id for p in self.persons} | {UNASSIGNED}
        self.history = {
            key: [Measurement.from_dict(m) for m in items]
            for key, items in data.get("history", {}).items()
            if key in keys  # drop the history of removed persons
        }

    @callback
    def async_start(self) -> None:
        self._unsubs.append(
            async_track_state_change_event(
                self.hass, [self.weight_entity], self._weight_changed
            )
        )
        # The same weight written again: needed for a real weighing with the
        # same weight but another impedance or heart rate, where the weight
        # sensor's state does not change. Plain repeats of the last weighing
        # (the scale re-advertises it) are dropped in _weighing_complete.
        self._unsubs.append(
            self.hass.bus.async_listen(
                EVENT_STATE_REPORTED,
                self._weight_reported,
                event_filter=self._is_weight_event,
            )
        )

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None

    # --- collecting a weighing -----------------------------------------------

    @callback
    def _is_weight_event(self, event_data: EventStateReportedData) -> bool:
        return event_data["entity_id"] == self.weight_entity

    @callback
    def _weight_changed(self, event: Event[EventStateChangedData]) -> None:
        # No old state: the sensor was just added or restored at startup.
        if event.data["old_state"] is None:
            return
        self._weight_update(event.data["new_state"])

    @callback
    def _weight_reported(self, event: Event[EventStateReportedData]) -> None:
        """Same weight written again (same value as the last weighing)."""
        self._weight_update(event.data["new_state"])

    def _weight_update(self, state: State | None) -> None:
        if _number(state) is None:
            return
        assert state is not None
        if self._weighing_start is None:
            self._weighing_start = state.last_reported
        if self._cancel_timer is not None:
            self._cancel_timer()
        self._cancel_timer = async_call_later(
            self.hass, QUIET_SECONDS, self._weighing_complete
        )

    def _fresh(self, entity_id: str | None, since: datetime) -> float | None:
        """Value of entity_id if it was reported for this weighing."""
        if entity_id is None:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.last_reported < since:
            return None
        return _number(state)

    @callback
    def _weighing_complete(self, _now: datetime) -> None:
        self._cancel_timer = None
        start, self._weighing_start = self._weighing_start, None
        weight = _number(self.hass.states.get(self.weight_entity))
        if start is None or weight is None:
            return
        since = start - timedelta(seconds=LEAD_SECONDS)
        impedance = self._fresh(self.impedance_entity, since)
        heart_rate = self._fresh(self.heart_rate_entity, since)
        measurement = Measurement(
            id=uuid.uuid4().hex,
            timestamp=start,
            weight_kg=weight,
            impedance_ohm=impedance,
            heart_rate=int(heart_rate) if heart_rate is not None else None,
        )
        latest = self.latest_measurement()
        if latest is not None and same_values(measurement, latest):
            _LOGGER.debug("Weighing equals the last measurement, ignored: %s", measurement)
            return
        self.add_measurement(measurement)

    # --- measurements --------------------------------------------------------

    def add_measurement(self, measurement: Measurement) -> None:
        references = {
            p.id: reference_weight(p, self.history.get(p.id, [])) for p in self.persons
        }
        result = assign_person(
            self.persons, references, measurement.weight_kg, self.tolerance
        )
        _LOGGER.debug("Measurement %s -> %s", measurement, result)
        if (
            result.result is Assignment.MATCHED
            and result.person is not None
            and result.person.require_impedance
            and self.impedance_entity is not None
            and measurement.impedance_ohm is None
        ):
            _LOGGER.debug(
                "Weighing of %s without impedance ignored", result.person.name
            )
            return

        event: dict[str, Any] = {
            "weight_entity": self.weight_entity,
            "measurement_id": measurement.id,
            "assignment": result.result.value,
            "person_id": None,
            "person": None,
            "candidates": result.candidates,
            "weight": measurement.weight_kg,
            "impedance": measurement.impedance_ohm,
            "heart_rate": measurement.heart_rate,
            "timestamp": measurement.timestamp.isoformat(),
        }
        if result.result is Assignment.MATCHED and result.person is not None:
            key = result.person.id
            composition = self.composition(result.person, measurement)
            event.update(
                person_id=result.person.id,
                person=result.person.name,
                **asdict(composition),
            )
        else:
            key = UNASSIGNED

        items = self.history.setdefault(key, [])
        items.append(measurement)
        items.sort(key=lambda m: m.timestamp)
        del items[:-MAX_HISTORY]
        self._save()
        self.hass.bus.async_fire(EVENT_MEASUREMENT, event)
        async_dispatcher_send(self.hass, signal_update(self.entry_id))

    def latest_measurement(self) -> Measurement | None:
        """The newest stored measurement of anyone, unassigned included."""
        stored = [m for items in self.history.values() for m in items]
        return max(stored, key=lambda m: m.timestamp, default=None)

    def delete_measurements(self, key: str, ids: set[str]) -> None:
        self.history[key] = [m for m in self.history.get(key, []) if m.id not in ids]
        self._save()
        async_dispatcher_send(self.hass, signal_update(self.entry_id))

    def measurements(self, key: str) -> list[Measurement]:
        """Newest first."""
        return sorted(self.history.get(key, []), key=lambda m: m.timestamp, reverse=True)

    def composition(self, person: Person, measurement: Measurement) -> BodyComposition:
        return compute(
            measurement.weight_kg,
            person.height_cm,
            person.age(dt_util.as_local(measurement.timestamp).date()),
            person.sex,
            measurement.impedance_ohm,
        )

    def latest(self, person: Person, needs: str | None = None) -> PersonResult | None:
        """The person's newest measurement; with needs ("impedance_ohm",
        "heart_rate") the newest one that has that value."""
        for measurement in self.measurements(person.id):
            if needs is None or getattr(measurement, needs):
                return PersonResult(measurement, self.composition(person, measurement))
        return None

    def _data(self) -> dict[str, Any]:
        return {
            "history": {
                key: [m.as_dict() for m in items] for key, items in self.history.items()
            }
        }

    def _save(self) -> None:
        self._store.async_delay_save(self._data, 1)

    async def async_flush(self) -> None:
        """Write now: a reload (e.g. after adding a person) reads the store
        before a delayed save would have written it."""
        await self._store.async_save(self._data())
