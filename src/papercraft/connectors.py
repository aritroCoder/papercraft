"""Connector preferences, OS-backed credentials, and optional external tools."""

import json
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

import httpx

from papercraft.ai import ChatError
from papercraft.ocr import check_cancelled


@dataclass
class Connector:
    id: str = "tavily"
    enabled: bool = False
    session_only: bool = False


class ConnectorStore:
    def __init__(self, library, vault):
        self.library, self.vault = library, vault
        self.session_secrets = {}
        with library.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS connectors (id TEXT PRIMARY KEY, data TEXT NOT NULL)"
            )

    def get(self, identifier="tavily"):
        with self.library.connect() as db:
            row = db.execute("SELECT data FROM connectors WHERE id=?", (identifier,)).fetchone()
        return Connector(**json.loads(row[0])) if row else Connector(id=identifier)

    def exists(self, identifier):
        with self.library.connect() as db:
            return (
                db.execute("SELECT 1 FROM connectors WHERE id=?", (identifier,)).fetchone()
                is not None
            )

    @staticmethod
    def credential_id(identifier):
        return f"connector:{identifier}"

    def credentials(self, connector):
        if connector.session_only:
            return self.session_secrets.get(connector.id, {})
        if not self.exists(connector.id):
            return {}
        return self.vault.get(self.credential_id(connector.id))

    def save(self, connector, api_key=""):
        if connector.id != "tavily":
            raise ChatError("Unknown connector.")
        previous = self.get(connector.id)
        key = api_key.strip()
        migrate = connector.session_only != previous.session_only
        if not connector.enabled and not key and not migrate and not self.exists(connector.id):
            return
        if connector.enabled or key or migrate:
            if not key:
                key = self.credentials(previous).get("api_key", "")
            if connector.enabled and not key:
                raise ChatError("Enter a Tavily API key before enabling web search.")
            if connector.session_only:
                if not previous.session_only and self.exists(connector.id):
                    self.vault.delete(self.credential_id(connector.id))
                self.session_secrets[connector.id] = {"api_key": key} if key else {}
            else:
                if key:
                    self.vault.set(self.credential_id(connector.id), {"api_key": key})
                self.session_secrets.pop(connector.id, None)
        with self.library.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO connectors VALUES (?,?)",
                (
                    connector.id,
                    json.dumps(asdict(connector)),
                ),
            )

    def forget(self, identifier="tavily"):
        connector = self.get(identifier)
        if not connector.session_only and self.exists(identifier):
            self.vault.delete(self.credential_id(identifier))
        self.session_secrets.pop(identifier, None)
        with self.library.connect() as db:
            db.execute("DELETE FROM connectors WHERE id=?", (identifier,))

    def search(self, query, cancelled):
        check_cancelled(cancelled)
        connector = self.get()
        if not connector.enabled:
            raise ChatError("Tavily web search is disabled in Settings → Connectors.")
        key = self.credentials(connector).get("api_key", "")
        if not key:
            raise ChatError("The Tavily API key is unavailable. Enter it in Settings → Connectors.")
        return tavily_search(query, key, cancelled)


def tavily_search(query, api_key, cancelled):
    """Send only the requested query; never expose credentials or raw error bodies."""
    if not isinstance(query, str) or not query.strip():
        raise ChatError("Provide a nonempty web search query.")
    check_cancelled(cancelled)
    try:
        with httpx.Client(timeout=httpx.Timeout(30, connect=10), follow_redirects=False) as client:
            response = client.post(
                "https://api.tavily.com/search",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"query": query},
            )
        check_cancelled(cancelled)
        if response.status_code in {401, 403}:
            raise ChatError("Tavily rejected the API key. Check Settings → Connectors.")
        if response.status_code in {429, 432, 433}:
            raise ChatError(
                "Tavily's rate or account usage limit was reached. Check your Tavily account."
            )
        if not response.is_success:
            raise ChatError("Tavily search failed. Please try again later.")
        data = response.json()
    except httpx.TimeoutException:
        check_cancelled(cancelled)
        raise ChatError("Tavily search timed out. Please retry.") from None
    except httpx.HTTPError:
        check_cancelled(cancelled)
        raise ChatError("Could not reach Tavily. Check your connection and retry.") from None
    except ValueError:
        raise ChatError("Tavily returned an unreadable response. Please retry.") from None
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise ChatError("Tavily returned an unreadable response. Please retry.")
    results = []
    for result in data["results"]:
        check_cancelled(cancelled)
        if not isinstance(result, dict) or not all(
            isinstance(result.get(field), str) for field in ("title", "url", "content")
        ):
            raise ChatError("Tavily returned an unreadable result. Please retry.")
        try:
            url = urlsplit(result["url"])
            valid = url.scheme in {"https", "http"} and bool(url.hostname)
        except ValueError:
            valid = False
        if not valid:
            continue
        results.append({field: result[field] for field in ("title", "url", "content")})
    return {"query": query, "results": results}
