"""Freeze the desktop app's Python service and smoke-test it over its stdio protocol."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build import prepare_assets  # noqa: E402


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
    prepare_assets()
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
