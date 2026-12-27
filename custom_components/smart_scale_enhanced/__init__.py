"""Smart Scale Enhanced: persons, measurement history and body composition
for the sensors of a smart scale."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.typing import ConfigType

from .const import CONF_BABIES, CONF_PERSONS, DOMAIN
from .coordinator import ScaleCoordinator
from .entity import person_device_identifier, scale_device
from .services import async_setup_services

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SENSOR, Platform.TODO]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type ScaleConfigEntry = ConfigEntry[ScaleCoordinator]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ScaleConfigEntry) -> bool:
    coordinator = ScaleCoordinator(hass, entry)
    await coordinator.async_load()
    entry.runtime_data = coordinator
    _remove_stale_person_devices(hass, entry)
    # The devices of the persons refer to it, so it has to exist first.
    coordinator.scale_device_id = (
        dr.async_get(hass)
        .async_get_or_create(
            config_entry_id=entry.entry_id,
            **scale_device(entry.entry_id, entry.title),
        )
        .id
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_start()
    entry.async_on_unload(coordinator.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ScaleConfigEntry) -> bool:
    await entry.runtime_data.async_flush()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_options_updated(hass: HomeAssistant, entry: ScaleConfigEntry) -> None:
    """Persons or settings changed: rebuild the entities."""
    await hass.config_entries.async_reload(entry.entry_id)


def _remove_stale_person_devices(hass: HomeAssistant, entry: ScaleConfigEntry) -> None:
    """Remove the devices of persons that were deleted in the options."""
    wanted = {
        person_device_identifier(entry.entry_id, p["id"])
        for key in (CONF_PERSONS, CONF_BABIES)
        for p in entry.options.get(key, [])
    }
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        person_ids = {i for i in device.identifiers if i[0] == DOMAIN}
        if person_ids and not person_ids & wanted and not any(
            i[1] == entry.entry_id for i in person_ids
        ):
            registry.async_remove_device(device.id)
