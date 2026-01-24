"""Media Source for Ebook TTS."""
from __future__ import annotations

import logging
from typing import cast

from homeassistant.components.media_player.const import MediaClass, MediaType
from homeassistant.components.media_source.error import MediaSourceError, Unresolvable
from homeassistant.components.media_source.models import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
)
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .book_manager import BookManager

_LOGGER = logging.getLogger(__name__)

async def async_get_media_source(hass: HomeAssistant) -> MediaSource:
    """Set up Ebook TTS media source."""
    return EbookMediaSource(hass)

class EbookMediaSource(MediaSource):
    """Provide Ebook TTS books as media source."""

    name = "电子书 TTS"

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize Ebook TTS source."""
        super().__init__(DOMAIN)
        self.hass = hass

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        """Resolve media to a url."""
        # Media Source 通常需要返回通过 HTTP 播放的 URL 或 MIME 类型
        # 我们的播放逻辑是自定义的（调用 TTS），且只由我们的播放器处理
        # 所以这里返回一个自定义的 identifier，我们的播放器看到这个 ID 会自己解析
        
        # 格式: ebook-tts://chapter/<index> 
        # 但我们播放器支持的是 content_id="chapter:<index>"
        # 为了兼容，我们可以返回 content_id 供播放器使用
        
        # 注意：如果用户尝试用 Chrome 浏览器播放这个源，会失败，因为这 url 不是 HTTP
        # 但如果是选了 Ebook TTS 播放器，asyn_play_media 会收到这个 url
        
        return PlayMedia(
            url=f"ebook-tts://{item.identifier}", 
            mime_type="audio/mpeg" # 伪造一个 mime type 骗过前端
        )

    async def async_browse_media(
        self,
        item: MediaSourceItem,
    ) -> BrowseMediaSource:
        """Return media."""
        # item.identifier 是 content_id (去掉 domain 前缀)
        # 如果是根目录，identifier 是 ""
        
        # 我们目前假设只有一个实例（或者只取第一个）
        # 如果有多个实例，需要处理多实例逻辑。暂时先只取列表里的第一个 manager
        entries = self.hass.data.get(DOMAIN, {})
        if not entries:
            raise MediaSourceError("Ebook TTS not configured")
        
        # 取第一个可用的 manager
        entry_data = next(iter(entries.values()))
        manager: BookManager = entry_data["manager"]
        
        identifier = item.identifier or ""
        
        if not identifier:
            return await self._build_root(manager)
        
        if identifier.startswith("book:"):
            # 书籍层
            book_name = identifier[5:]
            return await self._build_book_chapters(manager, book_name)
        
        if identifier.startswith("group:"):
            # 分组层
            # 格式 group:<book_name>:<start>-<end>
            parts = identifier[6:].rsplit(":", 1)
            if len(parts) == 2:
                book_name = parts[0]
                range_part = parts[1]
                start, end = map(int, range_part.split("-"))
                return await self._build_chapter_list(manager, book_name, start, end)

        raise Unresolvable(f"Unknown identifier: {identifier}")

    async def _build_root(self, manager: BookManager) -> BrowseMediaSource:
        """Build root level (list of books)."""
        books = await self.hass.async_add_executor_job(manager.get_books)
        
        children = []
        for book in books:
            children.append(
                BrowseMediaSource(
                    domain=DOMAIN,
                    identifier=f"book:{book}",
                    media_class=MediaClass.DIRECTORY,
                    media_content_type="ebook",
                    title=book,
                    can_play=False,
                    can_expand=True,
                    children_media_class=MediaClass.DIRECTORY
                )
            )
            
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier="",
            media_class=MediaClass.DIRECTORY,
            media_content_type="ebook_root",
            title="电子书库",
            can_play=False,
            can_expand=True,
            children=children,
            children_media_class=MediaClass.DIRECTORY
        )

    async def _build_book_chapters(self, manager: BookManager, book_name: str) -> BrowseMediaSource:
        """Build book level (chapter groups)."""
        # 如果 manager 当前未加载该书，这里只是浏览，是否需要加载？
        # 为了获取章节信息，必须加载。
        # 这里有一个副作用：仅仅浏览也会导致 manager 加载书籍。
        # 之前的 media_player 里也是这么做的。
        
        if manager._current_book != book_name:
            # 如果没加载，临时加载一下获取目录？
            # 注意这会影响全局 manager 状态。
            _LOGGER.debug("MediaSource auto-loading book to browse: %s", book_name)
            await self.hass.async_add_executor_job(manager.load_book, book_name)

        groups = await self.hass.async_add_executor_job(
            manager.get_chapter_groups
        )
        
        children = []
        for group in groups:
            children.append(
                BrowseMediaSource(
                    domain=DOMAIN,
                    identifier=f"group:{book_name}:{group['start_idx']}-{group['end_idx']}",
                    media_class=MediaClass.DIRECTORY,
                    media_content_type="chapter_group",
                    title=group["label"],
                    can_play=False,
                    can_expand=True,
                    children_media_class=MediaClass.TRACK
                )
            )

        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=f"book:{book_name}",
            media_class=MediaClass.DIRECTORY,
            media_content_type="ebook",
            title=book_name,
            can_play=False,
            can_expand=True,
            children=children,
            children_media_class=MediaClass.DIRECTORY
        )

    async def _build_chapter_list(
        self, manager: BookManager, book_name: str, start_idx: int, end_idx: int
    ) -> BrowseMediaSource:
        """Build chapter list."""
        # 确保书已加载
        if manager._current_book != book_name:
             await self.hass.async_add_executor_job(manager.load_book, book_name)

        chapters = await self.hass.async_add_executor_job(
            manager.get_chapters_in_range, start_idx, end_idx
        )
        
        children = []
        for chapter in chapters:
            # identifier 设为 chapter:<index>
            # 当播放时，resolve 会返回 ebook-tts://chapter/<index>
            # 我们的播放器需要识别这个 url
            children.append(
                BrowseMediaSource(
                    domain=DOMAIN,
                    identifier=f"chapter:{chapter['index']}",
                    media_class=MediaClass.TRACK,
                    media_content_type="chapter",
                    title=chapter["title"],
                    can_play=True,
                    can_expand=False,
                )
            )

        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=f"group:{book_name}:{start_idx}-{end_idx}",
            media_class=MediaClass.DIRECTORY,
            media_content_type="chapter_group",
            title=f"第 {start_idx + 1}-{end_idx + 1} 章",
            can_play=False,
            can_expand=True,
            children=children,
            children_media_class=MediaClass.TRACK
        )
