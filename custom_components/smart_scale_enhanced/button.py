"""Optional button announcing a baby weighing."""

from __future__ import annotations

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ScaleConfigEntry
from .const import CONF_BABY_BUTTON, DOMAIN
from .coordinator import ScaleCoordinator
from .entity import scale_device


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ScaleConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    unique_id = f"{entry.entry_id}_weigh_baby"
    if coordinator.babies and entry.options.get(CONF_BABY_BUTTON, False):
        async_add_entities([WeighBabyButton(entry, coordinator, unique_id)])
        return
    # Switched off again: do not leave an unavailable entity behind.
    registry = er.async_get(hass)
    if entity_id := registry.async_get_entity_id(BUTTON_DOMAIN, DOMAIN, unique_id):
        registry.async_remove(entity_id)


class WeighBabyButton(ButtonEntity):
    """The next weighings are for a baby; nothing is stored for persons."""

    _attr_has_entity_name = True
    _attr_translation_key = "weigh_baby"

    def __init__(
        self, entry: ScaleConfigEntry, coordinator: ScaleCoordinator, unique_id: str
    ) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = unique_id
        self._attr_device_info = scale_device(entry.entry_id, entry.title)

    async def async_press(self) -> None:
        self._coordinator.expect_baby()
