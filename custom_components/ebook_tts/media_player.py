from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    BrowseMedia,
    MediaType,
)
from homeassistant.components.media_player.const import MediaClass
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_IDLE, STATE_PLAYING, STATE_PAUSED
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event

from .const import DOMAIN, CONF_TTS_SERVICE, CONF_TARGET_PLAYER, DEFAULT_NAME

_LOGGER = logging.getLogger(__name__)

SUPPORT_FEATURES = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
    | MediaPlayerEntityFeature.SELECT_SOURCE
    | MediaPlayerEntityFeature.BROWSE_MEDIA
    | MediaPlayerEntityFeature.PLAY_MEDIA
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Ebook TTS media player."""
    data = entry.data
    tts_service = data[CONF_TTS_SERVICE]
    target_player = data[CONF_TARGET_PLAYER]

    #从 hass.data 获取共享的 BookManager 实例
    manager = hass.data[DOMAIN][entry.entry_id]["manager"]

    player = EbookTTSPlayer(
        hass, entry.title, entry.entry_id, manager, tts_service, target_player
    )
    async_add_entities([player], True)


class EbookTTSPlayer(MediaPlayerEntity, RestoreEntity):
    """Representation of an Ebook TTS Player with Chapter Navigation."""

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
        self._remove_listener = None
        self._source_list: list[str] = []
        self._tts_pending = False  # 防止重复发送 TTS 请求

    # =================== 基本属性 ===================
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
        """Name of the current input source (book)."""
        return self._manager._current_book

    @property
    def media_title(self) -> str | None:
        """Title of current playing media (chapter title)."""
        title = self._manager.get_current_chapter_title()
        return title if title else self._manager._current_book

    @property
    def media_position(self) -> int | None:
        """Position of current playback (chapter progress 0-100)."""
        # 返回当前章节进度的百分比 (0-100)
        return int(self._manager.get_chapter_progress() * 100)

    @property
    def media_duration(self) -> int | None:
        """Duration of current playing media (treat as 100 for percentage)."""
        # 配合 media_position，使用 100 表示章节长度
        return 100 if self._manager._current_book else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return entity specific state attributes."""
        return {
            "book": self._manager._current_book,
            "chapter_index": self._manager.get_current_chapter_index(),
            "chapter_title": self._manager.get_current_chapter_title(),
            "total_chapters": self._manager.get_total_chapters(),
            "chapter_progress": f"{self._manager.get_chapter_progress() * 100:.1f}%",
        }

    # =================== 生命周期 ===================
    async def async_update(self) -> None:
        """Update the internal state (refresh book list)."""
        self._source_list = await self.hass.async_add_executor_job(
            self._manager.get_books
        )

    async def async_added_to_hass(self) -> None:
        """Run when entity about to be added to hass."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()

        if last_state and last_state.attributes:
            # 尝试恢复状态
            state_data = {
                "book": last_state.attributes.get("book"),
                "chapter_index": last_state.attributes.get("chapter_index", 0),
                "chapter_offset": 0,  # 章节偏移不持久化，从头开始
            }
            if state_data["book"]:
                restored = await self.hass.async_add_executor_job(
                    self._manager.restore_state, state_data
                )
                if restored:
                    self._state = MediaPlayerState.PAUSED
                    _LOGGER.info(
                        "Restored state: %s, chapter %d",
                        state_data["book"],
                        state_data["chapter_index"],
                    )

    async def async_will_remove_from_hass(self) -> None:
        """Run when entity will be removed from hass."""
        self._stop_monitoring()

    # =================== 源选择（书籍选择）===================
    async def async_select_source(self, source: str) -> None:
        """Choose a different book."""
        was_playing = self._state == MediaPlayerState.PLAYING
        
        # 强制重置 TTS 状态
        self._tts_pending = False
        
        # 1. 如果正在播放，先彻底停止并等待
        if was_playing:
            _LOGGER.debug("select_source: Stopping current playback...")
            # 先设为 PAUSED，防止状态监控回调干扰
            self._state = MediaPlayerState.PAUSED
            self.async_write_ha_state()
            
            try:
                await self.hass.services.async_call(
                    "media_player", "media_stop", 
                    {"entity_id": self._target_player},
                    blocking=True
                )
            except Exception:
                # 尝试 pause
                try:
                    await self.hass.services.async_call(
                        "media_player", "media_pause",
                        {"entity_id": self._target_player},
                        blocking=True
                    )
                except Exception:
                    pass
            
            # 关键：给予足够的时间让播放器停止并清空缓冲
            await asyncio.sleep(1.0)
        else:
            # 即使当前显示 IDLE，也尝试发个 STOP 确保万无一失
            try:
                await self.hass.services.async_call(
                    "media_player", "media_stop", 
                    {"entity_id": self._target_player},
                    blocking=True
                )
            except Exception:
                pass
        
        # 2. 加载新书（这是一个阻塞操作，运行在 executor 中）
        loaded = await self.hass.async_add_executor_job(
            self._manager.load_book, source
        )
        
        # 3. 恢复播放状态
        if loaded:
            if was_playing:
                _LOGGER.info("select_source: Auto-playing new book: %s", source)
                self._state = MediaPlayerState.PLAYING
                self.async_write_ha_state()
                # 再次确保启动监控
                self._start_monitoring()
                await self._play_next_chunk()
            else:
                self._state = MediaPlayerState.PAUSED
                self.async_write_ha_state()

    # =================== 播放控制 ===================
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
        # 停止目标播放器
        try:
            await self.hass.services.async_call(
                "media_player", "media_stop", 
                {"entity_id": self._target_player},
                blocking=True
            )
        except Exception:
            pass

    async def async_media_stop(self) -> None:
        """Send stop command."""
        await self.async_media_pause()
        self._state = MediaPlayerState.IDLE
        self.async_write_ha_state()

    async def async_media_next_track(self) -> None:
        """Skip to next chapter."""
        if self._manager.next_chapter():
            _LOGGER.info("Skipped to next chapter: %s", self._manager.get_current_chapter_title())
            if self._state == MediaPlayerState.PLAYING:
                # 强制重置 TTS pending 标志，并停止当前播放
                await self._interrupt_and_play()
            else:
                self.async_write_ha_state()
        else:
            _LOGGER.info("Already at the last chapter")

    async def async_media_previous_track(self) -> None:
        """Skip to previous chapter."""
        if self._manager.prev_chapter():
            _LOGGER.info("Skipped to previous chapter: %s", self._manager.get_current_chapter_title())
            if self._state == MediaPlayerState.PLAYING:
                # 强制重置 TTS pending 标志，并停止当前播放
                await self._interrupt_and_play()
            else:
                self.async_write_ha_state()
        else:
            _LOGGER.info("Already at the first chapter")

    async def _interrupt_and_play(self, new_book: bool = False) -> None:
        """Interrupt current playback and start playing new content."""
        # 强制重置 pending 标志
        self._tts_pending = False
        
        # 尝试停止目标播放器当前的播放
        try:
            await self.hass.services.async_call(
                "media_player", "media_stop", 
                {"entity_id": self._target_player},
                blocking=True
            )
        except Exception as e:
            _LOGGER.debug("Could not stop target player: %s", e)
            # 尝试 pause
            try:
                await self.hass.services.async_call(
                    "media_player", "media_pause",
                    {"entity_id": self._target_player},
                    blocking=True
                )
            except Exception:
                pass
        
        # 如果只是打断是为了播放新书或新章节，不需要立刻 _play_next_chunk，
        # 因为调用者（如 async_play_media 或 async_select_source）会负责调用。
        # 这里主要负责“停止”动作。
        
        # 但如果是 next_track/prev_track 调用的，它们期望立刻播放。
        # 为了兼容，如果 new_book=True，我们不在这里播放。
        
        if not new_book:
            # 短暂延迟让播放器状态稳定
            await asyncio.sleep(0.5)
            # 开始播放新内容
            await self._play_next_chunk()

    # =================== 播放逻辑 ===================
    async def _play_next_chunk(self) -> None:
        """Play the next available chunk within the current chapter."""
        if self._state != MediaPlayerState.PLAYING:
            return

        # 防止重复发送
        if self._tts_pending:
            _LOGGER.debug("TTS request already pending, skipping")
            return

        chunk, is_chapter_end = self._manager.get_chunk()

        if not chunk:
            if is_chapter_end:
                # 当前章节读完，尝试切换到下一章
                if self._manager.next_chapter():
                    _LOGGER.info(
                        "Chapter finished, moving to: %s",
                        self._manager.get_current_chapter_title(),
                    )
                    # 递归播放下一章
                    await self._play_next_chunk()
                else:
                    # 全书读完
                    _LOGGER.info("Book finished!")
                    self._state = MediaPlayerState.IDLE
                    self._stop_monitoring()
                    self.async_write_ha_state()
            return

        _LOGGER.debug("Speaking chunk: %s...", chunk[:30] if len(chunk) > 30 else chunk)

        # 调用 TTS 服务
        service_data = {
            "entity_id": self._tts_service,
            "media_player_entity_id": self._target_player,
            "message": chunk,
        }

        self._tts_pending = True  # 标记正在等待 TTS
        try:
            await self.hass.services.async_call("tts", "speak", service_data)
        except Exception as e:
            _LOGGER.error("TTS Call failed: %s", e)
            self._tts_pending = False
            self._state = MediaPlayerState.PAUSED
            self._stop_monitoring()
            self.async_write_ha_state()

    # =================== 目标播放器状态监控 ===================
    def _start_monitoring(self) -> None:
        """Start monitoring target player state."""
        if self._remove_listener:
            return

        self._remove_listener = async_track_state_change_event(
            self.hass, [self._target_player], self._on_target_state_change
        )

    def _stop_monitoring(self) -> None:
        """Stop monitoring."""
        if self._remove_listener:
            self._remove_listener()
            self._remove_listener = None

    async def _on_target_state_change(self, event) -> None:
        """Handle target state change."""
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")

        if new_state is None or old_state is None:
            return

        # 检测 PLAYING -> IDLE/PAUSED 的转换（TTS 播放完毕）
        if (
            old_state.state == STATE_PLAYING
            and new_state.state in [STATE_IDLE, STATE_PAUSED]
        ):
            # TTS 播放结束，清除 pending 标志
            self._tts_pending = False
            if self._state == MediaPlayerState.PLAYING:
                await self._play_next_chunk()

    # =================== Media Browser 支持 ===================
    async def async_browse_media(
        self,
        media_content_type: str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        """实现媒体浏览器，支持浏览书籍和章节。"""
        # 根层：显示所有书籍
        if media_content_id is None or media_content_id == "":
            return await self._build_root_browse()

        # 解析 content_id 格式: book:<书名> 或 group:<书名>:<start>-<end>
        if media_content_id.startswith("book:"):
            # 书籍层：显示章节分组
            book_name = media_content_id[5:]
            
            # 如果点击的书不是当前已加载的书，自动加载它
            if self._manager._current_book != book_name:
                _LOGGER.info("Browsing new book, auto-loading: %s", book_name)
                # 注意：这会改变当前加载的书，但不会改变播放状态（除非正在播放）
                await self.hass.async_add_executor_job(
                    self._manager.load_book, book_name
                )
                
            return await self._build_book_browse(book_name)

        if media_content_id.startswith("group:"):
            # 分组层：显示具体章节
            parts = media_content_id[6:].rsplit(":", 1)
            if len(parts) == 2:
                book_name = parts[0]
                range_part = parts[1]
                if "-" in range_part:
                    start, end = range_part.split("-", 1)
                    return await self._build_chapter_list(
                        book_name, int(start), int(end)
                    )

        # 回退到根层
        return await self._build_root_browse()

    async def _build_root_browse(self) -> BrowseMedia:
        """构建根层浏览（显示所有书籍）。"""
        children = []

        # 获取所有书籍列表
        books = await self.hass.async_add_executor_job(self._manager.get_books)

        for book in books:
            children.append(
                BrowseMedia(
                    title=book,
                    media_class=MediaClass.DIRECTORY,
                    media_content_type="ebook",
                    media_content_id=f"book:{book}",
                    can_play=False,
                    can_expand=True,
                    thumbnail=None,
                    children_media_class=MediaClass.DIRECTORY,
                )
            )

        return BrowseMedia(
            title="电子书库",
            media_class=MediaClass.DIRECTORY,
            media_content_type="ebook_root",
            media_content_id="",
            can_play=False,
            can_expand=True,
            children=children,
            children_media_class=MediaClass.DIRECTORY,
        )

    async def _build_book_browse(self, book_name: str) -> BrowseMedia:
        """构建书籍层浏览（显示章节分组）。"""
        children = []

        # 获取章节分组
        groups = await self.hass.async_add_executor_job(
            self._manager.get_chapter_groups
        )

        for group in groups:
            children.append(
                BrowseMedia(
                    title=group["label"],
                    media_class=MediaClass.DIRECTORY,
                    media_content_type="chapter_group",
                    media_content_id=f"group:{book_name}:{group['start_idx']}-{group['end_idx']}",
                    can_play=False,
                    can_expand=True,
                    children_media_class=MediaClass.TRACK,
                )
            )

        return BrowseMedia(
            title=book_name,
            media_class=MediaClass.DIRECTORY,
            media_content_type="ebook",
            media_content_id=f"book:{book_name}",
            can_play=False,
            can_expand=True,
            children=children,
            children_media_class=MediaClass.DIRECTORY,
        )

    async def _build_chapter_list(
        self, book_name: str, start_idx: int, end_idx: int
    ) -> BrowseMedia:
        """构建章节列表（具体章节）。"""
        children = []

        # 获取指定范围的章节
        chapters = await self.hass.async_add_executor_job(
            self._manager.get_chapters_in_range, start_idx, end_idx
        )

        for chapter in chapters:
            children.append(
                BrowseMedia(
                    title=chapter["title"],
                    media_class=MediaClass.TRACK,
                    media_content_type="chapter",
                    media_content_id=f"chapter:{chapter['index']}",
                    can_play=True,
                    can_expand=False,
                )
            )

        return BrowseMedia(
            title=f"第 {start_idx + 1}-{end_idx + 1} 章",
            media_class=MediaClass.DIRECTORY,
            media_content_type="chapter_group",
            media_content_id=f"group:{book_name}:{start_idx}-{end_idx}",
            can_play=False,
            can_expand=True,
            children=children,
            children_media_class=MediaClass.TRACK,
        )

    async def async_play_media(
        self,
        media_type: str,
        media_id: str,
        **kwargs: Any,
    ) -> None:
        """播放指定的媒体（跳转到指定章节）。"""
        _LOGGER.debug("play_media called: type=%s, id=%s", media_type, media_id)

        # 强制清除 TTS pending 状态，防止被上次播放阻塞
        self._tts_pending = False
        
        # 处理来自 Media Source 的 URL
        if media_id.startswith("ebook-tts://"):
            media_id = media_id.replace("ebook-tts://", "")

        # 解析 chapter:<index> 格式
        if media_id.startswith("chapter:"):
            try:
                chapter_idx = int(media_id[8:])
                if self._manager.set_chapter(chapter_idx):
                    _LOGGER.info(
                        "Jumping to chapter %d: %s",
                        chapter_idx,
                        self._manager.get_current_chapter_title(),
                    )
                    
                    # 先停止当前播放
                    await self._interrupt_and_play(new_book=True)
                    
                    # 开始播放
                    self._state = MediaPlayerState.PLAYING
                    self.async_write_ha_state()
                    self._start_monitoring()
                    
                    # 等待一下确保 stop 生效
                    await asyncio.sleep(0.5)
                    await self._play_next_chunk()
                else:
                    _LOGGER.error("Invalid chapter index: %d", chapter_idx)
            except ValueError:
                _LOGGER.error("Invalid chapter media_id: %s", media_id)
