"""`melora lastfm purge-data`: un usuario con vinculo sin `subject_digest` da un mensaje, no una traza."""

from __future__ import annotations

from types import SimpleNamespace

from melora.entrypoints import cli
from melora.lastfm import instance_purge
from melora.platform.security_journal.format import JournalFormatError


def test_a_missing_subject_digest_prints_a_clear_message_and_fails(monkeypatch, capsys) -> None:
    async def failing_purge(engine):
        raise JournalFormatError("el sujeto no tiene subject_digest")

    monkeypatch.setattr(instance_purge, "purge_instance_lastfm_data", failing_purge)
    settings = SimpleNamespace(owner_database_url="postgresql+asyncpg://user:pw@localhost/none")

    exit_code = cli._lastfm_purge_data(settings, SimpleNamespace(yes=True))

    error = capsys.readouterr().err
    assert exit_code == 1
    assert "No se ha borrado nada" in error
    assert "subject_digest" in error
    assert "pw" not in error
