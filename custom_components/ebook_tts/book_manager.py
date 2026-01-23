"""Book management logic for Ebook TTS."""
import os
import logging
import re
from typing import Optional, List

_LOGGER = logging.getLogger(__name__)

class BookManager:
    """Class to manage books and playback position."""

    def __init__(self, source_path: str):
        """Initialize the book manager."""
        self._source_path = source_path
        self._current_book: Optional[str] = None
        self._content: str = ""
        self._total_length: int = 0
    
    def get_books(self) -> List[str]:
        """List all available .txt books in the source directory."""
        if not os.path.exists(self._source_path):
            return []
        
        files = []
        for f in os.listdir(self._source_path):
            if f.lower().endswith(".txt"):
                files.append(f)
        return sorted(files)

    def load_book(self, filename: str) -> bool:
        """Load a book into memory."""
        if not filename:
            return False
        filepath = os.path.join(self._source_path, filename)
        if not os.path.exists(filepath):
            _LOGGER.error("Book not found: %s", filepath)
            return False
        
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                self._content = f.read()
            self._current_book = filename
            self._total_length = len(self._content)
            return True
        except Exception as e:
            _LOGGER.error("Error reading book %s: %s", filename, e)
            return False

    def get_chunk(self, start_offset: int, max_length: int = 500) -> tuple[str, int]:
        """
        Get a chunk of text starting from start_offset.
        Returns (chunk_text, next_offset).
        Attempts to split at sentence boundaries.
        """
        if not self._content or start_offset >= self._total_length:
            return "", start_offset

        # End limit
        end_limit = min(start_offset + max_length, self._total_length)
        raw_chunk = self._content[start_offset:end_limit]

        # If we reached EOF, just return
        if end_limit == self._total_length:
            return raw_chunk, end_limit

        # Try to find the last sentence ending punctuation
        # We look for . ! ? followed by space or newline
        # Search from right to left to maximize chunk usage
        match = None
        for attempt in re.finditer(r'[.!?\n]\s+', raw_chunk):
            match = attempt
        
        if match:
            # Cut at the end of the punctuation
            cut_index = match.end()
            chunk = raw_chunk[:cut_index]
            return chunk, start_offset + len(chunk)
        
        # Fallback: if no punctuation found, split at last space
        last_space = raw_chunk.rfind(' ')
        if last_space > 0:
            chunk = raw_chunk[:last_space + 1]
            return chunk, start_offset + len(chunk)
        
        # Hard fallback
        return raw_chunk, end_limit
