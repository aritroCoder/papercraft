from dataclasses import replace

import pytest

from papercraft.indexing import index_folder
from papercraft.library import Library, Paper


def test_upgrade_legacy_library_keeps_reader_state(library):
    paper = Paper("/papers/one.pdf", "A paper")
    library.upsert("/papers", paper)
    library.set_reader_state(paper.path, notes="Keep my notes", bookmarked=True, page=4)
    with library.connect() as db:
        db.executescript("DROP TABLE paper_tags; DROP TABLE tags; PRAGMA user_version=1;")
    reopened = Library(library.path)
    result = reopened.get(paper.path)
    assert (result.notes, result.bookmarked, result.page, result.tags) == (
        "Keep my notes",
        True,
        4,
        (),
    )
    tag = reopened.save_tag("Methods", "#6292C9")
    reopened.set_paper_tags(paper.path, [tag.id])
    assert Library(library.path).get(paper.path).tags == (tag,)


def test_tags_survive_reindex_removal_return_and_overlapping_roots(library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    child = root / "sub"
    path = make_pdf(child / "one.pdf")
    index_folder(library, root)
    index_folder(library, child)
    tags = [library.save_tag("Methods", "#6292c9"), library.save_tag("To read", "#ca8b59")]
    library.set_paper_tags(str(path), [t.id for t in tags])
    library.set_reader_state(str(path), notes="A note", bookmarked=True, page=2)
    assert index_folder(library, root, force=True).updated == 1
    assert library.papers(str(child))[0].tags == tuple(tags)
    path.unlink()
    index_folder(library, root)
    assert library.papers(str(root)) == []
    make_pdf(path, title="A revised paper")
    index_folder(library, root)
    reopened = Library(library.path)
    paper = reopened.get(str(path))
    assert paper.title == "A revised paper"
    assert paper.tags == tuple(tags)
    assert (paper.notes, paper.bookmarked, paper.page) == ("A note", True, 2)
    renamed = reopened.save_tag("Foundations", "#ffffff", tags[0].id)
    assert reopened.papers(str(root))[0].tags == (renamed, tags[1])
    assert reopened.papers(str(child))[0].tags == (renamed, tags[1])
    assert reopened.tag_usage() == {t.id: 1 for t in tags}
    reopened.delete_tag(renamed.id)
    result = reopened.get(str(path))
    assert result.tags == (tags[1],)
    assert (result.notes, result.bookmarked, result.page) == ("A note", True, 2)


def test_tag_validation_uniqueness_and_atomic_assignments(library):
    tag = library.save_tag("  Straße  ", "#AABBCC")
    assert (tag.name, tag.color) == ("Straße", "#aabbcc")
    with pytest.raises(ValueError, match="already exists"):
        library.save_tag("STRASSE", "#112233")
    for name, color in [
        (" ", "#112233"),
        ("a" * 81, "#112233"),
        ("a\nb", "#112233"),
        ("valid", "red"),
        ("valid", "#abc"),
        ("valid", "#12345678"),
    ]:
        with pytest.raises(ValueError):
            library.save_tag(name, color)
    another = library.save_tag("Methods", "#123456")
    with pytest.raises(ValueError, match="already exists"):
        library.save_tag("strasse", "#112233", another.id)
    with pytest.raises(ValueError, match="no longer exists"):
        library.save_tag("Missing", "#112233", 9999)
    paper = Paper("/one.pdf", "One")
    library.upsert("/", paper)
    library.set_paper_tags(paper.path, [tag.id, tag.id])
    assert library.get(paper.path).tags == (tag,)
    with pytest.raises(ValueError, match="no longer exists"):
        library.set_paper_tags(paper.path, [another.id, 9999])
    assert library.get(paper.path).tags == (tag,)
    with pytest.raises(ValueError, match="no longer in"):
        library.set_paper_tags("/absent.pdf", [])
    library.set_paper_tags(paper.path, [])
    assert library.get(paper.path).tags == ()


def test_no_fixed_tag_limit_and_root_isolation(library):
    tags = [library.save_tag(f"Tag {i:03}", "#123456") for i in range(125)]
    paper = Paper("/one.pdf", "One")
    library.upsert("/a", paper)
    library.upsert("/b", replace(paper, path="/two.pdf"))
    library.set_paper_tags(paper.path, [t.id for t in tags])
    assert library.get(paper.path).tags == tuple(tags)
    assert library.papers("/a")[0].tags == tuple(tags)
    assert library.papers("/b")[0].tags == ()
    assert len(Library(library.path).tags()) == 125
