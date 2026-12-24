"""Assignment, learned reference weight, birthdate parsing, body composition."""

from datetime import date, datetime, timedelta, timezone

from smart_scale_enhanced.body_composition import compute
from smart_scale_enhanced.measurement import (
    Assignment,
    Baby,
    Measurement,
    Person,
    Sex,
    assign_person,
    format_birthdate,
    match_delta,
    parse_birthdate,
    reference_weight,
    same_values,
)

T0 = datetime(2026, 12, 18, 7, 0, tzinfo=timezone.utc)


def person(pid, weight, sex=Sex.MALE, height=180, born=date(1990, 6, 1), start_set_at=None):
    return Person(pid, pid.title(), height, born, sex, weight, start_set_at)


def m(weight, days=0):
    return Measurement(f"id{weight}{days}", T0 + timedelta(days=days), weight)


def refs(persons, history=None):
    history = history or {}
    return {p.id: reference_weight(p, history.get(p.id, [])) for p in persons}


def test_reference_weight_learns_newest_measurement():
    ben = person("ben", 80.0)
    assert reference_weight(ben, []) == 80.0
    assert reference_weight(ben, [m(78.0, 1), m(76.5, 3), m(77.0, 2)]) == 76.5


def test_reference_weight_ignores_measurements_before_new_start_weight():
    ben = person("ben", 70.0, start_set_at=T0 + timedelta(days=5))
    assert reference_weight(ben, [m(80.0, 1)]) == 70.0
    assert reference_weight(ben, [m(80.0, 1), m(71.0, 6)]) == 71.0


def test_assign_nearest_within_tolerance():
    persons = [person("anna", 62.0, Sex.FEMALE), person("ben", 80.0)]
    r = assign_person(persons, refs(persons), 79.1, 3.0)
    assert r.result is Assignment.MATCHED and r.person.id == "ben"


def test_assign_uses_learned_weight():
    persons = [person("anna", 62.0, Sex.FEMALE), person("ben", 80.0)]
    r = assign_person(persons, refs(persons, {"ben": [m(74.5, 1)]}), 73.0, 3.0)
    assert r.person.id == "ben"


def test_assign_no_match_ambiguous_no_persons():
    persons = [person("anna", 62.0, Sex.FEMALE), person("ben", 80.0)]
    assert assign_person(persons, refs(persons), 70.5, 3.0).result is Assignment.NO_MATCH
    assert assign_person([], {}, 70.5, 3.0).result is Assignment.NO_PERSONS
    close = [person("anna", 70.0, Sex.FEMALE), person("ben", 71.0)]
    r = assign_person(close, refs(close), 70.5, 3.0)
    assert r.result is Assignment.AMBIGUOUS and sorted(r.candidates) == ["Anna", "Ben"]


def test_measurement_roundtrip():
    x = Measurement("a", T0, 77.95, 666.7, 71)
    assert Measurement.from_dict(x.as_dict()) == x


def test_person_from_options_dict():
    p = Person.from_dict({"id": "x", "name": "Ben", "height_cm": 180.0,
                          "birthdate": "1990-06-01", "sex": "male", "start_weight_kg": 80,
                          "start_set_at": T0.isoformat()})
    assert p.sex is Sex.MALE and p.birthdate == date(1990, 6, 1) and p.start_set_at == T0


def test_age():
    p = person("ben", 80, born=date(1990, 12, 19))
    assert p.age(date(2026, 12, 18)) == 35
    assert p.age(date(2026, 12, 19)) == 36


def test_parse_birthdate():
    today = date(2026, 12, 18)
    assert parse_birthdate("01.06.1990", today) == date(1990, 6, 1)
    assert parse_birthdate(" 1.6.1990 ", today) == date(1990, 6, 1)
    assert parse_birthdate("1990-06-01", today) == date(1990, 6, 1)
    for bad in ("31.02.1990", "1990", "01.06.90x", "", "19.12.2026", "01.01.1899"):
        assert parse_birthdate(bad, today) is None, bad
    assert format_birthdate("1990-06-01") == "01.06.1990"


def test_composition_male_reference():
    """Hand-computed with the bodymiscale (Zepp Life) formulas."""
    c = compute(77.95, 180, 36, Sex.MALE, 666.7)
    assert c.lean_body_mass_kg == 60.03
    assert c.body_fat_pct == 24.0
    assert c.bmi == 24.1
    assert c.bmr == round(877.8 + 77.95 * 14.916 - 180 * 0.726 - 36 * 8.976)
    assert 50 < c.water_pct < 56
    assert 2 < c.bone_mass_kg < 4
    assert abs(c.muscle_mass_kg - (77.95 * (1 - c.body_fat_pct / 100) - c.bone_mass_kg)) < 0.1


def test_composition_without_impedance_only_weight_based():
    c = compute(62.0, 168, 30, Sex.FEMALE, None)
    assert c.bmi == 22.0
    assert c.body_fat_pct is None and c.muscle_mass_kg is None


def test_composition_female_in_plausible_range():
    c = compute(62.0, 168, 30, Sex.FEMALE, 550.0)
    assert 20 < c.body_fat_pct < 40
    assert 45 < c.water_pct < 60


def test_same_values():
    def v(weight=76.4, impedance=623.2, heart_rate=53, minutes=0):
        return Measurement("x", T0 + timedelta(minutes=minutes), weight, impedance, heart_rate)

    assert same_values(v(), v(minutes=30))
    assert same_values(v(weight=76.4), v(weight=76.401))
    assert not same_values(v(weight=76.4), v(weight=76.45))
    assert not same_values(v(impedance=623.2), v(impedance=623.3))
    assert not same_values(v(heart_rate=53), v(heart_rate=54))
    assert same_values(v(impedance=None, heart_rate=None), v(impedance=None, heart_rate=None))
    assert not same_values(v(impedance=None), v())
    assert not same_values(v(), v(heart_rate=None))


DAD, MOM = person("dad", 78.0), person("mom", 62.0)


def baby(bid="mia", weight=6.3, low=2.0, high=15.0, tolerance=1.0, carriers=()):
    return Baby(bid, bid.title(), weight, low, high, tolerance, list(carriers))


def delta(alone, together, *babies):
    people = [DAD, MOM]
    references = {p.id: p.start_weight_kg for p in (*people, *babies)}
    return match_delta(alone, together, people, list(babies), references, 3.0)


def test_delta_matches_baby_and_carrier():
    match = delta(78.0, 84.35, baby())
    assert (match.weight_kg, match.carrier.id, match.baby.id) == (6.35, "dad", "mia")


def test_delta_limits():
    assert delta(78.0, 85.3, baby()) is not None  # exactly the tolerance
    assert delta(78.0, 85.35, baby()) is None
    assert delta(78.0, 84.35, baby(high=6.3)) is None
    assert delta(78.0, 84.35, baby(low=6.4)) is None
    assert delta(70.0, 76.35, baby()) is None  # nobody weighs 70 kg alone
    assert delta(78.0, 84.35, baby(carriers=["mom"])) is None
    assert delta(62.0, 68.35, baby(carriers=["mom"])).carrier.id == "mom"


def test_delta_twins():
    twins = baby("mia", 6.0), baby("tom", 6.8)
    assert delta(78.0, 84.1, *twins).baby.id == "mia"
    assert delta(78.0, 84.7, *twins).baby.id == "tom"
    match = delta(78.0, 84.4, *twins)
    assert match.baby is None and sorted(match.candidates) == ["Mia", "Tom"]


def test_measurement_stored_before_manual_ones_existed():
    old = Measurement.from_dict(
        {"id": "a", "timestamp": T0.isoformat(), "weight_kg": 78, "impedance_ohm": None,
         "heart_rate": None}
    )
    assert old == Measurement("a", T0, 78.0)
    assert (old.source, old.height_cm, old.head_circumference_cm) == ("scale", None, None)


def test_manual_measurement_round_trip_and_reference():
    manual = Measurement("b", T0 + timedelta(days=1), None, height_cm=53.5, source="manual")
    assert Measurement.from_dict(manual.as_dict()) == manual
    assert not same_values(manual, manual)
    # Without a weight it does not change the reference; with one it does.
    assert reference_weight(DAD, [m(77.0), manual]) == 77.0
    assert reference_weight(DAD, [manual]) == 78.0
    manual.weight_kg = 76.0
    assert reference_weight(DAD, [m(77.0), manual]) == 76.0
