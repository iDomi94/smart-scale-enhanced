"""End to end against Home Assistant core: scale sensors -> persons, lists."""

from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr

DOMAIN = "smart_scale_enhanced"
WEIGHT = "sensor.smart_scale_c20_weight"
IMPEDANCE = "sensor.smart_scale_c20_impedance"
HEART_RATE = "sensor.smart_scale_c20_heart_rate"
PERSONS = [
    {"id": "ben", "name": "Ben", "height_cm": 180.0, "birthdate": "1990-06-01",
     "sex": "male", "start_weight_kg": 78.0},
    {"id": "anna", "name": "Anna", "height_cm": 168.0, "birthdate": "1994-02-10",
     "sex": "female", "start_weight_kg": 62.0},
]


def scale_states(hass: HomeAssistant) -> None:
    """The scale's sensors as they are before the first weighing."""
    hass.states.async_set(WEIGHT, "70.0", {"unit_of_measurement": "kg", "device_class": "weight"})
    hass.states.async_set(IMPEDANCE, "500.0", {"unit_of_measurement": "Ω"})
    hass.states.async_set(HEART_RATE, "60", {"unit_of_measurement": "bpm"})


async def setup_entry(hass: HomeAssistant, persons=PERSONS, **data) -> MockConfigEntry:
    scale_states(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=WEIGHT,
        title="Bad",
        data={"weight_entity": WEIGHT, "impedance_entity": IMPEDANCE,
              "heart_rate_entity": HEART_RATE, **data},
        options={"persons": persons, "tolerance_kg": 3.0},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


@pytest.fixture(autouse=True)
def clock(freezer):
    """Real time passes between weighings (last_reported uses the clock)."""
    global _freezer
    _freezer = freezer
    yield freezer


async def weigh(hass: HomeAssistant, kg: float, impedance: float | None = None,
                heart_rate: int | None = None) -> None:
    """Sensor updates as the eufylife_ble fork writes them for one weighing,
    a few minutes after the previous one."""
    _freezer.tick(timedelta(minutes=5))
    hass.states.async_set(WEIGHT, str(kg), {"unit_of_measurement": "kg", "device_class": "weight"})
    if impedance is not None:
        hass.states.async_set(IMPEDANCE, str(impedance), {"unit_of_measurement": "Ω"})
        hass.states.async_set(WEIGHT, str(kg), {"unit_of_measurement": "kg", "device_class": "weight"})
    if heart_rate is not None:
        hass.states.async_set(HEART_RATE, str(heart_rate), {"unit_of_measurement": "bpm"})
        hass.states.async_set(WEIGHT, str(kg), {"unit_of_measurement": "kg", "device_class": "weight"})
    await hass.async_block_till_done()
    _freezer.tick(timedelta(seconds=4))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def items(hass: HomeAssistant, entity_id: str) -> list[dict]:
    response = await hass.services.async_call(
        "todo", "get_items", {"entity_id": entity_id}, blocking=True, return_response=True
    )
    return response[entity_id]["items"]


async def test_weighing_assigned_computed_and_listed(hass: HomeAssistant) -> None:
    await setup_entry(hass)
    events = async_capture_events(hass, f"{DOMAIN}_measurement")

    await weigh(hass, 77.95, impedance=666.7, heart_rate=71)

    assert hass.states.get("sensor.ben_weight").state == "77.95"
    assert hass.states.get("sensor.ben_impedance").state == "666.7"
    assert hass.states.get("sensor.ben_heart_rate").state == "71"
    assert float(hass.states.get("sensor.ben_body_fat").state) == pytest.approx(24.0, abs=0.6)
    assert hass.states.get("sensor.ben_bmi").state == "24.1"
    assert hass.states.get("sensor.anna_weight").state == "unknown"

    assert len(events) == 1
    assert events[0].data["person"] == "Ben"
    assert events[0].data["impedance"] == 666.7

    listed = await items(hass, "todo.ben_measurements")
    assert len(listed) == 1
    assert listed[0]["summary"] == "77.95 kg"
    assert "666.7 Ω" in listed[0]["description"]
    assert listed[0]["uid"] == events[0].data["measurement_id"]


async def test_same_weight_again_and_weighing_without_impedance(hass: HomeAssistant) -> None:
    await setup_entry(hass)
    await weigh(hass, 77.95, impedance=666.7)
    # Same weight as before: only a state_reported, no state change.
    await weigh(hass, 77.95)
    listed = await items(hass, "todo.ben_measurements")
    assert len(listed) == 2
    # The second weighing had no fresh impedance; the old one is not reused.
    assert "Ω" not in listed[0]["description"]
    # Impedance-based values stay from the newest measurement that had one.
    assert hass.states.get("sensor.ben_impedance").state == "666.7"


async def test_ignore_weighings_without_impedance_per_person(hass: HomeAssistant) -> None:
    entry = await setup_entry(hass)
    events = async_capture_events(hass, f"{DOMAIN}_measurement")

    # Ben (adult) gets the option in the person dialog; Anna stays without.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "select_person"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"person": "ben"}
    )
    defaults = {str(k): k.default() for k in result["data_schema"].schema if callable(k.default)}
    assert defaults["require_impedance"] is False
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"name": "Ben", "height_cm": 180, "birthdate": "01.06.1990", "sex": "male",
         "start_weight_kg": 78.0, "require_impedance": True},
    )
    await hass.async_block_till_done()
    persons = {p["id"]: p for p in entry.options["persons"]}
    assert persons["ben"]["require_impedance"] is True
    assert "require_impedance" not in persons["anna"]

    await weigh(hass, 77.9)  # Ben with socks: ignored
    assert events == []
    assert await items(hass, "todo.ben_measurements") == []
    assert await items(hass, "todo.bad_unassigned_measurements") == []

    await weigh(hass, 61.8)  # Anna (no impedance measured): kept
    assert [i["summary"] for i in await items(hass, "todo.anna_measurements")] == ["61.80 kg"]

    await weigh(hass, 77.95, impedance=666.7)  # Ben barefoot: kept
    assert [i["summary"] for i in await items(hass, "todo.ben_measurements")] == ["77.95 kg"]
    assert [e.data["person"] for e in events] == ["Anna", "Ben"]


async def test_repeated_reports_of_the_last_weighing_are_ignored(hass: HomeAssistant) -> None:
    """The scale re-advertises its last weighing; the fork writes all three
    sensors again with the same values every 30 s."""
    await setup_entry(hass)
    events = async_capture_events(hass, f"{DOMAIN}_measurement")
    await weigh(hass, 76.4, impedance=623.2, heart_rate=53)
    for _ in range(3):
        await weigh(hass, 76.4, impedance=623.2, heart_rate=53)
    assert len(events) == 1
    assert len(await items(hass, "todo.ben_measurements")) == 1

    # Same weight, other impedance: a real new weighing.
    await weigh(hass, 76.4, impedance=630.0, heart_rate=53)
    assert len(events) == 2
    assert len(await items(hass, "todo.ben_measurements")) == 2


async def test_unassigned_and_second_person(hass: HomeAssistant) -> None:
    await setup_entry(hass)
    await weigh(hass, 61.3, impedance=540.0)
    await weigh(hass, 70.0, impedance=600.0)
    assert hass.states.get("sensor.anna_weight").state == "61.3"
    assert [i["summary"] for i in await items(hass, "todo.bad_unassigned_measurements")] == ["70.00 kg"]


async def test_delete_measurement_updates_sensors(hass: HomeAssistant) -> None:
    await setup_entry(hass)
    await weigh(hass, 77.0, impedance=650.0)
    await weigh(hass, 77.6, impedance=660.0)
    assert hass.states.get("sensor.ben_weight").state == "77.6"

    newest = (await items(hass, "todo.ben_measurements"))[0]
    await hass.services.async_call(
        "todo", "remove_item", {"entity_id": "todo.ben_measurements", "item": newest["uid"]},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert [i["summary"] for i in await items(hass, "todo.ben_measurements")] == ["77.00 kg"]
    assert hass.states.get("sensor.ben_weight").state == "77.0"
    assert hass.states.get("sensor.ben_impedance").state == "650.0"
    assert hass.states.get("todo.ben_measurements").state == "1"


async def test_history_survives_reload(hass: HomeAssistant) -> None:
    entry = await setup_entry(hass)
    await weigh(hass, 77.95, impedance=666.7)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ben_weight").state == "77.95"
    assert len(await items(hass, "todo.ben_measurements")) == 1


async def test_startup_restore_is_not_a_weighing(hass: HomeAssistant) -> None:
    """A sensor appearing (old state None) must not count as a measurement."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=WEIGHT, title="Bad",
        data={"weight_entity": WEIGHT}, options={"persons": PERSONS, "tolerance_kg": 3.0},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(WEIGHT, "77.9", {"unit_of_measurement": "kg"})
    await hass.async_block_till_done()
    _freezer.tick(timedelta(seconds=4))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert await items(hass, "todo.ben_measurements") == []
    # Without impedance sensor: no impedance-based sensors.
    assert hass.states.get("sensor.ben_body_fat") is None
    assert hass.states.get("sensor.ben_bmi") is not None


async def test_config_flow_and_person_options(hass: HomeAssistant) -> None:
    scale_states(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Bad", "weight_entity": WEIGHT, "impedance_entity": IMPEDANCE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["menu_options"] == ["add_person", "settings"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "add_person"}
    )
    carla = {"name": "Carla", "height_cm": 165, "sex": "female", "start_weight_kg": 58.5}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**carla, "birthdate": "31.02.2000"}
    )
    assert result["errors"] == {"birthdate": "invalid_birthdate"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**carla, "birthdate": "31.01.2000"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    person = entry.options["persons"][0]
    assert person["birthdate"] == "2000-01-31" and person["start_set_at"]
    assert hass.states.get("sensor.carla_weight") is not None
    assert hass.states.get("todo.carla_measurements") is not None

    # Edit: new start weight restarts learning.
    first_start = person["start_set_at"]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "select_person"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"person": person["id"]}
    )
    defaults = {str(k): k.default() for k in result["data_schema"].schema if callable(k.default)}
    assert defaults["birthdate"] == "31.01.2000"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**carla, "start_weight_kg": 60.0, "birthdate": "31.01.2000"}
    )
    await hass.async_block_till_done()
    assert entry.options["persons"][0]["start_set_at"] >= first_start
    assert entry.options["persons"][0]["start_weight_kg"] == 60.0

    # Remove: the person's device goes away.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "remove_person"}
    )
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"person": person["id"]}
    )
    await hass.async_block_till_done()
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert [d.name for d in devices] == ["Bad"]
