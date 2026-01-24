"""Book management logic for Ebook TTS with Smart Chapter Navigation."""
import os
import logging
import re
from typing import Optional, List, TypedDict

_LOGGER = logging.getLogger(__name__)

# 正则表达式，用于匹配中文网文的常见章节格式
# 匹配：第1章、第一章、第一百二十三章、第1回、第一节 等
# 也支持 "正文 第X回" 这种有前缀的格式
CHAPTER_PATTERN = re.compile(
    r"^\s*(?:正文\s*)?(第[0-9零一二三四五六七八九十百千万]+[章回节卷篇部集][^\n]*)",
    re.MULTILINE
)

# 保底分段长度（字符数）
FALLBACK_CHUNK_SIZE = 3000


class ChapterInfo(TypedDict):
    """章节信息结构体。"""
    title: str
    start: int
    end: int


class BookManager:
    """Class to manage books and playback position with chapter support."""

    def __init__(self, source_path: str):
        """Initialize the book manager."""
        self._source_path = source_path
        self._current_book: Optional[str] = None
        self._content: str = ""
        self._total_length: int = 0

        # 章节管理
        self._chapters: List[ChapterInfo] = []
        self._current_chapter_index: int = 0
        self._chapter_offset: int = 0  # 当前章节内的偏移

    def get_books(self) -> List[str]:
        """List all available .txt books in the source directory."""
        if not self._source_path or not os.path.exists(self._source_path):
            return []

        files = []
        for f in os.listdir(self._source_path):
            if f.lower().endswith(".txt"):
                files.append(f)
        return sorted(files)

    def load_book(self, filename: str) -> bool:
        """Load a book into memory and index chapters."""
        if not filename:
            return False

        filepath = os.path.join(self._source_path, filename)
        if not os.path.exists(filepath):
            _LOGGER.error("Book not found: %s", filepath)
            return False

        # 尝试多种编码格式（移除 latin1，它会错误地"成功"读取任何文件）
        encodings = ['utf-8', 'gbk', 'gb18030', 'utf-16', 'big5']
        content = None

        for encoding in encodings:
            try:
                with open(filepath, 'r', encoding=encoding) as f:
                    test_content = f.read()
                # 对于中文编码，验证内容是否包含中文字符（简单启发式检测）
                if encoding in ['gbk', 'gb18030', 'big5']:
                    # 检查是否有足够多的中文字符（避免 GBK 错误解码 UTF-8）
                    # 扩大检查范围到前 5000 个字符
                    sample_len = 5000
                    chinese_chars = sum(1 for c in test_content[:sample_len] if '\u4e00' <= c <= '\u9fff')
                    
                    # 降低阈值，只要有一些汉字就算成功
                    if chinese_chars < 5:
                        _LOGGER.warning("Encoding %s rejected: only found %d Chinese chars in first %d chars", encoding, chinese_chars, sample_len)
                        continue
                content = test_content
                _LOGGER.debug("Successfully read file with encoding: %s", encoding)
                break
            except (UnicodeDecodeError, LookupError):
                continue

        # 最后的保底方案：用 UTF-8 + errors='replace' 强行读取
        if content is None:
            try:
                with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                    content = f.read()
                _LOGGER.warning(
                    "Read file %s with UTF-8 + errors='replace', some characters may be garbled",
                    filename
                )
            except Exception as e:
                _LOGGER.error("Failed to read book %s: %s", filename, e)
                return False

        self._content = content
        self._current_book = filename
        self._total_length = len(self._content)

        # 索引章节
        self._index_chapters()

        # 重置播放位置到第一章
        self._current_chapter_index = 0
        self._chapter_offset = 0

        _LOGGER.info(
            "Loaded book '%s' with %d chapters",
            filename, len(self._chapters)
        )
        return True

    def _index_chapters(self) -> None:
        """使用正则匹配章节标题，建立索引。如果没有匹配到，则按固定长度分段。"""
        self._chapters = []

        matches = list(CHAPTER_PATTERN.finditer(self._content))

        if matches:
            # 有章节标题
            for i, match in enumerate(matches):
                start = match.start()
                # 下一章的起始点，或者文末
                end = matches[i + 1].start() if i + 1 < len(matches) else self._total_length
                title = match.group(1).strip()
                # 限制标题长度，防止过长
                if len(title) > 50:
                    title = title[:50] + "..."
                self._chapters.append({
                    "title": title,
                    "start": start,
                    "end": end,
                })
            _LOGGER.debug("Indexed %d chapters via regex", len(self._chapters))
        else:
            # 保底方案：按固定长度分段
            _LOGGER.warning("No chapter pattern found, using fallback chunking")
            num_parts = (self._total_length // FALLBACK_CHUNK_SIZE) + 1
            for i in range(num_parts):
                start = i * FALLBACK_CHUNK_SIZE
                end = min((i + 1) * FALLBACK_CHUNK_SIZE, self._total_length)
                self._chapters.append({
                    "title": f"第 {i + 1} 部分",
                    "start": start,
                    "end": end,
                })

    # =================== 章节导航 ===================
    def get_total_chapters(self) -> int:
        """返回总章节数。"""
        return len(self._chapters)

    def get_current_chapter_index(self) -> int:
        """返回当前章节索引（从 0 开始）。"""
        return self._current_chapter_index

    def get_current_chapter_title(self) -> str:
        """返回当前章节标题。"""
        if not self._chapters:
            return ""
        return self._chapters[self._current_chapter_index]["title"]

    def get_chapter_progress(self) -> float:
        """返回当前章节的阅读进度（0.0 - 1.0）。"""
        if not self._chapters:
            return 0.0
        chapter = self._chapters[self._current_chapter_index]
        chapter_len = chapter["end"] - chapter["start"]
        if chapter_len == 0:
            return 1.0
        return min(1.0, self._chapter_offset / chapter_len)

    def set_chapter(self, index: int) -> bool:
        """跳转到指定章节。"""
        if not self._chapters or index < 0 or index >= len(self._chapters):
            return False
        self._current_chapter_index = index
        self._chapter_offset = 0
        return True

    def next_chapter(self) -> bool:
        """跳转到下一章节。"""
        return self.set_chapter(self._current_chapter_index + 1)

    def prev_chapter(self) -> bool:
        """跳转到上一章节。"""
        return self.set_chapter(self._current_chapter_index - 1)

    # =================== 文本分块播放 ===================
    def get_chunk(self, max_length: int = 500) -> tuple[str, bool]:
        """
        获取当前章节内的下一段文本。
        返回 (chunk_text, is_chapter_end)。
        如果 is_chapter_end 为 True，表示当前章节已读完。
        """
        if not self._chapters:
            return "", True

        chapter = self._chapters[self._current_chapter_index]
        chapter_start = chapter["start"]
        chapter_end = chapter["end"]
        chapter_content = self._content[chapter_start:chapter_end]
        chapter_len = len(chapter_content)

        if self._chapter_offset >= chapter_len:
            # 章节已读完
            return "", True

        # 计算本次读取范围
        start = self._chapter_offset
        end_limit = min(start + max_length, chapter_len)
        raw_chunk = chapter_content[start:end_limit]

        # 如果已到章节末尾
        if end_limit == chapter_len:
            self._chapter_offset = chapter_len
            return raw_chunk, True

        # 尝试在句号处断开（更自然）
        # 中文句号：。！？；  英文句号：.!?
        last_punctuation = -1
        for punc in ["。", "！", "？", "；", ". ", "! ", "? "]:
            pos = raw_chunk.rfind(punc)
            if pos > last_punctuation:
                last_punctuation = pos

        if last_punctuation > 0:
            # 在标点后切分
            cut_index = last_punctuation + 1
            chunk = raw_chunk[:cut_index]
            self._chapter_offset = start + cut_index
            return chunk.strip(), False

        # 保底：在空格处切分
        last_space = raw_chunk.rfind(' ')
        if last_space > 0:
            chunk = raw_chunk[:last_space]
            self._chapter_offset = start + last_space
            return chunk.strip(), False

        # 硬切
        self._chapter_offset = end_limit
        return raw_chunk.strip(), False

    # =================== 状态持久化 ===================
    def get_state(self) -> dict:
        """获取当前播放状态，用于持久化。"""
        return {
            "book": self._current_book,
            "chapter_index": self._current_chapter_index,
            "chapter_offset": self._chapter_offset,
        }

    def restore_state(self, state: dict) -> bool:
        """从持久化状态恢复。"""
        book = state.get("book")
        if not book:
            return False

        if not self.load_book(book):
            return False

        chapter_index = state.get("chapter_index", 0)
        chapter_offset = state.get("chapter_offset", 0)

        if 0 <= chapter_index < len(self._chapters):
            self._current_chapter_index = chapter_index
            self._chapter_offset = chapter_offset
            return True

        return False
