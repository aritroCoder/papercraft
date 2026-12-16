"""Frozen entry point for the desktop app's Python service."""

import sys

from papercraft.backend import main

if __name__ == "__main__":
    sys.exit(main())
