"""Freeze the desktop app's Python service and smoke-test it over its stdio protocol."""

import json
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import distribution
from pathlib import Path

from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]


def runtime_distributions():
    pending = [("papercraft", frozenset())]
    visited = set()
    found = {}
    while pending:
        name, extras = pending.pop()
        key = (name.lower().replace("_", "-"), extras)
        if key in visited:
            continue
        visited.add(key)
        dist = distribution(name)
        found[dist.metadata["Name"]] = dist
        for raw in dist.requires or []:
            requirement = Requirement(raw)
            if requirement.marker is None or any(
                requirement.marker.evaluate({"extra": extra}) for extra in {"", *extras}
            ):
                pending.append((requirement.name, frozenset(requirement.extras)))
    return found


def collect_licenses():
    # Preserve license files supplied with all installed runtime distributions.
    licenses = ROOT / "build" / "licenses"
    shutil.rmtree(licenses, ignore_errors=True)
    licenses.mkdir(parents=True)
    for name, dist in runtime_distributions().items():
        for entry in dist.files or []:
            if any(word in str(entry).lower() for word in ("license", "copying", "notice")):
                source = Path(dist.locate_file(entry))
                if source.is_file():
                    destination = licenses / name / str(entry).replace("..", "_")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(source.read_bytes())


def smoke_test(executable):
    with tempfile.TemporaryDirectory(prefix="papercraft-service-") as data:
        process = subprocess.Popen(
            [str(executable), "--data-dir", data],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        try:
            assert json.loads(process.stdout.readline())["event"] == "ready"
            # Each call loads a different part of the frozen dependency tree.
            calls = ["app.paths", "ai.list", "connectors.get", "review.state", "map.state"]
            for number, method in enumerate(calls, 1):
                process.stdin.write(json.dumps({"id": number, "method": method}) + "\n")
            process.stdin.flush()
            replies = {}
            while len(replies) < len(calls):
                message = json.loads(process.stdout.readline())
                if "id" in message:
                    replies[message["id"]] = message
            failed = {calls[i - 1]: r["error"] for i, r in replies.items() if "error" in r}
            assert not failed, failed
            from papercraft.ocr import recognize  # noqa: F401 - source tree sanity
        finally:
            process.stdin.close()
            process.wait(30)


def main():
    collect_licenses()
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(ROOT / "build" / "service-dist"),
            "--workpath",
            str(ROOT / "build" / "service-work"),
            str(ROOT / "packaging" / "service.spec"),
        ],
        cwd=ROOT,
        check=True,
    )
    name = "papercraft-service.exe" if sys.platform == "win32" else "papercraft-service"
    executable = ROOT / "build" / "service-dist" / "papercraft-service" / name
    smoke_test(executable)
    print(f"Built and smoke-tested: {executable}")


if __name__ == "__main__":
    main()
