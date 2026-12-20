import threading

import pytest

from papercraft.backend import Service, UserError
from papercraft.recommendations import recommendations
from papercraft.references import DiscoveryError, MetadataResolver

RANKED = """
1. [ID=first] **Sparse Approaches** (https://www.alphaxiv.org/abs/2301.00001v3)
First published: 2023-01-01, 5 votes
Abstract preview: A short preview.

2. [ID=2301.00001] Duplicate
3. [ID=hep-th/9901001] [An older work](https://example.org/untrusted)
Published: 1999-01-01
Abstract: A second preview.
"""


def test_ranked_metadata_and_fallback(monkeypatch):
    def batch(path, params, provider):
        assert provider == "arxiv"
        assert path == "/api/query"
        assert params == {"id_list": "2301.00001,hep-th/9901001", "max_results": 2}
        return {
            "_xml": """
            <feed xmlns="http://www.w3.org/2005/Atom">
              <entry>
                <id>http://arxiv.org/abs/2301.00001v2</id>
                <title>Canonical title</title><summary>Full abstract</summary>
                <author><name>First Last</name></author>
                <published>2023-01-01T00:00:00Z</published>
              </entry>
            </feed>
            """
        }

    monkeypatch.setattr(MetadataResolver, "optional_request", staticmethod(batch))
    first, second = recommendations(RANKED, MetadataResolver)
    assert first.title == "Canonical title" and first.authors == "First Last"
    assert first.abstract == "Full abstract"
    assert second.doi == "10.48550/arxiv.hep-th/9901001"
    assert second.year == "1999" and second.abstract == "A second preview."
    assert second.preview_url == "https://arxiv.org/pdf/hep-th/9901001"
    assert second.title == "An older work"


def test_empty_and_bad_responses():
    assert recommendations("No relevant papers were found.", None) == []
    with pytest.raises(DiscoveryError):
        recommendations("[ID=unknown] Missing a valid link", None)
    with pytest.raises(DiscoveryError):
        recommendations("quota exhausted", None)


def test_history_is_bounded_and_review_scoped(tmp_path, monkeypatch):
    monkeypatch.setattr(MetadataResolver, "optional_request", lambda *_a, **_kw: None)
    done = threading.Event()
    replies = []

    def emit(event, data):
        if event == "job.done":
            replies.append(data)
            done.set()

    service = Service(tmp_path / "data", emit)
    service.set_root(tmp_path)
    review = service.reviews.current
    for i in range(13):
        done.clear()
        service.rpc_review_recommendations(review, service.root, {"question": str(i)}, RANKED)
        assert done.wait(5)
        assert not replies[-1]["error"]
    runs = service.rpc_review_discoveries(review)
    assert len(runs) == 12
    assert runs[0]["search"]["question"] == "12"
    assert runs[-1]["search"]["question"] == "1"
    first = runs[0]["results"][0]
    assert first["abstract"] == "A short preview."
    assert first["title"] == "Sparse Approaches"
    assert not service.reviews.members
    added = service.rpc_review_add([first], review=review)
    service.rpc_review_update(added["ids"], decision="Included")
    assert len(service.rpc_review_discoveries(review, remove=runs[0]["id"])) == 11
    other = service.rpc_review_create("Another")["current"]
    assert not service.rpc_review_discoveries(other)
    with pytest.raises(UserError):
        service.rpc_review_add([first], review=review)
    with pytest.raises(UserError):
        service.rpc_review_discoveries(review)
    assert service.rpc_review_select(review)["entries"][0]["decision"] == "Included"
    assert len(service.rpc_review_discoveries(review)) == 11
