from types import SimpleNamespace

import pytest

from papercraft.ai import ChatError, ChatStore, Connection
from papercraft.settings import ConnectionSettings


@pytest.mark.parametrize("session_only", [False, True])
@pytest.mark.parametrize("auth", ["api_key", "access_keys"])
def test_saved_credentials_masked_and_preserved(qtbot, library, session_only, auth):
    values, writes = {}, []

    def save(key, value):
        writes.append(key)
        values[key] = dict(value)

    vault = SimpleNamespace(
        get=lambda key: values.get(key, {}),
        set=save,
        delete=lambda key: values.pop(key, None),
    )
    store = ChatStore(library, vault)
    secrets = (
        {"api_key": "test-only-bedrock-token"}
        if auth == "api_key"
        else {"access_key": "test-access", "secret_key": "test-secret", "session_token": ""}
    )
    connection = Connection(auth=auth, model="test.model")
    store.save_connection(connection, secrets, session_only=session_only)
    # A persistent key must also reappear after restarting the store/application.
    if not session_only:
        store = ChatStore(library, vault)
    panel = ConnectionSettings(store)
    qtbot.addWidget(panel)
    for key, value in secrets.items():
        field = panel.secret_fields[key]
        assert field.text() == value
        if value:
            assert field.displayText() and value not in field.displayText()
    count = len(writes)
    panel.name.setText("Renamed")
    assert panel.save()
    assert len(writes) == count
    assert store.credentials(connection) == secrets
    key = "api_key" if auth == "api_key" else "secret_key"
    panel.secret_fields[key].clear()
    assert not panel.save()
    assert store.credentials(connection) == secrets
    panel.secret_fields[key].setText("replacement-test-value")
    assert panel.save()
    assert store.credentials(connection)[key] == "replacement-test-value"
    panel.new_connection()
    assert all(not field.text() for field in panel.secret_fields.values())
    panel.select_connection(0)
    assert panel.secret_fields[key].text() == "replacement-test-value"
    assert "replacement-test-value" not in panel.secret_fields[key].displayText()
    with library.connect() as db:
        assert "replacement-test-value" not in "\n".join(db.iterdump())


def test_unavailable_credentials_show_error_without_fake_mask(qtbot, library):
    def locked(_key):
        raise ChatError("Could not unlock the OS credential store.")

    store = ChatStore(library, SimpleNamespace(get=locked))
    store.save_connection(Connection(auth="api_key", model="test.model"))
    panel = ConnectionSettings(store)
    qtbot.addWidget(panel)
    assert not panel.secret_fields["api_key"].text()
    assert "unlock" in panel.status.text()
    panel.name.setText("Renamed while keyring is locked")
    assert panel.save()
    assert "unlock" in panel.status.text()
