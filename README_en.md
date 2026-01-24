English | [简体中文](README.md)

# Ebook TTS for Home Assistant

A custom component for Home Assistant that reads `.txt` files (ebooks) using your configured TTS service.

## Features
- **File Reading**: Reads `.txt` files from a configured local directory.
- **Smart Chunking**: Splits text into natural sentences for better TTS flow.
- **State Persistence**: Remembers your reading position (book and character offset) even after HA restarts.
- **Media Player Entity**: Provides standard play/pause/next/prev controls.

## Installation via HACS
1. Add this repository as a **Custom Repository** in HACS:
   - URL: `https://github.com/neqq3/ebook_tts`
   - Category: `Integration`
2. Click **Download**.
3. Restart Home Assistant.

## Configuration
1. Go to **Settings > Devices & Services**.
2. Click **Add Integration** and search for **Ebook TTS**.
3. Enter the following details:
   - **Source Path**: Absolute path to your ebook folder (e.g., `/config/www/books` or `/media/books`).
   - **TTS Service**: The entity ID of your TTS service (e.g., `tts.google_translate_say` or `tts.edge_tts`).
   - **Target Player**: The entity ID of the speaker to play on (e.g., `media_player.google_home`).

## Usage
- The integration creates a `media_player.ebook_reader` entity.
- Use the **Media Browser** or the entity card to select a book source.
- Press **Play** to start reading from where you left off.
- Press **Next** to skip ahead (approx 1000 chars).

## Notes
- Only `.txt` files are supported currently.
- Ensure the "Source Path" is accessible by Home Assistant.
