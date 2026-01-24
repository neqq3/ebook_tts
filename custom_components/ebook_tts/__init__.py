"""The Ebook TTS integration."""
from __future__ import annotations

import logging
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import DOMAIN, CONF_SOURCE_PATH
from .book_manager import BookManager

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.MEDIA_PLAYER]

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Ebook TTS from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    
    # 初始化 BookManager
    source_path = entry.data[CONF_SOURCE_PATH]
    manager = BookManager(source_path)
    # 尝试预加载上次的书籍？这里主要只初始化实例
    
    # Store the manager and config for later use (Media Source)
    hass.data[DOMAIN][entry.entry_id] = {
        "manager": manager,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)

    return unload_ok
