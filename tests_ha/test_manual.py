"""Measurements entered by hand: weight, height, head circumference."""

from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events
import voluptuous as vol

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from .test_baby import BEN_LIST, MIA_LIST, UNASSIGNED_LIST, setup, weigh, weights  # noqa: F401
from .test_integration import DOMAIN, items


def device_id(hass: HomeAssistant, name: str) -> str:
    registry = dr.async_get(hass)
    return next(
        device.id
        for entry in hass.config_entries.async_entries()
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id)
        if device.name == name
    )


async def add(hass: HomeAssistant, name: str, **data) -> None:
    await hass.services.async_call(
        DOMAIN, "add_measurement", {"device_id": device_id(hass, name), **data}, blocking=True
    )
    await hass.async_block_till_done()


def state(hass: HomeAssistant, entity: str) -> str:
    return hass.states.get(f"sensor.{entity}").state


async def test_person_and_baby(hass) -> None:
    # Ben's weighings need an impedance; manual measurements never do.
    await setup(hass, persons=[{"id": "ben", "name": "Ben", "height_cm": 180.0,
                                "birthdate": "1990-06-01", "sex": "male",
                                "start_weight_kg": 78.0, "require_impedance": True}])
    assert state(hass, "ben_height") == state(hass, "mia_head_circumference") == "unknown"
    events = async_capture_events(hass, f"{DOMAIN}_measurement")
    # Far outside the tolerance: stored for Ben all the same.
    await add(hass, "Ben", weight_kg=90, height_cm=181, head_circumference_cm=58)
    await add(hass, "Mia", weight_kg=3.82, height_cm=53.5, head_circumference_cm=36)

    assert [state(hass, f"ben_{k}") for k in ("weight", "height", "head_circumference")] == [
        "90.0", "181.0", "58.0"]
    assert [state(hass, f"mia_{k}") for k in ("weight", "height", "head_circumference")] == [
        "3.82", "53.5", "36.0"]
    ben, mia = (e.data for e in events)
    assert ben["assignment"] == mia["assignment"] == "manual"
    assert (ben["person"], ben["weight"], ben["height_cm"]) == ("Ben", 90, 181)
    assert ben["bmi"] == 27.5 and ben["body_fat_pct"] is None
    assert (mia["person_id"], mia["head_circumference_cm"]) == ("mia", 36)
    assert "bmi" not in mia
    listed = await items(hass, MIA_LIST)
    assert listed[0]["summary"] == "3.82 kg"
    assert listed[0]["description"] == "Height 53.5 cm · Head 36.0 cm · manual"


async def test_only_height_keeps_the_weight(hass, weigh) -> None:  # noqa: F811
    entry = await setup(hass)
    await weigh(78.0, impedance=650.0)
    fat = state(hass, "ben_body_fat")
    await add(hass, "Ben", height_cm=182.0)
    await add(hass, "Mia", height_cm=52.0)
    await add(hass, "Mia", head_circumference_cm=35.0)
    for _ in range(2):
        assert state(hass, "ben_weight") == "78.0"
        assert state(hass, "ben_bmi") == "24.1"  # height at the time of the weighing
        assert state(hass, "ben_body_fat") == fat
        assert state(hass, "ben_height") == "182.0"
        assert state(hass, "mia_weight") == "unknown"
        assert sorted(await weights(hass, MIA_LIST)) == ["52.0 cm", "Head 35.0 cm"]
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    # Deleting works as for weighings.
    newest = (await items(hass, BEN_LIST))[0]
    assert newest["summary"] == "182.0 cm"
    await hass.services.async_call(
        "todo", "remove_item", {"entity_id": BEN_LIST, "item": newest["uid"]}, blocking=True)
    await hass.async_block_till_done()
    assert state(hass, "ben_height") == "unknown"


async def test_backdated(hass, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-12-24 12:00:00+00:00")
    await setup(hass)
    await add(hass, "Mia", weight_kg=4.0, height_cm=54)
    # No time zone: local time.
    await add(hass, "Mia", weight_kg=3.5, height_cm=51, timestamp="2026-12-01 09:30:00")
    await add(hass, "Mia", weight_kg=3.7, timestamp="2026-12-10T09:30:00+00:00")
    assert await weights(hass, MIA_LIST) == ["4.00 kg", "3.70 kg", "3.50 kg"]
    assert (await items(hass, MIA_LIST))[-1]["due"] == "2026-12-01T09:30:00+01:00"
    assert (state(hass, "mia_weight"), state(hass, "mia_height")) == ("4.0", "54.0")
    assert state(hass, "mia_last_measurement") == "2026-12-24T12:00:00+00:00"


async def test_errors(hass) -> None:
    await setup(hass)
    events = async_capture_events(hass, f"{DOMAIN}_measurement")
    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("other", "x")}, name="Other")

    async def fails(key, **data):
        with pytest.raises(ServiceValidationError) as err:
            await hass.services.async_call(DOMAIN, "add_measurement", data, blocking=True)
        assert err.value.translation_key == key
        for language in ("de", "en"):
            texts = await async_get_translations(hass, language, "exceptions", [DOMAIN])
            assert texts[f"component.{DOMAIN}.exceptions.{key}.message"]

    ben = device_id(hass, "Ben")
    await fails("no_value", device_id=ben)
    await fails("unknown_device", device_id="nope", weight_kg=5)
    await fails("unknown_device", device_id=device_id(hass, "Other"), weight_kg=5)
    await fails("not_a_person", device_id=device_id(hass, "Bad"), weight_kg=5)
    await fails("future_timestamp", device_id=ben, weight_kg=5,
                timestamp=(dt_util.now() + timedelta(minutes=5)).isoformat())
    with pytest.raises(vol.Invalid):
        await add(hass, "Ben", height_cm=5)
    assert events == []


async def test_not_loaded(hass) -> None:
    entry = await setup(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError) as err:
        await add(hass, "Ben", weight_kg=78)
    assert err.value.translation_key == "not_loaded"


@pytest.mark.parametrize("old_storage", [False, True])
async def test_repeat_after_manual_is_ignored(hass, weigh, old_storage) -> None:  # noqa: F811
    entry = await setup(hass)
    await weigh(78.0)
    if old_storage:  # written before the last weighing was stored
        entry.runtime_data._last_weighing = None
    await add(hass, "Ben", weight_kg=77.0)
    await weigh(78.0, after=30)
    assert await weights(hass, BEN_LIST) == ["77.00 kg", "78.00 kg"]


async def test_manual_weight_is_the_babys_reference(hass, weigh) -> None:  # noqa: F811
    await setup(hass)  # starts at 6.3 kg, tolerance 1 kg
    await add(hass, "Mia", weight_kg=8.0)
    await weigh(78.0)
    await weigh(86.5)
    assert await weights(hass, MIA_LIST) == ["8.50 kg", "8.00 kg"]
    assert await weights(hass, UNASSIGNED_LIST) == []


async def test_bmi_uses_the_measured_height(hass, weigh) -> None:  # noqa: F811
    await setup(hass)
    await add(hass, "Ben", height_cm=170)
    await weigh(78.0)
    assert state(hass, "ben_bmi") == "27.0"  # 24.1 with the 180 cm from the settings
    await add(hass, "Ben", weight_kg=78.0, height_cm=175)
    assert state(hass, "ben_bmi") == "25.5"


async def test_german_names(hass) -> None:
    hass.config.language = "de"
    await setup(hass)
    for name in ("ben", "mia"):
        for key in ("grosse", "kopfumfang"):
            assert hass.states.get(f"sensor.{name}_{key}") is not None
    size = hass.states.get("sensor.mia_grosse")
    assert size.attributes["friendly_name"] == "Mia Größe"
    assert size.attributes["device_class"] == "distance"
    assert size.attributes["unit_of_measurement"] == "cm"
    await add(hass, "Mia", height_cm=52, head_circumference_cm=35)
    listed = (await items(hass, "todo.mia_messungen"))[0]
    assert listed["summary"] == "52,0 cm · Kopf 35,0 cm"
    assert listed["description"] == "Größe 52,0 cm · Kopf 35,0 cm · manuell"
