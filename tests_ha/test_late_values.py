"""Impedance and heart rate that come late, or are left from another weighing."""

from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

from homeassistant.core import HomeAssistant

from .test_baby import MIA, MIA_LIST, UNASSIGNED_LIST
from .test_baby import setup as setup_baby
from .test_integration import (
    DOMAIN,
    HEART_RATE,
    IMPEDANCE,
    PERSONS,
    WEIGHT,
    items,
    setup_entry,
)

BEN_LIST = "todo.ben_measurements"
ANNA_LIST = "todo.anna_measurements"


@pytest.fixture
def scale(hass: HomeAssistant, freezer):
    """Write sensors like the fork, `after` seconds after the last packet."""

    async def _packet(kg, impedance=None, heart_rate=None, after=5) -> None:
        for _ in range(after):
            freezer.tick(timedelta(seconds=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
        if impedance is not None:
            hass.states.async_set(IMPEDANCE, str(impedance))
        if heart_rate is not None:
            hass.states.async_set(HEART_RATE, str(heart_rate))
        hass.states.async_set(WEIGHT, str(kg))
        await hass.async_block_till_done()

    async def _done() -> None:
        for _ in range(4):
            freezer.tick(timedelta(seconds=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()

    _packet.done = _done
    return _packet


@pytest.mark.parametrize("require_impedance", [True, False])
async def test_late_values_complete_the_measurement(hass, scale, require_impedance) -> None:
    persons = [{**p, "require_impedance": require_impedance} for p in PERSONS]
    await setup_entry(hass, persons=persons)
    added = async_capture_events(hass, f"{DOMAIN}_measurement")
    updated = async_capture_events(hass, f"{DOMAIN}_measurement_updated")
    await scale(77.95, after=60)
    await scale(77.95, impedance=666.7)
    await scale(77.95, heart_rate=71, after=10)
    await scale(77.95, impedance=666.7, heart_rate=71, after=30)  # polled
    await scale(77.95, impedance=666.7, heart_rate=71, after=60)
    await scale.done()

    listed = await items(hass, BEN_LIST)
    assert len(listed) == 1
    assert "666.7 Ω" in listed[0]["description"] and "71 bpm" in listed[0]["description"]
    assert hass.states.get("sensor.ben_impedance").state == "666.7"
    assert hass.states.get("sensor.ben_heart_rate").state == "71"
    assert len(added) == 1
    assert len(updated) == (1 if require_impedance else 2)
    assert updated[-1].data["measurement_id"] == added[0].data["measurement_id"]
    assert updated[-1].data["heart_rate"] == 71


async def test_values_of_the_person_before_are_not_used(hass, scale) -> None:
    """Anna barefoot, then Ben with socks; the old values are written again."""
    await setup_entry(hass)
    await scale(61.8, impedance=705.5, heart_rate=81, after=60)
    await scale(77.9, after=600)
    await scale(77.9, impedance=705.5)
    await scale(77.9, impedance=705.5, heart_rate=81, after=25)
    await scale(77.9, impedance=705.5, heart_rate=81, after=90)
    await scale.done()
    assert len(await items(hass, ANNA_LIST)) == 1
    listed = await items(hass, BEN_LIST)
    assert len(listed) == 1
    assert "Ω" not in listed[0]["description"] and "bpm" not in listed[0]["description"]


async def test_unassigned_only_once(hass, scale) -> None:
    await setup_entry(hass)
    await scale(95.0, after=60)
    await scale(95.0, impedance=500.0)
    await scale(95.0, impedance=500.0, heart_rate=60, after=20)
    await scale.done()
    assert len(await items(hass, UNASSIGNED_LIST)) == 1


@pytest.mark.parametrize("require_impedance", [True, False])
async def test_baby_only_once_within_five_minutes(hass, scale, require_impedance) -> None:
    persons = [{**p, "require_impedance": require_impedance} for p in PERSONS]
    await setup_baby(hass, babies=[MIA], persons=persons)
    await scale(78.0, impedance=640.0, after=60)
    await scale(78.0, impedance=640.0, after=30)
    await scale(84.35, after=170)
    await scale(84.35, impedance=628.5)
    await scale(84.35, impedance=628.5, after=30)
    await scale(84.35, impedance=628.5, after=60)
    await scale.done()
    assert [i["summary"] for i in await items(hass, MIA_LIST)] == ["6.35 kg"]
    assert await items(hass, BEN_LIST) == []
    assert await items(hass, UNASSIGNED_LIST) == []


async def test_completed_after_reload(hass, scale) -> None:
    entry = await setup_entry(hass)
    await scale(77.95, impedance=666.7, after=60)
    await scale.done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await scale(77.95, heart_rate=71)
    await scale.done()
    listed = await items(hass, BEN_LIST)
    assert len(listed) == 1
    assert "71 bpm" in listed[0]["description"]
