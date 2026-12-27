"""Devices of the scale and the persons."""

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component

from .test_integration import DOMAIN, setup_entry


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("sensor.ben_weight", "sensor.ben_kilos"),
        ("todo.ben_measurements", "todo.ben_list"),
    ],
)
async def test_renamed_entity_keeps_its_state(
    hass: HomeAssistant, hass_ws_client, caplog, old, new
) -> None:
    await async_setup_component(hass, "config", {})
    await setup_entry(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "config/entity_registry/update", "entity_id": old, "new_entity_id": new}
    )
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()

    assert hass.states.get(old) is None
    assert hass.states.get(new) is not None
    assert "Error adding entity" not in caplog.text


async def test_persons_are_linked_to_the_scale(hass: HomeAssistant, caplog) -> None:
    entry = await setup_entry(hass)
    devices, entities = dr.async_get(hass), er.async_get(hass)
    scale = devices.async_get(
        entities.async_get("todo.bad_unassigned_measurements").device_id
    )
    assert (DOMAIN, entry.entry_id) in scale.identifiers
    ben = devices.async_get(entities.async_get("sensor.ben_weight").device_id)
    assert ben.via_device_id == scale.id

    await hass.services.async_call(
        DOMAIN, "add_measurement", {"device_id": ben.id, "height_cm": 180}, blocking=True
    )
    assert "deprecated" not in caplog.text
