#!/usr/bin/env python3
"""
fetch_genres.py — Last.fm Genre Fetcher
========================================
For tracks with no genre tag, looks up the artist and track on Last.fm
and writes back the top genre tag. Falls back to artist-level tags if
no track-level tags are found.

HOW TO GET A FREE LAST.FM API KEY:
  1. Go to https://www.last.fm/api/account/create
  2. Sign in or create a free account
  3. Fill in the form (Application name: "Music Tagger" is fine)
  4. Copy the API key you're given
  5. Paste it below where it says API_KEY = ""
     OR pass it on the command line with --api-key YOUR_KEY

USAGE:
  # Dry run first — shows what WOULD change, writes nothing:
  python3 fetch_genres.py /path/to/music --api-key YOUR_KEY --dry-run

  # Live run:
  python3 fetch_genres.py /path/to/music --api-key YOUR_KEY

  # Also replace tracks already tagged "Unknown":
  python3 fetch_genres.py /path/to/music --api-key YOUR_KEY --treat-unknown-as-missing

  # Save a log of everything:
  python3 fetch_genres.py /path/to/music --api-key YOUR_KEY --log ~/Downloads/fetch_log.txt

  # Limit to only genres in your approved whitelist file:
  python3 fetch_genres.py /path/to/music --api-key YOUR_KEY --whitelist ~/Downloads/genres.txt

REQUIREMENTS:
  python3 -m pip install mutagen requests
"""

import os
import sys
import time
import argparse
import logging
import requests
from collections import Counter
from pathlib import Path

try:
    from mutagen.flac import FLAC
    from mutagen.mp4 import MP4
    from mutagen.oggvorbis import OggVorbis
    from mutagen.oggopus import OggOpus
    from mutagen.asf import ASF
    from mutagen import File as MutagenFile
except ImportError:
    print("ERROR: mutagen is not installed.")
    print("Install with:  python3 -m pip install mutagen requests")
    sys.exit(1)

# ---------------------------------------------------------------------------
# Optional: hardcode your API key here so you don't need --api-key each time
# ---------------------------------------------------------------------------
API_KEY = "afd41efa53694daf2076ce0a8dc59405"

LASTFM_API = "https://ws.audioscrobbler.com/2.0/"
SUPPORTED_EXTENSIONS = {
    ".mp3", ".flac", ".m4a", ".aac", ".ogg",
    ".opus", ".wma", ".wav", ".aiff", ".aif"
}

# ---------------------------------------------------------------------------
# Format-aware tag reading
# ---------------------------------------------------------------------------

def detect_audio(filepath: Path):
    attempts = [FLAC, MP4, OggVorbis, OggOpus, ASF]
    for format_class in attempts:
        try:
            return format_class(filepath), format_class
        except Exception:
            continue
    try:
        audio = MutagenFile(filepath, easy=True)
        if audio is not None:
            return audio, None
    except Exception:
        pass
    return None, None


def get_tag(filepath: Path, tag: str) -> str:
    """Read a single tag value from a file."""
    try:
        audio, format_class = detect_audio(filepath)
        if audio is None:
            return ""

        if format_class == MP4:
            tag_map = {
                "genre": "\xa9gen",
                "artist": "\xa9ART",
                "album": "\xa9alb",
                "title": "\xa9nam",
            }
            key = tag_map.get(tag, tag)
            values = audio.tags.get(key, []) if audio.tags else []
        elif format_class == ASF:
            wm_map = {
                "genre": "WM/Genre",
                "artist": "Author",
                "album": "WM/AlbumTitle",
                "title": "Title",
            }
            key = wm_map.get(tag, tag)
            values = [str(v) for v in audio.get(key, [])]
        else:
            # FLAC, OGG, Opus, MP3 easy interface
            values = audio.get(tag, [])

        return values[0].strip() if values else ""
    except Exception:
        return ""


def set_genre(filepath: Path, genre: str) -> bool:
    """Write a genre tag to a file."""
    try:
        audio, format_class = detect_audio(filepath)
        if audio is None:
            return False

        if format_class == FLAC:
            audio["genre"] = [genre]
        elif format_class == MP4:
            if audio.tags is None:
                audio.add_tags()
            audio.tags["\xa9gen"] = [genre]
        elif format_class in (OggVorbis, OggOpus):
            audio["genre"] = [genre]
        elif format_class == ASF:
            audio["WM/Genre"] = [genre]
        else:
            audio["genre"] = [genre]

        audio.save()
        return True
    except Exception as e:
        logging.warning(f"  Could not write to {filepath.name}: {e}")
        return False


def is_missing(genre: str, treat_unknown: bool) -> bool:
    if not genre:
        return True
    if treat_unknown and genre.lower() == "unknown":
        return True
    return False


# ---------------------------------------------------------------------------
# Last.fm API lookups
# ---------------------------------------------------------------------------

# Simple in-memory cache so we don't re-query the same artist/track twice
_track_cache = {}
_artist_cache = {}


def get_lastfm_track_tags(artist: str, title: str, api_key: str) -> list[str]:
    """Fetch top tags for a specific track from Last.fm."""
    key = (artist.lower(), title.lower())
    if key in _track_cache:
        return _track_cache[key]

    try:
        resp = requests.get(LASTFM_API, params={
            "method": "track.getTopTags",
            "artist": artist,
            "track": title,
            "api_key": api_key,
            "format": "json",
            "autocorrect": 1,
        }, timeout=10)
        data = resp.json()
        tags = data.get("toptags", {}).get("tag", [])
        result = [t["name"] for t in tags if int(t.get("count", 0)) >= 5]
        _track_cache[key] = result
        return result
    except Exception:
        return []


def get_lastfm_artist_tags(artist: str, api_key: str) -> list[str]:
    """Fetch top tags for an artist from Last.fm (fallback)."""
    key = artist.lower()
    if key in _artist_cache:
        return _artist_cache[key]

    try:
        resp = requests.get(LASTFM_API, params={
            "method": "artist.getTopTags",
            "artist": artist,
            "api_key": api_key,
            "format": "json",
            "autocorrect": 1,
        }, timeout=10)
        data = resp.json()
        tags = data.get("toptags", {}).get("tag", [])
        result = [t["name"] for t in tags if int(t.get("count", 0)) >= 10]
        _artist_cache[key] = result
        return result
    except Exception:
        return []


def pick_best_tag(tags: list[str], whitelist: set[str] | None) -> str | None:
    """
    From a list of Last.fm tags, pick the best one.
    If a whitelist is provided, prefer tags on the whitelist.
    Falls back to the first tag if nothing matches the whitelist.
    """
    if not tags:
        return None

    # Filter out obviously non-genre tags
    noise = {
        "seen live", "favourites", "favourite", "love", "awesome", "best",
        "female vocalists", "male vocalists", "beautiful", "amazing", "epic",
        "under 2000 listeners", "all", "spotify", "youtube", "80s", "90s",
        "00s", "70s", "60s", "50s", "british", "american", "swedish",
        "german", "french", "canadian", "australian", "japanese",
    }
    cleaned = [t for t in tags if t.lower() not in noise and not t.isdigit()]

    if not cleaned:
        return None

    if whitelist:
        # Try to find a match in the whitelist (case-insensitive)
        whitelist_lower = {w.lower(): w for w in whitelist}
        for tag in cleaned:
            if tag.lower() in whitelist_lower:
                return whitelist_lower[tag.lower()]  # Return with correct capitalisation
        # No whitelist match — return first cleaned tag capitalised nicely
        return cleaned[0].title()

    return cleaned[0].title()


# ---------------------------------------------------------------------------
# Core processing
# ---------------------------------------------------------------------------

def load_whitelist(path: Path) -> set[str]:
    """Load a genre whitelist file, ignoring comment lines."""
    genres = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                genres.add(line)
    return genres


def process_library(
    root: Path,
    api_key: str,
    dry_run: bool,
    treat_unknown: bool,
    whitelist: set[str] | None,
    log_path: Path | None,
    rate_limit: float = 0.25,  # seconds between API calls (max 4/sec for Last.fm)
):
    handlers = [logging.StreamHandler(sys.stdout)]
    if log_path:
        handlers.append(logging.FileHandler(log_path, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=handlers)
    log = logging.getLogger()

    mode_label = "[DRY RUN] " if dry_run else ""
    log.info("=" * 70)
    log.info(f"  {mode_label}Last.fm Genre Fetcher")
    log.info(f"  Root: {root}")
    if whitelist:
        log.info(f"  Whitelist: {len(whitelist)} approved genres")
    log.info("=" * 70)

    total = 0
    filled = 0
    skipped = 0
    no_result = 0
    api_calls = 0

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        folder = Path(dirpath)

        music_files = [
            folder / f for f in sorted(filenames)
            if Path(f).suffix.lower() in SUPPORTED_EXTENSIONS
            and not f.startswith("._")
        ]

        if not music_files:
            continue

        for filepath in music_files:
            total += 1
            current_genre = get_tag(filepath, "genre")

            if not is_missing(current_genre, treat_unknown):
                continue  # Already has a genre, skip

            artist = get_tag(filepath, "artist")
            title = get_tag(filepath, "title")
            album = get_tag(filepath, "album")

            if not artist:
                log.info(f"\n  ⚠  No artist tag — cannot look up:")
                log.info(f"     {filepath.name}")
                no_result += 1
                continue

            display = f"{artist} — {title or filepath.stem}"
            log.info(f"\n  🔍 Looking up: {display}")

            # Try track-level tags first, fall back to artist-level
            tags = []
            if title:
                tags = get_lastfm_track_tags(artist, title, api_key)
                api_calls += 1
                time.sleep(rate_limit)

            if not tags:
                log.info(f"     No track tags, trying artist tags...")
                tags = get_lastfm_artist_tags(artist, api_key)
                api_calls += 1
                time.sleep(rate_limit)

            genre = pick_best_tag(tags, whitelist)

            if not genre:
                log.info(f"     ✗ No usable genre found on Last.fm")
                no_result += 1
                continue

            log.info(f"     Genre found: \"{genre}\"")

            if dry_run:
                log.info(f"     {mode_label}Would write to: {filepath.name}")
                filled += 1
            else:
                success = set_genre(filepath, genre)
                if success:
                    log.info(f"     ✓ Written to: {filepath.name}")
                    filled += 1
                else:
                    log.info(f"     ✗ Write failed: {filepath.name}")
                    skipped += 1

    log.info("\n" + "=" * 70)
    log.info("  SUMMARY")
    log.info("=" * 70)
    log.info(f"  Total tracks scanned:         {total}")
    log.info(f"  Tracks {'that would be ' if dry_run else ''}filled:  {filled}")
    log.info(f"  Tracks with no Last.fm result:{no_result}")
    log.info(f"  Write failures:               {skipped}")
    log.info(f"  API calls made:               {api_calls}")
    if dry_run:
        log.info("")
        log.info("  This was a DRY RUN — no files were modified.")
        log.info("  Remove --dry-run to apply changes.")
    log.info("=" * 70)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Fetch missing genres from Last.fm and write them to music files."
    )
    parser.add_argument("library", type=str, help="Path to your music library")
    parser.add_argument("--api-key", type=str, default=API_KEY, help="Last.fm API key")
    parser.add_argument("--dry-run", action="store_true", help="Show changes without writing")
    parser.add_argument("--treat-unknown-as-missing", action="store_true",
                        help="Also replace tracks tagged 'Unknown'")
    parser.add_argument("--whitelist", type=str, default=None,
                        help="Path to genres.txt whitelist file")
    parser.add_argument("--log", type=str, default=None, help="Path to save log file")

    args = parser.parse_args()

    if not args.api_key:
        print("ERROR: No Last.fm API key provided.")
        print("Get a free key at: https://www.last.fm/api/account/create")
        print("Then use: --api-key YOUR_KEY")
        sys.exit(1)

    root = Path(args.library).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        print(f"ERROR: '{root}' is not a valid directory.")
        sys.exit(1)

    whitelist = None
    if args.whitelist:
        wl_path = Path(args.whitelist).expanduser().resolve()
        if wl_path.exists():
            whitelist = load_whitelist(wl_path)
            print(f"Loaded whitelist with {len(whitelist)} genres.")
        else:
            print(f"WARNING: Whitelist file not found at {wl_path}, ignoring.")

    log_path = Path(args.log).expanduser().resolve() if args.log else None

    process_library(
        root=root,
        api_key=args.api_key,
        dry_run=args.dry_run,
        treat_unknown=args.treat_unknown_as_missing,
        whitelist=whitelist,
        log_path=log_path,
    )


if __name__ == "__main__":
    main()
