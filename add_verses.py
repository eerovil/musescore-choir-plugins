#!/usr/bin/env python3
"""Give a song on the site its missing verses: see src/sing_song/add_verses.py.

    .venv/bin/python add_verses.py <slug> [--dry-run | --back]
"""
from src.sing_song.add_verses import main

if __name__ == "__main__":
    main()
