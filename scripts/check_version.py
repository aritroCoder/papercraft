"""Fail release jobs if the Git tag, package, and runtime version disagree."""

import os
import re
import tomllib
from pathlib import Path

from papercraft import __version__

root = Path(__file__).resolve().parents[1]
version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
tag = os.environ["RELEASE_TAG"]
if (
    not re.fullmatch(r"v\d+\.\d+\.\d+(?:-rc[1-9]\d*)?", tag)
    or tag != f"v{version}"
    or version != __version__
):
    raise SystemExit(f"Version mismatch: tag={tag}, package={version}, runtime={__version__}")
print(f"Verified release {tag}")
