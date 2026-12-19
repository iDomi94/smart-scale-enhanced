"""Config and options flow for Smart Scale Enhanced."""

from __future__ import annotations

from typing import Any
import uuid

import voluptuous as vol

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_HEART_RATE_ENTITY,
    CONF_IMPEDANCE_ENTITY,
    CONF_PERSONS,
    CONF_REQUIRE_IMPEDANCE,
    CONF_TOLERANCE,
    CONF_WEIGHT_ENTITY,
    DEFAULT_TOLERANCE_KG,
    DOMAIN,
)
from .measurement import Sex, format_birthdate, parse_birthdate

CONF_PERSON = "person"
CONF_HEIGHT = "height_cm"
CONF_BIRTHDATE = "birthdate"
CONF_SEX = "sex"
CONF_START_WEIGHT = "start_weight_kg"
CONF_START_SET_AT = "start_set_at"


def _sensor(device_class: SensorDeviceClass | None = None) -> EntitySelector:
    config: dict[str, Any] = {"domain": "sensor"}
    if device_class is not None:
        config["device_class"] = device_class
    return EntitySelector(EntitySelectorConfig(**config))


class SmartScaleEnhancedConfigFlow(ConfigFlow, domain=DOMAIN):
    """Pick the scale's sensors."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SmartScaleEnhancedOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_WEIGHT_ENTITY])
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=user_input.pop(CONF_NAME),
                data=user_input,
                options={CONF_PERSONS: [], CONF_TOLERANCE: DEFAULT_TOLERANCE_KG},
            )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default="Smart Scale"): TextSelector(),
                    vol.Required(CONF_WEIGHT_ENTITY): _sensor(SensorDeviceClass.WEIGHT),
                    vol.Optional(CONF_IMPEDANCE_ENTITY): _sensor(),
                    vol.Optional(CONF_HEART_RATE_ENTITY): _sensor(),
                }
            ),
        )


def _number(minimum: float, maximum: float, step: float, unit: str) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=step,
            unit_of_measurement=unit,
            mode=NumberSelectorMode.BOX,
        )
    )


def _person_schema(defaults: dict[str, Any]) -> vol.Schema:
    def default(key: str) -> dict[str, Any]:
        return {"default": defaults[key]} if key in defaults else {}

    return vol.Schema(
        {
            vol.Required(CONF_NAME, **default(CONF_NAME)): TextSelector(),
            vol.Required(CONF_HEIGHT, **default(CONF_HEIGHT)): _number(
                50, 250, 1, "cm"
            ),
            vol.Required(CONF_BIRTHDATE, **default(CONF_BIRTHDATE)): TextSelector(),
            vol.Required(CONF_SEX, **default(CONF_SEX)): SelectSelector(
                SelectSelectorConfig(
                    options=[sex.value for sex in Sex],
                    translation_key=CONF_SEX,
                    mode=SelectSelectorMode.LIST,
                )
            ),
            vol.Required(CONF_START_WEIGHT, **default(CONF_START_WEIGHT)): _number(
                2, 250, 0.1, "kg"
            ),
            vol.Optional(
                CONF_REQUIRE_IMPEDANCE, default=defaults.get(CONF_REQUIRE_IMPEDANCE, False)
            ): BooleanSelector(),
        }
    )


def _validate_person(
    user_input: dict[str, Any], persons: list[dict[str, Any]], own_id: str | None
) -> tuple[dict[str, Any], dict[str, str]]:
    """Check the form; return the person data to store and the errors."""
    errors: dict[str, str] = {}
    if any(
        p[CONF_NAME] == user_input[CONF_NAME] and p["id"] != own_id for p in persons
    ):
        errors[CONF_NAME] = "name_exists"
    born = parse_birthdate(user_input[CONF_BIRTHDATE], dt_util.now().date())
    if born is None:
        errors[CONF_BIRTHDATE] = "invalid_birthdate"
        return user_input, errors
    return {**user_input, CONF_BIRTHDATE: born.isoformat()}, errors


def _form_defaults(person: dict[str, Any]) -> dict[str, Any]:
    """Stored person -> form defaults (date of birth as 01.06.1990)."""
    return {**person, CONF_BIRTHDATE: format_birthdate(person[CONF_BIRTHDATE])}


class SmartScaleEnhancedOptionsFlow(OptionsFlow):
    """Manage the persons and the assignment settings."""

    def __init__(self) -> None:
        self._person_id: str | None = None

    @property
    def _persons(self) -> list[dict[str, Any]]:
        return list(self.config_entry.options.get(CONF_PERSONS, []))

    def _save(
        self, persons: list[dict[str, Any]] | None = None, **changes: Any
    ) -> ConfigFlowResult:
        options = dict(self.config_entry.options)
        if persons is not None:
            options[CONF_PERSONS] = persons
        options.update(changes)
        # Was a global setting in 2026.12.1; it is per person now.
        options.pop(CONF_REQUIRE_IMPEDANCE, None)
        return self.async_create_entry(data=options)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        menu = ["add_person"]
        if self._persons:
            menu += ["select_person", "remove_person"]
        menu.append("settings")
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_add_person(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            person, errors = _validate_person(user_input, self._persons, None)
            if not errors:
                person = {
                    "id": uuid.uuid4().hex,
                    **person,
                    CONF_START_SET_AT: dt_util.utcnow().isoformat(),
                }
                return self._save(self._persons + [person])
        return self.async_show_form(
            step_id="add_person",
            data_schema=_person_schema(user_input or {}),
            errors=errors,
        )

    def _person_choice(self) -> vol.Schema:
        return vol.Schema(
            {
                vol.Required(CONF_PERSON): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            {"value": p["id"], "label": p[CONF_NAME]}
                            for p in self._persons
                        ]
                    )
                )
            }
        )

    async def async_step_select_person(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._person_id = user_input[CONF_PERSON]
            return await self.async_step_edit_person()
        return self.async_show_form(
            step_id="select_person", data_schema=self._person_choice()
        )

    async def async_step_edit_person(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        persons = self._persons
        index = next(i for i, p in enumerate(persons) if p["id"] == self._person_id)
        errors: dict[str, str] = {}
        if user_input is not None:
            person, errors = _validate_person(user_input, persons, self._person_id)
            if not errors:
                old = persons[index]
                updated = {**old, **person}
                if float(person[CONF_START_WEIGHT]) != float(old[CONF_START_WEIGHT]):
                    # A new start weight restarts learning from there.
                    updated[CONF_START_SET_AT] = dt_util.utcnow().isoformat()
                persons[index] = updated
                return self._save(persons)
        return self.async_show_form(
            step_id="edit_person",
            data_schema=_person_schema(user_input or _form_defaults(persons[index])),
            errors=errors,
            description_placeholders={"name": persons[index][CONF_NAME]},
        )

    async def async_step_remove_person(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self._save(
                [p for p in self._persons if p["id"] != user_input[CONF_PERSON]]
            )
        return self.async_show_form(
            step_id="remove_person", data_schema=self._person_choice()
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            # A cleared optional sensor must override the one from setup.
            return self._save(
                **{
                    CONF_TOLERANCE: user_input[CONF_TOLERANCE],
                    CONF_IMPEDANCE_ENTITY: user_input.get(CONF_IMPEDANCE_ENTITY),
                    CONF_HEART_RATE_ENTITY: user_input.get(CONF_HEART_RATE_ENTITY),
                }
            )
        options = self.config_entry.options
        data = {**self.config_entry.data, **options}
        schema: dict[Any, Any] = {
            vol.Required(
                CONF_TOLERANCE,
                default=options.get(CONF_TOLERANCE, DEFAULT_TOLERANCE_KG),
            ): _number(0.5, 20, 0.5, "kg"),
        }
        for key in (CONF_IMPEDANCE_ENTITY, CONF_HEART_RATE_ENTITY):
            if data.get(key):
                schema[vol.Optional(key, default=data[key])] = _sensor()
            else:
                schema[vol.Optional(key)] = _sensor()
        return self.async_show_form(step_id="settings", data_schema=vol.Schema(schema))
