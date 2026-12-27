"""Measurements, persons and assignment (no Home Assistant imports)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any

# Two persons this close to each other's distance: ask instead of guessing.
AMBIGUOUS_MARGIN_KG = 0.5
# The same for two babies (twins).
BABY_AMBIGUOUS_MARGIN_KG = 0.2


SOURCE_SCALE = "scale"
SOURCE_MANUAL = "manual"


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


@dataclass
class Measurement:
    """One complete weighing, or values entered by hand."""

    id: str
    timestamp: datetime
    # Always set for the scale's weighings, optional for manual ones.
    weight_kg: float | None
    impedance_ohm: float | None = None
    heart_rate: int | None = None
    height_cm: float | None = None
    head_circumference_cm: float | None = None
    source: str = SOURCE_SCALE

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "timestamp": self.timestamp.isoformat(),
            "weight_kg": self.weight_kg,
            "impedance_ohm": self.impedance_ohm,
            "heart_rate": self.heart_rate,
            "height_cm": self.height_cm,
            "head_circumference_cm": self.head_circumference_cm,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Measurement:
        return cls(
            id=data["id"],
            timestamp=datetime.fromisoformat(data["timestamp"]),
            weight_kg=_optional_float(data["weight_kg"]),
            impedance_ohm=data.get("impedance_ohm"),
            heart_rate=data.get("heart_rate"),
            height_cm=_optional_float(data.get("height_cm")),
            head_circumference_cm=_optional_float(data.get("head_circumference_cm")),
            source=data.get("source", SOURCE_SCALE),
        )


def same_weight(a_kg: float, b_kg: float) -> bool:
    return abs(a_kg - b_kg) < 0.005


def same_values(a: Measurement, b: Measurement) -> bool:
    """Weight, impedance and heart rate equal (None equals None only)."""
    if a.weight_kg is None or b.weight_kg is None:
        return False
    if not same_weight(a.weight_kg, b.weight_kg):
        return False
    if (a.impedance_ohm is None) != (b.impedance_ohm is None):
        return False
    if (
        a.impedance_ohm is not None
        and b.impedance_ohm is not None
        and abs(a.impedance_ohm - b.impedance_ohm) >= 0.05
    ):
        return False
    return a.heart_rate == b.heart_rate


class Sex(StrEnum):
    MALE = "male"
    FEMALE = "female"


@dataclass
class Person:
    """A person as stored in the config entry options."""

    id: str
    name: str
    height_cm: float
    birthdate: date
    sex: Sex
    start_weight_kg: float
    # When the start weight was last set; measurements before it are not
    # used to learn the person's current weight.
    start_set_at: datetime | None = None
    # Ignore this person's weighings without impedance.
    require_impedance: bool = False

    def age(self, on: date) -> int:
        before_birthday = (on.month, on.day) < (self.birthdate.month, self.birthdate.day)
        return on.year - self.birthdate.year - before_birthday

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Person:
        start_set_at = data.get("start_set_at")
        return cls(
            id=data["id"],
            name=data["name"],
            height_cm=float(data["height_cm"]),
            birthdate=date.fromisoformat(data["birthdate"]),
            sex=Sex(data["sex"]),
            start_weight_kg=float(data["start_weight_kg"]),
            start_set_at=datetime.fromisoformat(start_set_at) if start_set_at else None,
            require_impedance=bool(data.get("require_impedance", False)),
        )


@dataclass
class Baby:
    """Someone weighed as a difference, as stored in the config entry options."""

    id: str
    name: str
    start_weight_kg: float
    min_weight_kg: float
    max_weight_kg: float
    # Maximum difference to the baby's last weight.
    tolerance_kg: float
    # Ids of the persons who carry the baby; empty: anyone.
    carriers: list[str] = field(default_factory=list)
    start_set_at: datetime | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Baby:
        start_set_at = data.get("start_set_at")
        return cls(
            id=data["id"],
            name=data["name"],
            start_weight_kg=float(data["start_weight_kg"]),
            min_weight_kg=float(data["min_weight_kg"]),
            max_weight_kg=float(data["max_weight_kg"]),
            tolerance_kg=float(data["tolerance_kg"]),
            carriers=list(data.get("carriers", [])),
            start_set_at=datetime.fromisoformat(start_set_at) if start_set_at else None,
        )


def reference_weight(person: Person | Baby, history: list[Measurement]) -> float:
    """The weight a new measurement is compared with: the newest weight,
    from the scale or entered by hand, since the start weight was set, else the
    start weight."""
    usable = [
        (m.timestamp, m.weight_kg)
        for m in history
        if m.weight_kg is not None
        and (person.start_set_at is None or m.timestamp >= person.start_set_at)
    ]
    if not usable:
        return person.start_weight_kg
    return max(usable, key=lambda item: item[0])[1]


def parse_birthdate(text: str, today: date) -> date | None:
    """Parse a typed date of birth: 1.6.1990, 01.06.1990 or 1990-06-01."""
    text = text.strip()
    try:
        if "." in text:
            day, month, year = (int(part) for part in text.split("."))
            born = date(year, month, day)
        else:
            born = date.fromisoformat(text)
    except ValueError:
        return None
    if born.year < 1900 or born > today:
        return None
    return born


def format_birthdate(iso: str) -> str:
    """ISO date as stored -> 01.06.1990 for the form."""
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


class Assignment(StrEnum):
    MATCHED = "matched"
    NO_PERSONS = "no_persons"
    NO_MATCH = "no_match"
    AMBIGUOUS = "ambiguous"
    DELTA = "delta"  # a baby, from two weighings
    MANUAL = "manual"  # entered by hand


@dataclass
class AssignmentResult:
    result: Assignment
    person: Person | None = None
    candidates: list[str] = field(default_factory=list)


def assign_person(
    persons: list[Person],
    reference_weights: dict[str, float],
    weight_kg: float,
    tolerance_kg: float,
) -> AssignmentResult:
    """Pick the person whose reference weight is nearest, within the tolerance.

    Two persons about equally near give AMBIGUOUS rather than a guess.
    """
    if not persons:
        return AssignmentResult(Assignment.NO_PERSONS)

    within = sorted(
        (
            (abs(reference_weights[p.id] - weight_kg), p)
            for p in persons
            if abs(reference_weights[p.id] - weight_kg) <= tolerance_kg
        ),
        key=lambda item: item[0],
    )
    if not within:
        return AssignmentResult(Assignment.NO_MATCH)
    if len(within) > 1 and within[1][0] - within[0][0] < AMBIGUOUS_MARGIN_KG:
        return AssignmentResult(
            Assignment.AMBIGUOUS, candidates=[p.name for _, p in within]
        )
    return AssignmentResult(Assignment.MATCHED, within[0][1])


@dataclass
class DeltaMatch:
    """Two weighings whose difference is a baby."""

    weight_kg: float
    carrier: Person
    # None: several babies fit about equally well (candidates).
    baby: Baby | None
    candidates: list[str] = field(default_factory=list)


def match_delta(
    alone_kg: float,
    together_kg: float,
    persons: list[Person],
    babies: list[Baby],
    reference_weights: dict[str, float],
    tolerance_kg: float,
) -> DeltaMatch | None:
    """The baby that together_kg - alone_kg weighs, if the lighter weighing
    fits a person who carries it and the difference fits the baby."""
    delta = round(together_kg - alone_kg, 2)
    fits: list[tuple[float, Baby, Person]] = []
    for baby in babies:
        distance = round(abs(reference_weights[baby.id] - delta), 3)
        if (
            not baby.min_weight_kg <= delta <= baby.max_weight_kg
            or distance > baby.tolerance_kg
        ):
            continue
        carriers = [
            (abs(reference_weights[p.id] - alone_kg), p)
            for p in persons
            if (not baby.carriers or p.id in baby.carriers)
            and round(abs(reference_weights[p.id] - alone_kg), 3) <= tolerance_kg
        ]
        if carriers:
            fits.append((distance, baby, min(carriers, key=lambda item: item[0])[1]))
    if not fits:
        return None
    fits.sort(key=lambda item: item[0])
    distance, baby, carrier = fits[0]
    if len(fits) > 1 and fits[1][0] - distance < BABY_AMBIGUOUS_MARGIN_KG:
        return DeltaMatch(delta, carrier, None, [b.name for _, b, _ in fits])
    return DeltaMatch(delta, carrier, baby)
