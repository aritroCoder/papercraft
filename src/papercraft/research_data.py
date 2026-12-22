"""Opt-in local AI trajectories. Only model payloads enter the recorder, never transports."""

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
import zlib
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import RLock
from uuid import uuid4

from papercraft import __version__

CURRENT = ContextVar("research_trace", default=None)
FILENAME = "papercraft-research.sqlite3"
OPTIONS = {"enabled": False, "sideChats": False, "documents": False, "activity": False}
SECRET = re.compile(
    r"authorization|password|api_?key|access_?key|secret|session_?token|bearer_?token|"
    r"access_?token|signature|cookie|credential|^token$",
    re.I,
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS trajectories (
    id TEXT PRIMARY KEY, episode TEXT, started REAL, kind TEXT, state TEXT,
    summary TEXT, payload BLOB, parent TEXT, rating INTEGER, correction TEXT, reviewed REAL
);
CREATE INDEX IF NOT EXISTS by_time ON trajectories(started);
CREATE INDEX IF NOT EXISTS by_episode ON trajectories(episode,started);
CREATE TABLE IF NOT EXISTS texts (hash TEXT PRIMARY KEY, data BLOB);
CREATE TABLE IF NOT EXISTS refs (
    trajectory TEXT REFERENCES trajectories(id) ON DELETE CASCADE,
    hash TEXT REFERENCES texts(hash), PRIMARY KEY(trajectory,hash)
);
CREATE INDEX IF NOT EXISTS by_hash ON refs(hash);
PRAGMA application_id=1346589252;
PRAGMA user_version=1;
"""


def clean(value):
    """Drop credentials, local paths, signatures and opaque provider data recursively."""
    if isinstance(value, dict):
        if "redactedContent" in value:
            return {"redacted": True}
        return {
            key: clean(item)
            for key, item in value.items()
            if key != "path" and not SECRET.search(str(key).replace("-", ""))
        }
    if isinstance(value, (list, tuple)):
        return [clean(item) for item in value]
    if isinstance(value, bytes):
        return None
    return value


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def pack(record):
    # Intern repeated page text and large prompts without interpreting user JSON as pointers.
    texts = {}

    def visit(value):
        if isinstance(value, str) and len(value) >= 1024:
            raw = value.encode()
            key = hashlib.sha256(raw).hexdigest()
            if key not in texts:
                texts[key] = zlib.compress(raw)
            return {"$text": key}
        if isinstance(value, dict):
            pairs = {k: visit(v) for k, v in value.items()}
            return {"$object": pairs} if "$text" in pairs or "$object" in pairs else pairs
        if isinstance(value, list):
            return [visit(v) for v in value]
        return value

    return zlib.compress(encode(visit(clean(record)))), texts


def unpack(db, row):
    def visit(value):
        if isinstance(value, dict):
            if "$text" in value:
                data = db.execute(
                    "SELECT data FROM texts WHERE hash=?", (value["$text"],)
                ).fetchone()
                return zlib.decompress(data[0]).decode()
            return {k: visit(v) for k, v in value.get("$object", value).items()}
        if isinstance(value, list):
            return [visit(v) for v in value]
        return value

    result = visit(json.loads(zlib.decompress(row["payload"])))
    result["parent_trajectory_id"] = row["parent"]
    result["feedback"] = {k: row[k] for k in ("rating", "correction", "reviewed")}
    return result


class Trace:
    """One job. Keep initial context once, then ordered assistant/tool deltas per step."""

    def __init__(self, store, config, kind, connection, episode, metadata):
        self.store = store
        self.config = config
        self.steps = []
        self.id = uuid4().hex
        self.record = {
            "schema_version": 1,
            "app_version": __version__,
            "trajectory_id": self.id,
            "episode_id": episode or self.id,
            "started": time.time(),
            "kind": kind,
            "collection": {k: config[k] for k in OPTIONS},
            "training_eligible": None,
            "rewards": {},
            "steps": self.steps,
            **metadata,
        }
        if connection:
            self.record["model"] = {
                "provider": "bedrock",
                "id": connection.model,
                "region": connection.region,
                "max_iterations": connection.max_iterations,
            }

    def request(self, body):
        if not self.steps:
            # The loop appends messages and changes system instructions on the last iteration.
            self.record["request"] = {**body, "messages": list(body["messages"])}
            self.record["request"].pop("system", None)
        self.steps.append(
            {
                "iteration": len(self.steps) + 1,
                "started": time.time(),
                "system": list(body.get("system", [])),
                "retries": [],
                "partial": [],
            }
        )

    def response(self, result):
        step = self.steps[-1]
        usage = result.get("usage") or {}
        step.update(
            finished=time.time(),
            partial=step["partial"][:-1],
            message=result.get("output", {}).get("message"),
            stop_reason=result.get("stopReason"),
            usage=usage,
            reasoning_tokens=usage.get("reasoningTokens"),
            metrics=result.get("metrics"),
            additional_fields=result.get("additionalModelResponseFields"),
        )

    def tools(self, calls, execute):
        # Preallocate in model order. Each worker owns one slot, even on cancellation.
        results = [{"id": call["toolUseId"]} for call in calls]
        self.steps[-1]["tools"] = results

        def run(pair):
            call, slot = pair
            slot["started"] = time.time()
            try:
                result = execute(call)
                slot["result"] = result
                return result
            finally:
                slot["finished"] = time.time()

        return run, zip(calls, results, strict=True)

    def sources(self, tools):
        documents = []
        for key, text in tools.cache.items():
            paper = tools.papers[key]
            info = {
                "paper_id": key,
                "title": paper.title,
                "doi": paper.doi,
                "version": tools.stamps.get(key),
                "ocr_pages": text.ocr_pages,
                "limited": text.limited,
                "encrypted": text.encrypted,
                "license": None,
            }
            if (
                self.config["documents"]
                and not text.encrypted
                and not tools.passwords.get(paper.path)
            ):
                info["pages"] = text.pages
            documents.append(info)
        self.record["documents"] = documents
        self.record["tool_activity"] = tools.events

    @contextmanager
    def capture(self, cancelled=None):
        token = CURRENT.set(self)
        state = "complete"
        try:
            yield
        except Exception as exc:
            state = "error"
            # Provider exceptions can contain sensitive payloads. Only save safe categories.
            self.record["error_type"] = type(exc).__name__
            self.record["error_code"] = getattr(exc, "code", None)
            raise
        finally:
            CURRENT.reset(token)
            if cancelled is not None and cancelled.is_set():
                state = "cancelled"
            self.record.update(state=state, finished=time.time())
            self.store.save(self)


@contextmanager
def recording(trace, cancelled=None):
    if trace is None:
        yield
    else:
        with trace.capture(cancelled):
            yield


@contextmanager
def database(path, create=False):
    if path.is_symlink():
        raise ValueError("Choose a folder without a linked research database.")
    if create and not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        if create and not path.stat().st_size:
            db.executescript(SCHEMA)
        if (
            db.execute("PRAGMA application_id").fetchone()[0] != 1346589252
            or db.execute("PRAGMA user_version").fetchone()[0] != 1
        ):
            raise ValueError("This folder contains an incompatible research database.")
        with db:
            yield db


def reclaim(db):
    db.execute("DELETE FROM texts WHERE NOT EXISTS (SELECT 1 FROM refs WHERE hash=texts.hash)")


class ResearchData:
    def __init__(self, folder, prefs, emit):
        self.default = str((folder / "research-data").absolute())
        self.prefs = prefs
        self.emit = emit
        self.lock = RLock()
        self.config = {
            **OPTIONS,
            "folder": self.default,
            "days": 0,
            "limitMB": 0,
            **prefs.get("researchData", {}),
        }
        self.error = ""

    @property
    def path(self):
        return Path(self.config["folder"]) / FILENAME

    def configure(self, changes):
        with self.lock:
            values = {**self.config, **changes}
            for key, value in changes.items():
                if key in OPTIONS and type(value) is bool:
                    continue
                if key in ("days", "limitMB") and type(value) is int and 0 <= value <= 1000000:
                    continue
                if key == "folder" and isinstance(value, str) and Path(value).is_absolute():
                    values[key] = str(Path(value).resolve())
                    continue
                raise ValueError("Invalid research data setting.")
            if values["enabled"] or "folder" in changes:
                folder = Path(values["folder"])
                try:
                    if str(folder) == self.default:
                        folder.mkdir(mode=0o700, exist_ok=True)
                    with tempfile.TemporaryFile(dir=folder):
                        pass
                    path = folder / FILENAME
                    if values["enabled"] or path.exists():
                        with database(path, create=values["enabled"]) as db:
                            db.execute("BEGIN IMMEDIATE")
                except (OSError, sqlite3.Error) as exc:
                    raise ValueError("Choose a writable local research data folder.") from exc
            self.prefs.update(researchData=values)
            self.config = values
            self.error = ""
            return self.status()

    def begin(self, kind, connection=None, episode=None, **metadata):
        config = self.config
        if config["enabled"] is not True:
            return None
        if kind == "side_chat" and not config["sideChats"]:
            return None
        if kind == "activity" and not config["activity"]:
            return None
        return Trace(self, config, kind, connection, episode, metadata)

    def save(self, trace):
        try:
            if trace.config is not self.config:
                return
            record = trace.record
            payload, texts = pack(record)
            with self.lock:
                # A settings change, disable/re-enable or deletion invalidates in-flight jobs.
                if trace.config is not self.config:
                    return
                with database(self.path) as db:
                    parent = db.execute(
                        "SELECT id FROM trajectories WHERE episode=? AND kind=? "
                        "ORDER BY started DESC LIMIT 1",
                        (record["episode_id"], record["kind"]),
                    ).fetchone()
                    db.execute(
                        "INSERT INTO trajectories(id,episode,started,kind,state,summary,payload,"
                        "parent) VALUES (?,?,?,?,?,?,?,?)",
                        (
                            trace.id,
                            record["episode_id"],
                            record["started"],
                            record["kind"],
                            record["state"],
                            (record.get("query") or record.get("action", ""))[:120],
                            payload,
                            parent[0] if parent else None,
                        ),
                    )
                    db.executemany("INSERT OR IGNORE INTO texts VALUES (?,?)", texts.items())
                    db.executemany("INSERT INTO refs VALUES (?,?)", ((trace.id, k) for k in texts))
                    self.prune(db)
                self.error = ""
        except Exception:
            if trace.config is self.config:
                self.error = "Could not save research data. Check the folder and storage limits."
                self.emit("research.error", self.error)
        else:
            self.emit("research.changed", {})

    def prune(self, db):
        if days := self.config["days"]:
            db.execute("DELETE FROM trajectories WHERE started < ?", (time.time() - days * 86400,))
            reclaim(db)
        if limit := self.config["limitMB"]:
            while self.size(db) > limit * 1024 * 1024:
                if db.execute("SELECT count(*) FROM trajectories").fetchone()[0] <= 1:
                    raise ValueError("Record exceeds storage limit.")
                db.execute(
                    "DELETE FROM trajectories WHERE id=(SELECT id FROM trajectories "
                    "ORDER BY started LIMIT 1)"
                )
                reclaim(db)

    @staticmethod
    def size(db):
        return db.execute(
            "SELECT coalesce(sum(length(payload)+coalesce(length(CAST(correction AS BLOB)),0)),0)"
            "+(SELECT coalesce(sum(length(data)),0) FROM texts) FROM trajectories"
        ).fetchone()[0]

    def status(self, offset=0):
        with self.lock:
            result = {
                **self.config,
                "defaultFolder": self.default,
                "error": self.error,
                "count": 0,
                "bytes": 0,
                "items": [],
                "path": str(self.path),
            }
            try:
                if self.path.exists():
                    with database(self.path) as db:
                        result["count"] = db.execute(
                            "SELECT count(*) FROM trajectories"
                        ).fetchone()[0]
                        result["bytes"] = self.path.stat().st_size
                        result["items"] = [
                            dict(row)
                            for row in db.execute(
                                "SELECT id,episode,kind,started,state,summary,rating "
                                "FROM trajectories "
                                "ORDER BY started DESC LIMIT 20 OFFSET ?",
                                (offset,),
                            )
                        ]
                elif self.config["enabled"] and not self.error:
                    result["error"] = "Research database missing. Choose a folder to resume."
            except (OSError, ValueError, sqlite3.Error):
                result["error"] = "Cannot open the research database in this folder."
            return result

    def read(self, id):
        with self.lock, database(self.path) as db:
            row = db.execute("SELECT * FROM trajectories WHERE id=?", (id,)).fetchone()
            if not row:
                raise ValueError("Research record unavailable.")
            return unpack(db, row)

    def feedback(self, id, rating, correction):
        with self.lock, database(self.path) as db:
            if not self.config["enabled"]:
                raise ValueError("Research data collection is off.")
            if rating not in (None, -1, 1) or not isinstance(correction, str):
                raise ValueError("Invalid feedback.")
            if not db.execute(
                "UPDATE trajectories SET rating=?, correction=?, reviewed=? WHERE id=?",
                (rating, correction.strip() or None, time.time(), id),
            ).rowcount:
                raise ValueError("Research record unavailable.")
            if self.config["limitMB"] and self.size(db) > self.config["limitMB"] * 1024 * 1024:
                raise ValueError("Feedback exceeds the storage limit.")

    def delete(self, episode=None):
        with self.lock:
            with database(self.path) as db:
                if episode is None:
                    db.execute("DELETE FROM trajectories")
                else:
                    db.execute("DELETE FROM trajectories WHERE episode=?", (episode,))
                reclaim(db)
            self.config = self.config.copy()
            with database(self.path) as db:
                db.execute("VACUUM")
            return self.status()

    def export(self, path):
        target = Path(path)
        if target.suffix.lower() != ".jsonl" or not target.is_absolute():
            raise ValueError("Choose a JSONL file.")
        with self.lock, database(self.path) as db:
            fd, tmp = tempfile.mkstemp(dir=target.parent)
            try:
                with os.fdopen(fd, "wb") as output:
                    for row in db.execute("SELECT * FROM trajectories ORDER BY started"):
                        output.write(encode(unpack(db, row)) + b"\n")
                os.replace(tmp, target)
            finally:
                Path(tmp).unlink(missing_ok=True)
