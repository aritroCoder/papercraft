"""Entry point used by PyInstaller (absolute imports also work when frozen)."""

from papercraft.app import main

raise SystemExit(main())
