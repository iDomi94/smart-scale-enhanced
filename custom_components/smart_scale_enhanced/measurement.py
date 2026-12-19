"""Measurements, persons and assignment (no Home Assistant imports)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any

# Two persons this close to each other's distance: ask instead of guessing.
AMBIGUOUS_MARGIN_KG = 0.5


@dataclass
class Measurement:
    """One complete weighing."""

    id: str
    timestamp: datetime
    weight_kg: float
    impedance_ohm: float | None = None
    heart_rate: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "timestamp": self.timestamp.isoformat(),
            "weight_kg": self.weight_kg,
            "impedance_ohm": self.impedance_ohm,
            "heart_rate": self.heart_rate,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Measurement:
        return cls(
            id=data["id"],
            timestamp=datetime.fromisoformat(data["timestamp"]),
            weight_kg=float(data["weight_kg"]),
            impedance_ohm=data.get("impedance_ohm"),
            heart_rate=data.get("heart_rate"),
        )


def same_values(a: Measurement, b: Measurement) -> bool:
    """Weight, impedance and heart rate equal (None equals None only)."""
    if abs(a.weight_kg - b.weight_kg) >= 0.005:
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


def reference_weight(person: Person, history: list[Measurement]) -> float:
    """The weight a new measurement is compared with: the newest measurement
    since the start weight was set, else the start weight."""
    usable = [
        m
        for m in history
        if person.start_set_at is None or m.timestamp >= person.start_set_at
    ]
    if not usable:
        return person.start_weight_kg
    return max(usable, key=lambda m: m.timestamp).weight_kg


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
