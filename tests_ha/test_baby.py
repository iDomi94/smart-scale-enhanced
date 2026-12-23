"""Babies: weighed as the difference of two weighings."""

from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr

from .test_integration import DOMAIN, IMPEDANCE, PERSONS, WEIGHT, items, scale_states

MIA = {"id": "mia", "name": "Mia", "start_weight_kg": 6.3, "min_weight_kg": 2.0,
       "max_weight_kg": 15.0, "tolerance_kg": 1.0, "carriers": []}
BEN_LIST = "todo.ben_measurements"
MIA_LIST = "todo.mia_measurements"
UNASSIGNED_LIST = "todo.bad_unassigned_measurements"
BUTTON = "button.bad_weigh_baby"


async def setup(hass: HomeAssistant, babies=(MIA,), persons=PERSONS, **options):
    scale_states(hass)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=WEIGHT, title="Bad",
        data={"weight_entity": WEIGHT, "impedance_entity": IMPEDANCE},
        options={"persons": persons, "babies": list(babies), "tolerance_kg": 3.0, **options},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def weigh(hass: HomeAssistant, freezer):
    async def _weigh(kg: float, impedance: float | None = None, after: int = 60) -> None:
        freezer.tick(timedelta(seconds=after - 4))
        if impedance is not None:
            hass.states.async_set(IMPEDANCE, str(impedance))
        hass.states.async_set(WEIGHT, str(kg), {"unit_of_measurement": "kg", "device_class": "weight"})
        await hass.async_block_till_done()
        freezer.tick(timedelta(seconds=4))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    return _weigh


async def weights(hass: HomeAssistant, entity_id: str) -> list[str]:
    return [i["summary"] for i in await items(hass, entity_id)]


async def press(hass: HomeAssistant) -> None:
    await hass.services.async_call("button", "press", {"entity_id": BUTTON}, blocking=True)


@pytest.mark.parametrize("order", [(78.0, 84.35), (84.35, 78.0)])
@pytest.mark.parametrize("require_impedance", [True, False])
async def test_only_the_baby_is_stored(hass, weigh, order, require_impedance) -> None:
    persons = [{**p, "require_impedance": require_impedance} for p in PERSONS]
    await setup(hass, persons=persons)
    events = async_capture_events(hass, f"{DOMAIN}_measurement")
    for kg in order:
        await weigh(kg)

    assert await weights(hass, MIA_LIST) == ["6.35 kg"]
    assert await weights(hass, BEN_LIST) == []
    assert await weights(hass, UNASSIGNED_LIST) == []
    assert hass.states.get("sensor.mia_weight").state == "6.35"
    assert hass.states.get("sensor.ben_weight").state == "unknown"
    assert hass.states.get("sensor.mia_bmi") is None
    data = events[-1].data
    assert (data["assignment"], data["person"], data["weight"]) == ("delta", "Mia", 6.35)
    assert (data["carrier"], data["weight_alone"], data["weight_together"]) == ("Ben", 78.0, 84.35)


async def test_with_impedance_and_earlier_measurement_is_kept(hass, weigh) -> None:
    """The scale may measure impedance although the baby is weighed."""
    await setup(hass)
    await weigh(77.2, impedance=650.0)
    await weigh(78.0, impedance=640.0, after=600)
    assert hass.states.get("sensor.ben_weight").state == "78.0"
    await weigh(84.35, impedance=630.0)
    assert await weights(hass, BEN_LIST) == ["77.20 kg"]
    assert hass.states.get("sensor.ben_weight").state == "77.2"
    assert await weights(hass, MIA_LIST) == ["6.35 kg"]


async def test_newborn_within_the_persons_tolerance(hass, weigh) -> None:
    await setup(hass, babies=[{**MIA, "start_weight_kg": 2.8}])
    await weigh(80.8)  # Ben and Mia, at first taken for Ben
    assert await weights(hass, BEN_LIST) == ["80.80 kg"]
    await weigh(78.0)
    assert await weights(hass, BEN_LIST) == []
    assert await weights(hass, MIA_LIST) == ["2.80 kg"]


async def test_baby_wins_over_another_person(hass, weigh) -> None:
    await setup(hass, babies=[{**MIA, "start_weight_kg": 14.5}])
    await weigh(62.0)
    await weigh(77.0)  # would fit Ben too
    assert await weights(hass, MIA_LIST) == ["15.00 kg"]
    assert await weights(hass, BEN_LIST) == []


async def test_window(hass, weigh) -> None:
    await setup(hass, delta_window_min=2.0)
    await weigh(78.0)
    await weigh(84.35, after=130)
    assert await weights(hass, MIA_LIST) == []
    assert await weights(hass, BEN_LIST) == ["78.00 kg"]
    assert await weights(hass, UNASSIGNED_LIST) == ["84.35 kg"]


async def test_repeats_are_ignored_also_after_reload(hass, weigh) -> None:
    entry = await setup(hass)
    await weigh(78.0)
    await weigh(78.0, after=30)
    await weigh(84.35)
    await weigh(84.35, after=30)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await weigh(84.35, after=30)
    assert await weights(hass, MIA_LIST) == ["6.35 kg"]
    assert await weights(hass, UNASSIGNED_LIST) == []


@pytest.mark.parametrize("order", [(78.0, 84.0, 85.0), (84.0, 85.0, 78.0)])
async def test_twins_share_the_weighing_alone(hass, weigh, order) -> None:
    twins = [{**MIA, "start_weight_kg": 6.0},
             {**MIA, "id": "tom", "name": "Tom", "start_weight_kg": 7.0}]
    await setup(hass, babies=twins)
    for kg in order:
        await weigh(kg)
    assert await weights(hass, MIA_LIST) == ["6.00 kg"]
    assert await weights(hass, "todo.tom_measurements") == ["7.00 kg"]
    assert await weights(hass, BEN_LIST) == []
    assert await weights(hass, UNASSIGNED_LIST) == []


async def test_ambiguous_twins_are_unassigned(hass, weigh) -> None:
    await setup(hass, babies=[MIA, {**MIA, "id": "tom", "name": "Tom"}])
    events = async_capture_events(hass, f"{DOMAIN}_measurement")
    await weigh(78.0)
    await weigh(84.35)
    assert await weights(hass, UNASSIGNED_LIST) == ["6.35 kg"]
    assert events[-1].data["assignment"] == "ambiguous"
    assert events[-1].data["candidates"] == ["Mia", "Tom"]


async def test_button(hass, weigh) -> None:
    entry = await setup(hass, baby_button=True)
    events = async_capture_events(hass, f"{DOMAIN}_measurement")
    await press(hass)
    await weigh(78.0)
    assert events == [] and await weights(hass, BEN_LIST) == []
    await weigh(84.35)
    assert [e.data["person"] for e in events] == ["Mia"]
    # Done: the next weighing counts normally again.
    await weigh(77.5)
    assert await weights(hass, BEN_LIST) == ["77.50 kg"]

    # Pressed, but nothing follows in time: discarded, then normal again.
    await press(hass)
    await weigh(77.0)
    assert await weights(hass, BEN_LIST) == ["77.50 kg"]
    await weigh(77.1, after=300)
    assert await weights(hass, BEN_LIST) == ["77.10 kg", "77.50 kg"]

    # Switched off: the entity is gone.
    hass.config_entries.async_update_entry(entry, options={**entry.options, "baby_button": False})
    await hass.async_block_till_done()
    assert hass.states.get(BUTTON) is None


async def test_options_flow(hass) -> None:
    entry = await setup(hass, babies=[])
    flow = hass.config_entries.options

    async def step(name):
        result = await flow.async_init(entry.entry_id)
        return await flow.async_configure(result["flow_id"], {"next_step_id": name})

    form = {"name": "Mia", "start_weight_kg": 6.3, "min_weight_kg": 2, "max_weight_kg": 15,
            "tolerance_kg": 1}
    result = await step("add_baby")
    for change, errors in (
        ({"name": "Ben"}, {"name": "name_exists"}),
        ({"max_weight_kg": 2}, {"max_weight_kg": "invalid_range"}),
        ({"start_weight_kg": 16}, {"start_weight_kg": "start_outside_range"}),
    ):
        result = await flow.async_configure(result["flow_id"], {**form, **change})
        assert result["errors"] == errors
    result = await flow.async_configure(result["flow_id"], {**form, "carriers": ["ben", "anna"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    baby = entry.options["babies"][0]
    assert baby["carriers"] == ["ben", "anna"] and baby["start_set_at"]
    assert hass.states.get("sensor.mia_weight") is not None
    assert hass.states.get(BUTTON) is None

    result = await step("settings")
    await flow.async_configure(result["flow_id"], {
        "tolerance_kg": 3, "impedance_entity": IMPEDANCE, "delta_window_min": 5, "baby_button": True})
    await hass.async_block_till_done()
    assert entry.options["delta_window_min"] == 5
    assert hass.states.get(BUTTON) is not None

    # Removing a person removes them as carrier.
    result = await step("remove_person")
    await flow.async_configure(result["flow_id"], {"person": "anna"})
    await hass.async_block_till_done()
    assert entry.options["babies"][0]["carriers"] == ["ben"]

    # Edit; carriers can be cleared.
    result = await step("select_person")
    result = await flow.async_configure(result["flow_id"], {"person": baby["id"]})
    assert result["step_id"] == "edit_baby"
    await flow.async_configure(result["flow_id"], {**form, "start_weight_kg": 7})
    await hass.async_block_till_done()
    assert entry.options["babies"][0]["carriers"] == []
    assert entry.options["babies"][0]["start_weight_kg"] == 7

    result = await step("remove_person")
    await flow.async_configure(result["flow_id"], {"person": baby["id"]})
    await hass.async_block_till_done()
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert sorted(d.name for d in devices) == ["Bad", "Ben"]
