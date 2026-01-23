"""Media Player entity for Ebook TTS."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_IDLE, STATE_PLAYING, STATE_PAUSED
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers import storage

from .book_manager import BookManager
from .const import DOMAIN, CONF_SOURCE_PATH, CONF_TTS_SERVICE, CONF_TARGET_PLAYER, DEFAULT_NAME

_LOGGER = logging.getLogger(__name__)

SUPPORT_FEATURES = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
    | MediaPlayerEntityFeature.SELECT_SOURCE
)

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Ebook TTS media player."""
    data = entry.data
    source_path = data[CONF_SOURCE_PATH]
    tts_service = data[CONF_TTS_SERVICE]
    target_player = data[CONF_TARGET_PLAYER]

    manager = BookManager(source_path)
    # Restore state logic could go here or in entity init

    player = EbookTTSPlayer(hass, entry.title, entry.entry_id, manager, tts_service, target_player)
    async_add_entities([player], True)


class EbookTTSPlayer(MediaPlayerEntity, RestoreEntity):
    """Representation of an Ebook TTS Player."""

    def __init__(
        self,
        hass: HomeAssistant,
        name: str,
        unique_id: str,
        manager: BookManager,
        tts_service: str,
        target_player: str,
    ) -> None:
        """Initialize the player."""
        self.hass = hass
        self._name = name or DEFAULT_NAME
        self._attr_unique_id = unique_id
        self._manager = manager
        self._tts_service = tts_service
        self._target_player = target_player
        
        self._state = MediaPlayerState.IDLE
        self._current_offset = 0
        self._remove_listener = None
        self._is_tts_active = False # Flag to ignore state changes triggered by us
        self._source_list = []

    async def async_update(self) -> None:
        """Update the internal state."""
        # Refresh the book list asynchronously
        self._source_list = await self.hass.async_add_executor_job(self._manager.get_books)

    @property
    def name(self) -> str:
        """Return the name of the entity."""
        return self._name

    @property
    def state(self) -> MediaPlayerState:
        """Return the state of the device."""
        return self._state

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        """Flag media player features that are supported."""
        return SUPPORT_FEATURES

    @property
    def source_list(self) -> list[str]:
        """List of available books."""
        return self._source_list

    @property
    def source(self) -> str | None:
        """Name of the current input source."""
        return self._manager._current_book

    @property
    def media_position(self) -> int:
        """Position of current playback."""
        return self._current_offset

    @property
    def media_duration(self) -> int | None:
        """Duration of current playing media in seconds."""
        return None

    @property
    def extra_state_attributes(self):
        """Return entity specific state attributes."""
        return {
            "book": self._manager._current_book,
            "offset": self._current_offset,
        }

    async def async_added_to_hass(self) -> None:
        """Run when entity about to be added to hass."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state:
            # Restore previous session
            if "book" in last_state.attributes:
                book = last_state.attributes["book"]
                if book and await self.hass.async_add_executor_job(self._manager.load_book, book):
                    self._current_offset = last_state.attributes.get("offset", 0)
                    self._state = MediaPlayerState.PAUSED  # Start in paused state logic

    async def async_select_source(self, source: str) -> None:
        """Choose a different book."""
        if await self.hass.async_add_executor_job(self._manager.load_book, source):
            self._current_offset = 0
            self._state = MediaPlayerState.PAUSED
            self.async_write_ha_state()

    async def async_media_play(self) -> None:
        """Send play command."""
        self._state = MediaPlayerState.PLAYING
        self.async_write_ha_state()
        self._start_monitoring()
        await self._play_next_chunk()

    async def async_media_pause(self) -> None:
        """Send pause command."""
        self._state = MediaPlayerState.PAUSED
        self._stop_monitoring()
        self.async_write_ha_state()
        # Optionally send stop to target player
        await self.hass.services.async_call(
            "media_player", "media_stop", {"entity_id": self._target_player}
        )

    async def async_media_stop(self) -> None:
        """Send stop command."""
        await self.async_media_pause()
        self._state = MediaPlayerState.IDLE
        self.async_write_ha_state()

    async def async_media_next_track(self) -> None:
        """Skip forward (manual skip)."""
        # Skip 1000 chars
        self._current_offset += 1000
        if self._state == MediaPlayerState.PLAYING:
             await self._play_next_chunk()

    async def async_media_previous_track(self) -> None:
        """Skip backward."""
        self._current_offset = max(0, self._current_offset - 1000)
        if self._state == MediaPlayerState.PLAYING:
             await self._play_next_chunk()

    async def _play_next_chunk(self):
        """Play the next available chunk."""
        if self._state != MediaPlayerState.PLAYING:
            return

        chunk, next_offset = self._manager.get_chunk(self._current_offset)
        if not chunk:
            # End of book
            self._state = MediaPlayerState.IDLE
            self._stop_monitoring()
            self.async_write_ha_state()
            return

        # Advance offset ONLY after we send the command? 
        # No, update immediately so if we stop we resume from next.
        # Actually, if we crash/stop mid-sentence, we might want to replay.
        # But simple logic: update offset now.
        self._current_offset = next_offset
        
        # Log what we are speaking
        _LOGGER.debug("Speaking chunk: %s...", chunk[:30])
        
        # Call TTS
        # If tts_service is an entity_id (e.g. tts.google), use tts.speak
        domain = "tts"
        service = "speak"
        service_data = {
            "entity_id": self._tts_service,
            "media_player_entity_id": self._target_player,
            "message": chunk,
        }
        
        # Fallback for old style services (e.g. tts.google_translate_say)
        if "." in self._tts_service and not self._tts_service.startswith("tts."):
            # This logic is weak, but effectively user input validation is key.
            # Assuming user inputs a TTS entity ID.
            pass

        self._is_tts_active = True
        try:
            await self.hass.services.async_call(
                domain, service, service_data
            )
        except Exception as e:
            _LOGGER.error("TTS Call failed: %s", e)
            self._state = MediaPlayerState.PAUSED
            self._stop_monitoring()
            self.async_write_ha_state()

    def _start_monitoring(self):
        """Start monitoring target player state."""
        if self._remove_listener:
            return

        self._remove_listener = async_track_state_change_event(
            self.hass, [self._target_player], self._on_target_state_change
        )

    def _stop_monitoring(self):
        """Stop monitoring."""
        if self._remove_listener:
            self._remove_listener()
            self._remove_listener = None

    async def _on_target_state_change(self, event):
        """Handle target state change."""
        new_state = event.data.get("new_state")
        if new_state is None:
            return

        # logic: 
        # When we send TTS, state goes to playing.
        # When TTS finishes, state goes to idle/paused.
        # We need to detect the transition PLAYING -> IDLE/PAUSED.
        
        old_state = event.data.get("old_state")
        if old_state is None:
            return

        # If we just sent a TTS command, we expect it to go playing.
        # If it goes to IDLE, it means it finished.
        
        if (old_state.state == STATE_PLAYING and 
            new_state.state in [STATE_IDLE, STATE_PAUSED]):
            
            # Target finished playing.
            # Trigger next chunk if we are still in PLAYING state.
            if self._state == MediaPlayerState.PLAYING:
                 # Small delay or immediate? Immediate is fine.
                 await self._play_next_chunk()

    async def async_will_remove_from_hass(self) -> None:
        """Run when entity will be removed from hass."""
        self._stop_monitoring()
