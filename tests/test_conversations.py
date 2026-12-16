from papercraft.ai import ChatStore


def test_migrates_legacy_conversations_once_without_losing_sources(library):
    store = ChatStore(library)
    store.append("/first.pdf", {"question": "First question", "answer": "First answer"})
    store.append("library:/second", {"question": "Second question", "answer": "Second answer"})
    store.save_sources("/first.pdf", ["/first.pdf", "/another.pdf"])
    recovered = ChatStore(library)
    assert {c["id"] for c in recovered.conversations()} == {"/first.pdf", "library:/second"}
    assert recovered.conversation("/first.pdf")["title"] == "First question"
    assert recovered.sources("/first.pdf") == ["/another.pdf", "/first.pdf"]
    recovered.rename_conversation("/first.pdf", "My title")
    again = ChatStore(library)
    assert len(again.conversations()) == 2
    assert again.conversation("/first.pdf")["title"] == "My title"
    assert again.turns("library:/second")[0]["answer"] == "Second answer"
