"""Config flow for Ebook TTS integration."""
from __future__ import annotations

import logging
import os
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector
import homeassistant.helpers.config_validation as cv

from .const import DOMAIN, CONF_SOURCE_PATH, CONF_TTS_SERVICE

_LOGGER = logging.getLogger(__name__)

# Additional constant for target player
CONF_TARGET_PLAYER = "target_player"

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SOURCE_PATH, default="/media/ebooks"): str,
        vol.Required(CONF_TTS_SERVICE): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="tts"),
        ),
        vol.Required(CONF_TARGET_PLAYER): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="media_player"),
        ),
    }
)

def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, Any]:
    """Validate the user input allows us to connect."""
    source_path = data[CONF_SOURCE_PATH]
    
    if not os.path.exists(source_path):
        try:
            os.makedirs(source_path, exist_ok=True)
        except OSError:
            raise InvalidPath
            
    if not os.path.isdir(source_path):
        raise InvalidPath

    return {"title": "Ebook TTS"}

class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Ebook TTS."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                info = validate_input(self.hass, user_input)
            except InvalidPath:
                errors["base"] = "invalid_path"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(title=info["title"], data=user_input)

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )

class InvalidPath(HomeAssistantError):
    """Error to indicate the path is invalid."""
