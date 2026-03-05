#!/usr/bin/env python3
"""
fill_genres.py — Album Genre Propagation Script
================================================
Scans a music library and fills in missing genres on tracks by
borrowing the most common genre from other tracks in the same album folder.

Supports: MP3, FLAC, M4A/AAC, OGG, OPUS, WMA, WAV

USAGE:
    # Dry run first — shows what WOULD change, writes nothing:
    python fill_genres.py /path/to/your/music --dry-run

    # Live run — actually writes the tags:
    python fill_genres.py /path/to/your/music

    # Live run with a detailed log file:
    python fill_genres.py /path/to/your/music --log changes.log

    # Only fill truly empty genres (skip tracks tagged "Unknown"):
    python fill_genres.py /path/to/your/music --treat-unknown-as-missing

REQUIREMENTS:
    pip install mutagen
"""

import os
import sys
import argparse
import logging
from collections import Counter
from pathlib import Path

try:
    from mutagen import File as MutagenFile
    from mutagen.mp3 import MP3
    from mutagen.flac import FLAC
    from mutagen.mp4 import MP4
    from mutagen.oggvorbis import OggVorbis
    from mutagen.oggopus import OggOpus
    from mutagen.asf import ASF
    from mutagen.id3 import TCON
except ImportError:
    print("ERROR: mutagen is not installed.")
    print("Install it with:  pip install mutagen")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Supported file extensions
# ---------------------------------------------------------------------------
SUPPORTED_EXTENSIONS = {
    ".mp3", ".flac", ".m4a", ".aac", ".ogg",
    ".opus", ".wma", ".wav", ".aiff", ".aif"
}


# ---------------------------------------------------------------------------
# Genre read/write helpers per format
# ---------------------------------------------------------------------------

def detect_audio(filepath: Path):
    """
    Detect the real format of an audio file by its content, not its extension.
    Returns a mutagen audio object of the correct type, or None if unreadable.
    """
    # Try each format in order — mutagen will raise if the file isn't that format
    attempts = [FLAC, MP4, OggVorbis, OggOpus, ASF]
    for format_class in attempts:
        try:
            return format_class(filepath), format_class
        except Exception:
            continue

    # Fall back to generic mutagen (handles MP3, WAV, AIFF etc.)
    try:
        audio = MutagenFile(filepath, easy=True)
        if audio is not None:
            return audio, None  # None signals "use easy interface"
    except Exception:
        pass

    return None, None


def get_genre(filepath: Path) -> str | None:
    """Return the genre string for a file, or None if missing/empty."""
    try:
        audio, format_class = detect_audio(filepath)
        if audio is None:
            return None

        if format_class == FLAC:
            genres = audio.get("genre", [])
        elif format_class == MP4:
            genres = audio.tags.get("\xa9gen", []) if audio.tags else []
        elif format_class in (OggVorbis, OggOpus):
            genres = audio.get("genre", [])
        elif format_class == ASF:
            raw = audio.get("WM/Genre", [])
            genres = [str(g) for g in raw]
        else:
            # Easy interface (MP3, WAV, etc.)
            genres = audio.get("genre", [])

        if genres:
            genre = genres[0].strip()
            return genre if genre else None
        return None

    except Exception:
        return None


def set_genre(filepath: Path, genre: str) -> bool:
    """Write a genre tag to a file. Returns True on success."""
    try:
        audio, format_class = detect_audio(filepath)
        if audio is None:
            logging.warning(f"  Could not open: {filepath.name}")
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
            # Easy interface (MP3, WAV, etc.)
            audio["genre"] = [genre]

        audio.save()
        return True

    except Exception as e:
        logging.warning(f"  Could not write to {filepath.name}: {e}")
        return False


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------

def is_missing(genre: str | None, treat_unknown_as_missing: bool) -> bool:
    """Determine whether a genre value counts as 'missing'."""
    if genre is None:
        return True
    if treat_unknown_as_missing and genre.lower() in ("unknown", ""):
        return True
    return False


def scan_folder(folder: Path) -> dict:
    """
    Scan a single folder for music files.
    Returns a dict with:
      - 'files': list of Path objects
      - 'genres': dict of {Path: genre_or_None}
    """
    files = [
        f for f in folder.iterdir()
        if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    genres = {f: get_genre(f) for f in files}
    return {"files": files, "genres": genres}


def pick_genre(genres: dict, treat_unknown_as_missing: bool) -> str | None:
    """
    From a dict of {path: genre}, pick the best genre to propagate.
    Uses the most common non-missing genre.
    """
    present = [
        g for g in genres.values()
        if not is_missing(g, treat_unknown_as_missing)
    ]
    if not present:
        return None
    counter = Counter(present)
    return counter.most_common(1)[0][0]


def process_library(
    root: Path,
    dry_run: bool,
    treat_unknown_as_missing: bool,
    log_path: Path | None
):
    """Walk the library and propagate genres within album folders."""

    # Set up logging
    handlers = [logging.StreamHandler(sys.stdout)]
    if log_path:
        handlers.append(logging.FileHandler(log_path, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
        handlers=handlers
    )

    log = logging.getLogger()

    # Summary counters
    total_folders = 0
    folders_with_mixed = 0
    tracks_filled = 0
    tracks_skipped = 0
    folders_no_genre = 0

    mode_label = "[DRY RUN] " if dry_run else ""
    log.info("=" * 70)
    log.info(f"  {mode_label}Album Genre Propagation")
    log.info(f"  Root: {root}")
    log.info("=" * 70)

    # Walk every directory in the library
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()  # Process alphabetically
        folder = Path(dirpath)

        music_files = [
            folder / f for f in filenames
            if Path(f).suffix.lower() in SUPPORTED_EXTENSIONS
            and not f.startswith("._")  # skip macOS resource fork files
        ]

        if not music_files:
            continue

        total_folders += 1
        genres = {f: get_genre(f) for f in music_files}

        present = {
            f: g for f, g in genres.items()
            if not is_missing(g, treat_unknown_as_missing)
        }
        missing = {
            f: g for f, g in genres.items()
            if is_missing(g, treat_unknown_as_missing)
        }

        # Skip folders where all tracks already have genres
        if not missing:
            continue

        # Folder has no genre info at all — can't help
        if not present:
            folders_no_genre += 1
            log.info(f"\n  ⚠  No genre data at all — skipping:")
            log.info(f"     {folder}")
            continue

        # Mixed folder — some have genres, some don't
        folders_with_mixed += 1
        fill_with = pick_genre(genres, treat_unknown_as_missing)

        log.info(f"\n  📁 {folder}")
        log.info(f"     Genre to propagate: \"{fill_with}\"")
        log.info(f"     Tracks needing genre: {len(missing)} / {len(music_files)}")

        for filepath in sorted(missing.keys()):
            if dry_run:
                log.info(f"     {mode_label}Would fill: {filepath.name}")
                tracks_filled += 1
            else:
                success = set_genre(filepath, fill_with)
                if success:
                    log.info(f"     ✓ Filled:  {filepath.name}")
                    tracks_filled += 1
                else:
                    log.info(f"     ✗ Failed:  {filepath.name}")
                    tracks_skipped += 1

    # Final summary
    log.info("\n" + "=" * 70)
    log.info("  SUMMARY")
    log.info("=" * 70)
    log.info(f"  Folders scanned:              {total_folders}")
    log.info(f"  Folders with mixed genres:    {folders_with_mixed}")
    log.info(f"  Folders with no genre at all: {folders_no_genre}")
    log.info(f"  Tracks {'that would be ' if dry_run else ''}filled:  {tracks_filled}")
    if not dry_run:
        log.info(f"  Tracks failed:                {tracks_skipped}")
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
        description="Fill missing genres on album tracks using sibling track genres."
    )
    parser.add_argument(
        "library",
        type=str,
        help="Path to your music library root folder"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would change without writing any tags"
    )
    parser.add_argument(
        "--treat-unknown-as-missing",
        action="store_true",
        help="Also replace tracks tagged 'Unknown' with the album genre"
    )
    parser.add_argument(
        "--log",
        type=str,
        default=None,
        help="Path to write a log file of all changes"
    )

    args = parser.parse_args()
    root = Path(args.library).expanduser().resolve()

    if not root.exists() or not root.is_dir():
        print(f"ERROR: '{root}' is not a valid directory.")
        sys.exit(1)

    log_path = Path(args.log).expanduser().resolve() if args.log else None

    process_library(
        root=root,
        dry_run=args.dry_run,
        treat_unknown_as_missing=args.treat_unknown_as_missing,
        log_path=log_path
    )


if __name__ == "__main__":
    main()
