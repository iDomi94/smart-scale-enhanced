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
    CONF_BABIES,
    CONF_DELTA_WINDOW,
    CONF_HEART_RATE_ENTITY,
    CONF_IMPEDANCE_ENTITY,
    CONF_PERSONS,
    CONF_TOLERANCE,
    CONF_WEIGHT_ENTITY,
    DEFAULT_DELTA_WINDOW_MIN,
    DEFAULT_TOLERANCE_KG,
    DOMAIN,
    EVENT_MEASUREMENT,
    EVENT_MEASUREMENT_UPDATED,
    LEAD_SECONDS,
    MAX_HISTORY,
    MERGE_SECONDS,
    QUIET_SECONDS,
    UNASSIGNED,
    signal_update,
)
from .measurement import (
    SOURCE_MANUAL,
    SOURCE_SCALE,
    Assignment,
    Baby,
    DeltaMatch,
    Measurement,
    Person,
    assign_person,
    match_delta,
    reference_weight,
    same_values,
    same_weight,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1


@dataclass
class PersonResult:
    """A measurement of a person with the values computed from it."""

    measurement: Measurement
    # None for babies (the formulas are for adults) and without a weight.
    composition: BodyComposition | None


@dataclass
class RecentWeighing:
    """A weighing as measured, kept for a short time to find baby weighings."""

    measurement: Measurement
    used_alone: bool = False  # a person without the baby (several babies: again)
    used_together: bool = False  # a person with the baby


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
        self.scale_device_id = ""  # set during setup, before the platforms
        data = {**entry.data, **entry.options}
        self.weight_entity: str = data[CONF_WEIGHT_ENTITY]
        self.impedance_entity: str | None = data.get(CONF_IMPEDANCE_ENTITY)
        self.heart_rate_entity: str | None = data.get(CONF_HEART_RATE_ENTITY)
        self.persons = [Person.from_dict(p) for p in entry.options.get(CONF_PERSONS, [])]
        self.tolerance = float(entry.options.get(CONF_TOLERANCE, DEFAULT_TOLERANCE_KG))
        self.babies = [Baby.from_dict(b) for b in entry.options.get(CONF_BABIES, [])]
        self.delta_window = timedelta(
            minutes=float(entry.options.get(CONF_DELTA_WINDOW, DEFAULT_DELTA_WINDOW_MIN))
        )
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        # person id, baby id or UNASSIGNED -> measurements, oldest first
        self.history: dict[str, list[Measurement]] = {}
        # person id -> measured heights, oldest first; rebuilt after changes
        self._heights: dict[str, list[tuple[datetime, float]]] = {}
        # The last weighing as measured, stored or not: the scale repeats it.
        self._last_weighing: Measurement | None = None
        # Id of the last weighing if dropped for want of an impedance, which
        # may still come.
        self._missing_impedance: str | None = None
        self._recent: list[RecentWeighing] = []
        # Baby button: weighings started until then are not stored for persons.
        self._baby_until: datetime | None = None
        self._weighing_start: datetime | None = None
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._unsubs: list[CALLBACK_TYPE] = []

    # --- lifecycle -----------------------------------------------------------

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        keys = {p.id for p in (*self.persons, *self.babies)} | {UNASSIGNED}
        self.history = {
            key: [Measurement.from_dict(m) for m in items]
            for key, items in data.get("history", {}).items()
            if key in keys  # drop the history of removed persons
        }
        if last := data.get("last_weighing"):
            self._last_weighing = Measurement.from_dict(last)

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

    def _body_values(self, since: datetime) -> tuple[float | None, int | None, bool]:
        """Impedance and heart rate of the weighing, without old values.

        A sensor can report the value of the previous weighing again, maybe
        of another person: when it is polled, or when the scale could not
        measure the impedance (socks). Two weighings practically never have
        the same impedance, so an unchanged one is old. Equal heart rates do
        happen; an unchanged one is old only if the impedance did not change
        either. The last item: there were values, but only old ones.
        """
        impedance = self._fresh(self.impedance_entity, since)
        heart_rate = self._fresh(self.heart_rate_entity, since)
        reported = impedance is not None or heart_rate is not None
        if self.impedance_entity is not None:
            if not self._changed(self.impedance_entity, since):
                impedance = None
            if impedance is None and not self._changed(self.heart_rate_entity, since):
                heart_rate = None
        return (
            impedance,
            int(heart_rate) if heart_rate is not None else None,
            reported and impedance is None and heart_rate is None,
        )

    def _changed(self, entity_id: str | None, since: datetime) -> bool:
        state = self.hass.states.get(entity_id) if entity_id else None
        return state is not None and state.last_changed >= since

    def _complete_weighing(
        self, weighing: Measurement, impedance: float | None, heart_rate: int | None
    ) -> None:
        """Add values that came after the weight to the weighing."""
        if impedance is None:
            impedance = weighing.impedance_ohm
        if heart_rate is None:
            heart_rate = weighing.heart_rate
        if (impedance, heart_rate) == (weighing.impedance_ohm, weighing.heart_rate):
            _LOGGER.debug("Nothing new for the last weighing: %s", weighing)
            return
        # The stored one is another object after a reload.
        stored = [
            (key, m)
            for key, items in self.history.items()
            for m in items
            if m.id == weighing.id
        ]
        for measurement in (weighing, *(m for _, m in stored)):
            measurement.impedance_ohm = impedance
            measurement.heart_rate = heart_rate
        self._save()
        if self._missing_impedance == weighing.id and impedance is not None:
            self.add_measurement(weighing)
            return
        # Not stored: used for a baby, waiting for one, or deleted.
        for key, measurement in stored:
            self._announce_update(key, measurement)

    def _announce_update(self, key: str, measurement: Measurement) -> None:
        person = next((p for p in self.persons if p.id == key), None)
        event: dict[str, Any] = {
            **self._event_data(measurement),
            "person_id": person.id if person else None,
            "person": person.name if person else None,
        }
        composition = self.composition(person, measurement) if person else None
        if composition is not None:
            event.update(asdict(composition))
        self.hass.bus.async_fire(EVENT_MEASUREMENT_UPDATED, event)
        async_dispatcher_send(self.hass, signal_update(self.entry_id))

    @callback
    def _weighing_complete(self, _now: datetime) -> None:
        self._cancel_timer = None
        start, self._weighing_start = self._weighing_start, None
        weight = _number(self.hass.states.get(self.weight_entity))
        if start is None or weight is None:
            return
        # Not just the last stored one: weighings with a baby are not stored.
        latest = self._last_weighing or self.latest_weighing()
        repeated = (
            latest is not None
            and latest.weight_kg is not None
            and same_weight(weight, latest.weight_kg)
        )
        merge = (
            repeated
            and latest is not None
            and start - latest.timestamp <= timedelta(seconds=MERGE_SECONDS)
        )
        since = (latest.timestamp if merge and latest else start) - timedelta(
            seconds=LEAD_SECONDS
        )
        impedance, heart_rate, only_old = self._body_values(since)
        if merge and latest is not None:
            self._complete_weighing(latest, impedance, heart_rate)
            return
        measurement = Measurement(
            id=uuid.uuid4().hex,
            timestamp=start,
            weight_kg=weight,
            impedance_ohm=impedance,
            heart_rate=heart_rate,
        )
        if latest is not None and (
            same_values(measurement, latest) or (repeated and only_old)
        ):
            _LOGGER.debug("Weighing equals the last one, ignored: %s", measurement)
            return
        self._last_weighing = measurement
        self._save()
        if self._baby_weighing(measurement):
            self._baby_until = None
        elif self._baby_until is not None and start <= self._baby_until:
            _LOGGER.debug("Waiting for a baby weighing, not stored: %s", measurement)
        else:
            self.add_measurement(measurement)

    # --- babies --------------------------------------------------------------

    @callback
    def expect_baby(self) -> None:
        """The next weighings are for a baby: store nothing for persons."""
        self._baby_until = dt_util.utcnow() + self.delta_window

    def _baby_weighing(self, measurement: Measurement) -> bool:
        """Pair the weighing with recent ones whose difference is a baby.

        The order does not matter. Neither weighing of a pair is kept for a
        person (weighed with clothes on); one already stored is removed.
        """
        if not self.babies:
            return False
        new = RecentWeighing(measurement)
        self._recent = [
            r
            for r in self._recent
            if measurement.timestamp - r.measurement.timestamp <= self.delta_window
        ]
        found = False
        for other in reversed(self._recent):
            alone, together = sorted(
                (new, other), key=lambda r: r.measurement.weight_kg
            )
            if alone.used_together or together.used_together or together.used_alone:
                continue
            pair = {alone.measurement.id, together.measurement.id}
            references = {
                p.id: reference_weight(
                    p, [m for m in self.history.get(p.id, []) if m.id not in pair]
                )
                for p in (*self.persons, *self.babies)
            }
            match = match_delta(
                alone.measurement.weight_kg,
                together.measurement.weight_kg,
                self.persons,
                self.babies,
                references,
                self.tolerance,
            )
            if match is None:
                continue
            alone.used_alone = together.used_together = found = True
            for key, items in self.history.items():
                self.history[key] = [m for m in items if m.id not in pair]
            self._add_baby_measurement(match, alone.measurement, together.measurement)
        self._recent.append(new)
        return found

    def _add_baby_measurement(
        self, match: DeltaMatch, alone: Measurement, together: Measurement
    ) -> None:
        _LOGGER.debug("Baby weighing %s, %s -> %s", alone, together, match)
        measurement = Measurement(
            id=uuid.uuid4().hex,
            timestamp=together.timestamp,
            weight_kg=match.weight_kg,
        )
        baby = match.baby
        self._store_measurement(
            baby.id if baby else UNASSIGNED,
            measurement,
            {
                "assignment": (
                    Assignment.DELTA if baby else Assignment.AMBIGUOUS
                ).value,
                "person_id": baby.id if baby else None,
                "person": baby.name if baby else None,
                "candidates": match.candidates,
                "carrier_id": match.carrier.id,
                "carrier": match.carrier.name,
                "weight_alone": alone.weight_kg,
                "weight_together": together.weight_kg,
            },
        )

    # --- measurements --------------------------------------------------------

    def add_measurement(self, measurement: Measurement) -> None:
        references = {
            p.id: reference_weight(p, self.history.get(p.id, [])) for p in self.persons
        }
        result = assign_person(
            self.persons, references, measurement.weight_kg, self.tolerance
        )
        _LOGGER.debug("Measurement %s -> %s", measurement, result)
        self._missing_impedance = None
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
            self._missing_impedance = measurement.id
            return

        event: dict[str, Any] = {
            "assignment": result.result.value,
            "person_id": None,
            "person": None,
            "candidates": result.candidates,
        }
        if result.result is Assignment.MATCHED and result.person is not None:
            key = result.person.id
            event.update(person_id=result.person.id, person=result.person.name)
            composition = self.composition(result.person, measurement)
            if composition is not None:
                event.update(asdict(composition))
        else:
            key = UNASSIGNED
        self._store_measurement(key, measurement, event)

    def _event_data(self, measurement: Measurement) -> dict[str, Any]:
        return {
            "weight_entity": self.weight_entity,
            "measurement_id": measurement.id,
            "weight": measurement.weight_kg,
            "impedance": measurement.impedance_ohm,
            "heart_rate": measurement.heart_rate,
            "timestamp": measurement.timestamp.isoformat(),
        }

    def _store_measurement(
        self, key: str, measurement: Measurement, event: dict[str, Any]
    ) -> None:
        """Keep the measurement and announce it."""
        event = {**self._event_data(measurement), **event}
        items = self.history.setdefault(key, [])
        items.append(measurement)
        items.sort(key=lambda m: m.timestamp)
        del items[:-MAX_HISTORY]
        self._save()
        self.hass.bus.async_fire(EVENT_MEASUREMENT, event)
        async_dispatcher_send(self.hass, signal_update(self.entry_id))

    def add_manual_measurement(
        self,
        person: Person | Baby,
        timestamp: datetime,
        weight_kg: float | None = None,
        height_cm: float | None = None,
        head_circumference_cm: float | None = None,
    ) -> None:
        """Store values entered by hand for the person, whatever the weight."""
        measurement = Measurement(
            id=uuid.uuid4().hex,
            timestamp=timestamp,
            weight_kg=weight_kg,
            height_cm=height_cm,
            head_circumference_cm=head_circumference_cm,
            source=SOURCE_MANUAL,
        )
        event: dict[str, Any] = {
            "assignment": Assignment.MANUAL.value,
            "person_id": person.id,
            "person": person.name,
            "candidates": [],
            "height_cm": height_cm,
            "head_circumference_cm": head_circumference_cm,
        }
        composition = self.composition(person, measurement)
        if composition is not None:
            event.update(asdict(composition))
        self._store_measurement(person.id, measurement, event)

    def latest_weighing(self) -> Measurement | None:
        """The scale's newest stored measurement of anyone, unassigned included."""
        stored = [
            m
            for items in self.history.values()
            for m in items
            if m.source == SOURCE_SCALE
        ]
        return max(stored, key=lambda m: m.timestamp, default=None)

    def delete_measurements(self, key: str, ids: set[str]) -> None:
        self.history[key] = [m for m in self.history.get(key, []) if m.id not in ids]
        self._save()
        async_dispatcher_send(self.hass, signal_update(self.entry_id))

    def measurements(self, key: str) -> list[Measurement]:
        """Newest first."""
        return sorted(self.history.get(key, []), key=lambda m: m.timestamp, reverse=True)

    def _height(self, person: Person, measurement: Measurement) -> float:
        """The height measured last by then, else the one from the settings."""
        if measurement.height_cm is not None:
            return measurement.height_cm
        if person.id not in self._heights:
            self._heights[person.id] = [
                (m.timestamp, m.height_cm)
                for m in self.history.get(person.id, [])
                if m.height_cm is not None
            ]
        for timestamp, height in reversed(self._heights[person.id]):
            if timestamp <= measurement.timestamp:
                return height
        return person.height_cm

    def composition(
        self, person: Person | Baby, measurement: Measurement
    ) -> BodyComposition | None:
        """None for babies (the formulas are for adults) and without a weight."""
        if not isinstance(person, Person) or measurement.weight_kg is None:
            return None
        return compute(
            measurement.weight_kg,
            self._height(person, measurement),
            person.age(dt_util.as_local(measurement.timestamp).date()),
            person.sex,
            measurement.impedance_ohm,
        )

    def latest(
        self, person: Person | Baby, needs: str | None = None
    ) -> PersonResult | None:
        """The person's newest measurement; with needs (a field of
        Measurement) the newest one that has that value."""
        for measurement in self.measurements(person.id):
            # 0 is no value either: a scale may send it for "not measured".
            if needs is None or (getattr(measurement, needs) or 0) > 0:
                return PersonResult(
                    measurement, self.composition(person, measurement)
                )
        return None

    def _data(self) -> dict[str, Any]:
        return {
            "history": {
                key: [m.as_dict() for m in items] for key, items in self.history.items()
            },
            "last_weighing": (
                self._last_weighing.as_dict() if self._last_weighing else None
            ),
        }

    def _save(self) -> None:
        """Call after every change of the history."""
        self._heights.clear()
        self._store.async_delay_save(self._data, 1)

    async def async_flush(self) -> None:
        """Write now: a reload (e.g. after adding a person) reads the store
        before a delayed save would have written it."""
        await self._store.async_save(self._data())
