"""Pruebas unitarias del volcado (M25 P2b-3). Sin base de datos ni `pg_dump`: se sustituye `_run`."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy.exc import DBAPIError

from melora.backup import database_dump
from melora.backup.database_dump import (
    EXCLUDED_TABLE_DATA,
    BackupError,
    build_pg_dump_argv,
    create_database_backup,
    validate_backup_root,
)
from melora.backup.file_copy import CopiedFiles, CopiedSet
from melora.backup.manifest import read_manifest
from melora.platform.config import DatabaseRoleCredentials, Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal.export import JournalExport
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal import startup
from melora.platform.security_journal.startup import FlushOutcome, JournalWindowMismatch, MirrorState

#: La lectura real del techo, capturada antes de que el `harness` la sustituya.
_REAL_READ_APPENDED_CEILING = database_dump.read_appended_ceiling

KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
PASSWORD = "s3cr3t-backup-password"
INSTANCE_ID = "0123456789abcdef"
NOW = datetime(2026, 11, 20, 10, 30, 5, tzinfo=UTC)


class _Transaction:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    async def __aenter__(self) -> None:
        self._events.append("begin")

    async def __aexit__(self, *exc: object) -> None:
        self._events.append("end")


class _Connection:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    async def execution_options(self, **options: str) -> None:
        self.events.append(f"isolation={options['isolation_level']}")

    def begin(self) -> _Transaction:
        return _Transaction(self.events)

    async def scalar(self, statement: object) -> str:
        sql = str(statement)
        return "00000003-1" if "pg_export_snapshot" in sql else "17.2"


class _Engine:
    def __init__(self) -> None:
        self.events: list[str] = []

    def connect(self) -> _Engine:
        return self

    async def __aenter__(self) -> _Connection:
        return _Connection(self.events)

    async def __aexit__(self, *exc: object) -> None:
        self.events.append("closed")


def _journal_chain(length: int) -> tuple[list[str], list[str]]:
    """Cadena real de `length` lineas (solo importa su forma): devuelve las lineas y el sha256 de cada una."""
    lines: list[str] = []
    hashes: list[str] = []
    previous = GENESIS_PREV
    for generation in range(1, length + 1):
        line, line_hash = build_line(
            kind="journal_initialized", instance_id=UUID(int=7), generation=generation, at=NOW,
            subject_digest=None, digest_key_version=None, payload={}, prev=previous,
        )
        lines.append(line)
        hashes.append(line_hash)
        previous = line_hash
    return lines, hashes


def _settings(root: Path, password: str | None = PASSWORD) -> Settings:
    unused = DatabaseRoleCredentials(user="unused", password=None)
    return Settings(
        db_host="db.internal",
        db_port=5432,
        db_name="melora_ci",
        db_owner=unused,
        db_app=unused,
        db_worker=unused,
        api_host="127.0.0.1",
        api_port=8000,
        log_level="INFO",
        migration_lock_timeout_ms=5000,
        worker_heartbeat_interval_seconds=30.0,
        db_backup=DatabaseRoleCredentials(user="melora_backup", password=password),
        backup_dir=str(root),
    )


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch):
    state = SimpleNamespace(calls=[], exit_code=0, engine=_Engine(), dump_bytes=b"PGDMP-fake", copy_calls=[])
    state.available_refs = []
    state.copied_refs = []
    state.order = []
    state.export_key_version = 1

    chain_lines, chain_hashes = _journal_chain(5)
    state.chain_hashes = chain_hashes
    #: lo que el vaciado aval o: la generacion 3 con su sha real, de modo que el camino feliz coincide con la copia.
    state.attested = (3, chain_hashes[2])
    state.window_calls = []
    state.window_error = None
    state.exported_lines = chain_lines

    async def fake_flush(settings, keyring):
        state.order.append("flush")
        return FlushOutcome(appended=0, checkpoint_attests_tail=True, attested=state.attested)

    async def fake_window(engine, instance_id, after, until, read_line_hashes):
        state.window_calls.append((after, until, read_line_hashes(after, until)))
        if state.window_error is not None:
            raise state.window_error

    monkeypatch.setattr(database_dump, "verify_window_against_mirror", fake_window)

    #: lo que el espejo daba por anexado antes de exportar; por defecto, la cola exportada (5).
    state.appended_ceiling = 5

    async def fake_ceiling(settings, engine):
        return state.appended_ceiling

    monkeypatch.setattr(database_dump, "read_appended_ceiling", fake_ceiling)

    def fake_export(journal_directory, partial_directory, keyring, instance_id):
        state.order.append("export")
        # `write_bytes`: `write_text` en Windows traduce `\n` a `\r\n` y la linea deja de ser canonica.
        (partial_directory / "security_journal.jsonl").write_bytes(
            "".join(line + "\n" for line in state.exported_lines).encode("utf-8")
        )
        return JournalExport(
            file="security_journal.jsonl",
            sha256="a" * 64,
            lines=5,
            last_generation=5,
            last_sha256="b" * 64,
            key_version=state.export_key_version,
            mac="c" * 64,
        )

    state.flush_journal = fake_flush
    state.export_journal_file = fake_export

    def fake_copy(**kwargs):
        state.order.append("copy")
        state.copy_calls.append(kwargs)
        for storage_ref in state.copied_refs:
            copied_file = kwargs["destination"] / "media" / storage_ref
            copied_file.parent.mkdir(parents=True, exist_ok=True)
            copied_file.write_bytes(b"audio")
        return CopiedFiles(
            media=CopiedSet(files=3, bytes=300, vanished=("media/ab/gone.opus",)),
            artwork=CopiedSet(files=2, bytes=20, vanished=()),
            avatars=CopiedSet(files=0, bytes=0, vanished=()),
        )

    state.copy_files = fake_copy

    async def fake_run(argv, environment, timeout_seconds):
        state.calls.append((list(argv), dict(environment)))
        if "--version" in argv:
            return 0, b"pg_dump (PostgreSQL) 17.12\n", b""
        state.order.append("dump")
        state.calls_events_at_dump = list(state.engine.events)
        if state.exit_code == 0:
            if state.dump_bytes:
                Path(argv[argv.index("-f") + 1]).write_bytes(state.dump_bytes)
        else:
            Path(argv[argv.index("-f") + 1]).write_bytes(b"a medias")
        return state.exit_code, b"", b"pg_dump: error: boom"

    async def mirror(connection):
        return MirrorState(INSTANCE_ID, 3, 3)

    async def schema(connection):
        return "0076"

    async def key_versions(connection):
        return frozenset({2, 1})

    async def tombstone_versions(connection):
        return frozenset({1})

    async def available_refs(connection):
        return tuple(state.available_refs)

    monkeypatch.setattr(database_dump, "read_available_storage_refs_on", available_refs)
    monkeypatch.setattr(database_dump, "_run", fake_run)
    monkeypatch.setattr(database_dump, "read_mirror_state_on", mirror)
    monkeypatch.setattr(database_dump, "read_schema_version_on", schema)
    monkeypatch.setattr(database_dump, "read_key_versions_in_use_on", key_versions)
    monkeypatch.setattr(database_dump, "read_tombstone_key_versions_on", tombstone_versions)
    return state


async def _backup(harness, root: Path):
    return await create_database_backup(
        _settings(root),
        KEYRING,
        engine=harness.engine,
        clock=lambda: NOW,
        media_root=root / "src-media",
        artwork_root=root / "src-artwork",
        copy_files=harness.copy_files,
        flush_journal=harness.flush_journal,
        export_journal_file=harness.export_journal_file,
    )


async def test_manifest_carries_the_journal_export_block_with_its_seven_fields(harness, tmp_path: Path) -> None:
    result = await _backup(harness, tmp_path)

    assert read_manifest(result.directory / "manifest.json").journal_export == {
        "file": "security_journal.jsonl",
        "sha256": "a" * 64,
        "lines": 5,
        "last_generation": 5,
        "last_sha256": "b" * 64,
        "key_version": 1,
        "mac": "c" * 64,
    }


async def test_the_five_steps_run_in_order(harness, tmp_path: Path) -> None:
    await _backup(harness, tmp_path)

    assert harness.order == ["flush", "dump", "copy", "export"]


async def test_a_failing_flush_fails_the_backup_before_any_partial_exists(harness, tmp_path: Path) -> None:
    async def failing_flush(settings, keyring):
        raise BackupError("no se pudo vaciar")

    harness.flush_journal = failing_flush
    with pytest.raises(BackupError, match="no se pudo vaciar"):
        await _backup(harness, tmp_path)

    assert harness.order == []
    assert not (tmp_path / INSTANCE_ID).exists()


def _patch_real_flush(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, attests_tail: bool) -> None:
    async def outcome(engine, journal_file, keyring, checkpoint_file):
        return FlushOutcome(appended=0, checkpoint_attests_tail=attests_tail)

    class _WriteEngine:
        async def dispose(self) -> None:
            return None

    monkeypatch.setattr(database_dump, "create_app_engine", lambda settings: _WriteEngine())
    monkeypatch.setattr(database_dump, "security_journal_directory", lambda: tmp_path)
    monkeypatch.setattr(database_dump, "default_checkpoint_file", lambda: tmp_path / "journal.checkpoint")
    monkeypatch.setattr(database_dump, "flush_and_checkpoint_outcome", outcome)


async def test_a_checkpoint_that_refuses_the_tail_fails_the_backup_and_exports_nothing(
    harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_real_flush(monkeypatch, tmp_path, attests_tail=False)
    harness.flush_journal = database_dump.flush_journal_with_write_engine

    with pytest.raises(BackupError, match="no avala la cola"):
        await _backup(harness, tmp_path)

    assert harness.order == []  # ni volcado, ni copia, ni exportacion firmada
    assert not (tmp_path / INSTANCE_ID).exists()


async def test_a_checkpoint_that_attests_the_tail_lets_the_backup_run(
    harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_real_flush(monkeypatch, tmp_path, attests_tail=True)
    harness.flush_journal = database_dump.flush_journal_with_write_engine

    await _backup(harness, tmp_path)

    assert harness.order == ["dump", "copy", "export"]


async def test_a_normal_copy_completes_after_checking_the_window_after_the_attested_generation(
    harness, tmp_path: Path
) -> None:
    result = await _backup(harness, tmp_path)

    assert (result.directory / "manifest.json").is_file()
    after, until, hashes = harness.window_calls[0]
    assert (after, until) == (3, 5)
    assert hashes[3] == harness.attested[1]  # el lector es el del fichero COPIADO


async def test_a_line_rewritten_after_the_flush_fails_the_backup_and_publishes_nothing(
    harness, tmp_path: Path
) -> None:
    # TOCTOU: el vaciado avalo (3, sha) y, durante el volcado, alguien reescribio la linea 3 y recalculo la cadena.
    forged_lines, _ = _journal_chain(2)  # otra cadena: mismas generaciones, otros bytes en la 3
    forged = build_line(
        kind="user_disabled", instance_id=UUID(int=7), generation=3, at=NOW,
        subject_digest=b"x" * 32, digest_key_version=1, payload={"origin": "forged"}, prev=harness.chain_hashes[1],
    )[0]
    harness.exported_lines = [*forged_lines, forged, *harness.exported_lines[3:]]

    with pytest.raises(BackupError, match="ya no coincide"):
        await _backup(harness, tmp_path)

    instance_dir = tmp_path / INSTANCE_ID
    assert not (instance_dir / "20261120T103005Z").exists()
    assert not (instance_dir / "20261120T103005Z.partial" / "manifest.json").exists()


async def test_a_window_row_that_contradicts_the_exported_copy_fails_the_backup(harness, tmp_path: Path) -> None:
    harness.window_error = JournalWindowMismatch(3, 5, 4)

    with pytest.raises(BackupError, match="no se firma"):
        await _backup(harness, tmp_path)

    assert not (tmp_path / INSTANCE_ID / "20261120T103005Z").exists()


async def test_with_nothing_attested_the_whole_journal_is_checked_against_the_mirror(
    harness, tmp_path: Path
) -> None:
    # Estado REAL (no el de «checkpoint ausente», que el vaciado ya no deja pasar sin contrastar): el vaciado no
    # pudo escribir el primer checkpoint (disco, llavero de solo lectura) y no lo negó; lo fija
    # `test_primer_checkpoint_que_no_se_puede_escribir_no_avala_y_no_niega_el_vaciado` en test_security_journal_startup.
    harness.attested = None

    await _backup(harness, tmp_path)

    assert [(after, until) for after, until, _ in harness.window_calls] == [(0, 5)]


async def test_with_nothing_attested_a_row_that_contradicts_the_exported_copy_fails_the_backup(
    harness, tmp_path: Path
) -> None:
    harness.attested = None
    harness.window_error = JournalWindowMismatch(0, 5, 2)

    with pytest.raises(BackupError, match="no se firma"):
        await _backup(harness, tmp_path)

    assert not (tmp_path / INSTANCE_ID / "20261120T103005Z").exists()


@pytest.mark.parametrize(
    "database_failure",
    [DBAPIError("SELECT 1", None, Exception("statement timeout")), TimeoutError()],
    ids=["server_statement_timeout", "client_timeout"],
)
async def test_a_database_failure_while_checking_the_exported_journal_is_a_backup_error(
    harness, tmp_path: Path, database_failure: Exception
) -> None:
    """P4: la misma forma de error que el resto de la copia, no un `DBAPIError` suelto."""
    harness.window_error = database_failure

    with pytest.raises(BackupError, match="no se pudo contrastar") as raised:
        await _backup(harness, tmp_path)

    assert raised.value.__cause__ is database_failure


async def test_reading_the_mirror_ceiling_has_a_time_limit_and_fails_as_a_backup_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P4: con la base colgada la copia FALLA en vez de colgarse (su gemela del vaciado ya tenia limite)."""

    class _HungEngine:
        def connect(self):
            class _Hung:
                async def __aenter__(self):
                    await asyncio.Event().wait()

                async def __aexit__(self, *_exc):
                    return None

            return _Hung()

    monkeypatch.setattr(startup, "_WINDOW_QUERY_CLIENT_TIMEOUT_SECONDS", 0.05)

    with pytest.raises(BackupError, match="no se pudo leer el espejo"):
        await _REAL_READ_APPENDED_CEILING(None, _HungEngine())  # type: ignore[arg-type]


async def test_an_exported_journal_shorter_than_the_attested_generation_fails_the_backup(
    harness, tmp_path: Path
) -> None:
    harness.attested = (9, "e" * 64)  # el vaciado avalo la 9 y la copia solo llega a la 5

    with pytest.raises(BackupError, match="por debajo"):
        await _backup(harness, tmp_path)


async def test_an_exported_journal_below_what_the_mirror_already_appended_fails_the_backup(
    harness, tmp_path: Path
) -> None:
    """P1: truncado entre G y lo anexado; la ventana (G, 5] cuadra, asi que solo lo ve el techo del espejo."""
    harness.appended_ceiling = 7  # el espejo daba por anexada la 7 y la copia llega a la 5

    with pytest.raises(BackupError, match="no se firma"):
        await _backup(harness, tmp_path)

    assert not (tmp_path / INSTANCE_ID / "20261120T103005Z").exists()


async def test_a_failing_journal_export_leaves_partial_and_no_manifest(harness, tmp_path: Path) -> None:
    def failing_export(*args):
        raise BackupError("diario roto")

    harness.export_journal_file = failing_export
    with pytest.raises(BackupError, match="diario roto"):
        await _backup(harness, tmp_path)

    instance_dir = tmp_path / INSTANCE_ID
    assert (instance_dir / "20261120T103005Z.partial").is_dir()
    assert not (instance_dir / "20261120T103005Z").exists()
    assert not (instance_dir / "20261120T103005Z.partial" / "manifest.json").exists()


async def test_the_mac_key_version_joins_key_versions_required_even_if_no_reader_had_it(
    harness, tmp_path: Path
) -> None:
    harness.export_key_version = 7  # los lectores de la instantanea devuelven {1, 2}

    result = await _backup(harness, tmp_path)

    assert read_manifest(result.directory / "manifest.json").keyring.key_versions_required == (1, 2, 7)


async def test_manifest_carries_the_files_block_with_the_three_sets(harness, tmp_path: Path) -> None:
    result = await _backup(harness, tmp_path)

    files = read_manifest(result.directory / "manifest.json").files
    assert files == {
        "sets": {
            "media": {
                "root": "media",
                "files": 3,
                "bytes": 300,
                "vanished": ["media/ab/gone.opus"],
                "vanished_total": 1,
                "vanished_truncated": False,
            },
            "artwork": {
                "root": "artwork",
                "files": 2,
                "bytes": 20,
                "vanished": [],
                "vanished_total": 0,
                "vanished_truncated": False,
            },
            "avatars": {
                "root": "avatars",
                "files": 0,
                "bytes": 0,
                "vanished": [],
                "vanished_total": 0,
                "vanished_truncated": False,
            },
        },
        "missing_available_assets": [],
        "missing_available_assets_total": 0,
        "missing_available_assets_truncated": False,
    }
    call = harness.copy_calls[0]
    assert call["destination"] == tmp_path / INSTANCE_ID / "20261120T103005Z.partial"
    assert call["media_root"] == tmp_path / "src-media"
    assert call["artwork_root"] == tmp_path / "src-artwork"


REF_A = "audio/aa/a.opus"
REF_B = "audio/bb/b.opus"


async def _manifest_missing(harness, root: Path) -> list[str]:
    result = await _backup(harness, root)
    return read_manifest(result.directory / "manifest.json").files["missing_available_assets"]


async def test_no_asset_is_missing_when_every_available_file_was_copied(harness, tmp_path: Path) -> None:
    harness.available_refs = [REF_A, REF_B]
    harness.copied_refs = [REF_A, REF_B]

    assert await _manifest_missing(harness, tmp_path) == []


async def test_an_available_asset_whose_file_was_not_copied_is_listed_alone(harness, tmp_path: Path) -> None:
    harness.available_refs = [REF_A, REF_B]
    harness.copied_refs = [REF_A]

    assert await _manifest_missing(harness, tmp_path) == [REF_B]
    # No es un fallo: la copia se completo y se renombro.
    assert (tmp_path / INSTANCE_ID / "20261120T103005Z").is_dir()


@pytest.mark.parametrize(
    "escaping_ref", ["../fuera.ogg", "..\\fuera.ogg", "audio/../../fuera.ogg", "/etc/passwd", "C:\\Windows\\x.ogg", ""]
)
async def test_a_storage_ref_that_escapes_counts_as_missing_and_is_not_looked_at(
    harness, tmp_path: Path, escaping_ref: str
) -> None:
    # Un fichero real justo donde el ref escapado apuntaria: si se mirara fuera, se daria por presente.
    (tmp_path / INSTANCE_ID).mkdir()
    (tmp_path / INSTANCE_ID / "fuera.ogg").write_bytes(b"fuera")
    (tmp_path / "fuera.ogg").write_bytes(b"fuera")
    harness.available_refs = [escaping_ref]

    assert await _manifest_missing(harness, tmp_path) == [escaping_ref]


def test_a_listing_over_the_budget_is_truncated_and_declares_the_full_count() -> None:
    refs = [f"audio/aa/{index:08d}.opus" for index in range(50_000)]
    empty = CopiedSet(files=0, bytes=0, vanished=())
    block = database_dump.build_files_block(CopiedFiles(media=empty, artwork=empty, avatars=empty), refs)

    assert block["missing_available_assets_total"] == 50_000
    assert block["missing_available_assets_truncated"] is True
    assert block["missing_available_assets"] == refs[: len(block["missing_available_assets"])]
    assert 0 < len(block["missing_available_assets"]) < 50_000


def test_a_long_name_cannot_break_the_bound() -> None:
    long_names = tuple(f"{index}-" + "é" * 250 for index in range(5_000))  # cada uno se escapa a ~1500 bytes
    media = CopiedSet(files=0, bytes=0, vanished=long_names)
    empty = CopiedSet(files=0, bytes=0, vanished=())
    block = database_dump.build_files_block(CopiedFiles(media=media, artwork=empty, avatars=empty))

    kept = block["sets"]["media"]["vanished"]
    assert block["sets"]["media"]["vanished_total"] == 5_000
    assert block["sets"]["media"]["vanished_truncated"] is True
    assert sum(len(json.dumps(name)) for name in kept) <= database_dump._LISTING_BUDGET_BYTES


def test_missing_assets_are_sorted_and_deduplicated(tmp_path: Path) -> None:
    assert database_dump.find_missing_available_assets([REF_B, REF_A, REF_B], tmp_path) == [REF_A, REF_B]


async def test_a_failing_file_copy_leaves_partial_and_no_manifest(harness, tmp_path: Path) -> None:
    def failing_copy(**kwargs):
        raise BackupError("disco lleno")

    harness.copy_files = failing_copy
    with pytest.raises(BackupError, match="disco lleno"):
        await _backup(harness, tmp_path)

    instance_dir = tmp_path / INSTANCE_ID
    assert (instance_dir / "20261120T103005Z.partial").is_dir()
    assert not (instance_dir / "20261120T103005Z").exists()
    assert not (instance_dir / "20261120T103005Z.partial" / "manifest.json").exists()


async def test_the_file_copy_receives_the_latest_good_backup_as_its_link_source(harness, tmp_path: Path) -> None:
    from tests.unit.test_backup_retention import _make_backup

    instance_dir = tmp_path / INSTANCE_ID
    _make_backup(instance_dir, "20261101T030000Z")
    newest = _make_backup(instance_dir, "20261110T030000Z")
    _make_backup(instance_dir, "20261115T030000Z", valid=False)  # ilegible: no es copia buena

    await _backup(harness, tmp_path)

    assert harness.copy_calls[-1]["link_from"] == newest


async def test_with_no_previous_good_backup_the_file_copy_links_from_nothing(harness, tmp_path: Path) -> None:
    await _backup(harness, tmp_path)

    assert harness.copy_calls[-1]["link_from"] is None


async def test_a_failing_search_for_the_previous_backup_still_completes_the_copy_without_linking(
    harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.backup import retention

    def exploding_search(instance_dir: Path):
        raise PermissionError("sin permiso")

    monkeypatch.setattr(retention, "latest_good_backup", exploding_search)

    result = await _backup(harness, tmp_path)

    assert (result.directory / "manifest.json").is_file()
    assert harness.copy_calls[-1]["link_from"] is None


async def test_cancelling_the_copy_stops_the_thread_before_the_cancellation_leaves() -> None:
    started = threading.Event()
    finished = threading.Event()
    saw_stop = threading.Event()

    def slow_copy(*, should_stop, **kwargs):
        started.set()
        deadline = time.monotonic() + 20
        while not should_stop() and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.2)  # el hilo tarda en notar el aviso: la espera es lo que se prueba
        if should_stop():
            saw_stop.set()
        finished.set()

    task = asyncio.create_task(database_dump.copy_files_in_thread(slow_copy))
    try:
        for _ in range(200):
            if started.is_set():
                break
            await asyncio.sleep(0.05)
        assert started.is_set(), "la copia no llego a arrancar"

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 15)

        assert finished.is_set(), "la cancelacion salio con el hilo aun escribiendo"
        assert saw_stop.is_set(), "el hilo no vio should_stop"
    finally:
        finished.wait(25)  # que ningun hilo quede vivo


async def test_a_good_backup_is_renamed_and_the_manifest_validates(harness, tmp_path: Path) -> None:
    result = await _backup(harness, tmp_path)

    assert result.directory == tmp_path / INSTANCE_ID / "20261120T103005Z"
    assert not (tmp_path / INSTANCE_ID / "20261120T103005Z.partial").exists()
    manifest = read_manifest(result.directory / "manifest.json")
    assert manifest.database.bytes == len(b"PGDMP-fake")
    assert manifest.database.journal_generation == 3
    assert manifest.database.server_version == "17.2"
    assert manifest.database.pg_dump_version == "pg_dump (PostgreSQL) 17.12"
    assert manifest.keyring.key_versions_required == (1, 2)
    assert manifest.keyring.digest_key_versions_required == (1,)


async def test_pg_dump_runs_inside_the_open_repeatable_read_transaction(harness, tmp_path: Path) -> None:
    await _backup(harness, tmp_path)

    assert harness.calls_events_at_dump == ["isolation=REPEATABLE READ", "begin"]
    assert harness.engine.events[-2:] == ["end", "closed"]
    dump_argv = harness.calls[-1][0]
    assert "--snapshot=00000003-1" in dump_argv


async def test_password_is_in_the_environment_and_never_in_argv(harness, tmp_path: Path) -> None:
    await _backup(harness, tmp_path)

    for argv, _ in harness.calls:
        assert not any(PASSWORD in argument for argument in argv)
    dump_environment = harness.calls[-1][1]
    assert dump_environment["PGPASSWORD"] == PASSWORD
    assert set(dump_environment) <= {"PGPASSWORD", "PATH", "SYSTEMROOT"}
    assert "PGPASSWORD" not in harness.calls[0][1]


def test_argv_excludes_the_data_of_the_five_tables(tmp_path: Path) -> None:
    argv = build_pg_dump_argv("pg_dump", _settings(tmp_path), "snap", tmp_path / "x")

    flags = [a for a in argv if a.startswith("--exclude-table-data=")]
    assert len(flags) == 5
    excluded = {a.split("=", 1)[1] for a in flags}
    assert excluded == {
        "public.session",
        "public.refresh_token",
        "public.credential_reset",
        "public.invitation",
        "public.lastfm_link_pending",
    }
    assert set(EXCLUDED_TABLE_DATA) == excluded
    assert "-Fc" in argv


async def test_failed_pg_dump_leaves_the_copy_in_partial(harness, tmp_path: Path) -> None:
    harness.exit_code = 1

    with pytest.raises(BackupError, match="se queda en 20261120T103005Z.partial"):
        await _backup(harness, tmp_path)

    instance_dir = tmp_path / INSTANCE_ID
    assert (instance_dir / "20261120T103005Z.partial").is_dir()
    assert not (instance_dir / "20261120T103005Z").exists()
    assert not (instance_dir / "20261120T103005Z.partial" / "manifest.json").exists()


@pytest.mark.parametrize("written", [b"", b"PGD", b"-- plain sql dump\n"])
async def test_exit_zero_without_the_pgdmp_header_is_not_a_good_copy(harness, tmp_path: Path, written: bytes) -> None:
    harness.dump_bytes = written

    with pytest.raises(BackupError, match="PGDMP"):
        await _backup(harness, tmp_path)

    instance_dir = tmp_path / INSTANCE_ID
    assert (instance_dir / "20261120T103005Z.partial").is_dir()
    assert not (instance_dir / "20261120T103005Z").exists()
    assert not (instance_dir / "20261120T103005Z.partial" / "manifest.json").exists()


async def test_an_existing_partial_directory_is_a_backup_error(harness, tmp_path: Path) -> None:
    existing = tmp_path / INSTANCE_ID / "20261120T103005Z.partial"
    existing.mkdir(parents=True)

    with pytest.raises(BackupError, match="ya existe 20261120T103005Z.partial"):
        await _backup(harness, tmp_path)

    # pg_dump no llego a lanzarse: la unica llamada es la de `--version`.
    assert len(harness.calls) == 1
    assert "--version" in harness.calls[0][0]


async def test_an_instance_path_that_is_a_file_is_a_backup_error(harness, tmp_path: Path) -> None:
    (tmp_path / INSTANCE_ID).write_bytes(b"no soy un directorio")

    with pytest.raises(BackupError, match="directorio de la instancia") as raised:
        await _backup(harness, tmp_path)

    assert isinstance(raised.value.__cause__, OSError)
    assert len(harness.calls) == 1


def test_precreating_the_dump_file_in_a_missing_directory_is_a_backup_error(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="precrear") as raised:
        database_dump._precreate_private_file(tmp_path / "no-existe" / "database.dump")

    assert isinstance(raised.value.__cause__, OSError)


def test_an_unreadable_dump_file_is_a_backup_error(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="no se pudo leer") as raised:
        database_dump._require_dump_header(tmp_path / "database.dump", tmp_path / "x.partial")

    assert isinstance(raised.value.__cause__, OSError)


@pytest.mark.parametrize(
    "name",
    [".", "..", "", "a/b", "a\\b", "a\x00b", "café", "abc\n", "../x", "a b"],
)
def test_unsafe_instance_ids_are_rejected(name: str) -> None:
    assert database_dump.is_safe_instance_id(name) is False


@pytest.mark.parametrize("name", ["a.b-c_1", "...", ".hidden", "0a1b2c3d-4e5f"])
def test_ordinary_instance_ids_are_accepted(name: str) -> None:
    assert database_dump.is_safe_instance_id(name) is True


@pytest.mark.skipif(os.name == "nt", reason="los modos POSIX no se reflejan en Windows")
def test_backup_root_is_created_with_mode_0700(tmp_path: Path) -> None:
    root = validate_backup_root(tmp_path / "copias")

    assert root.stat().st_mode & 0o777 == 0o700


async def test_dump_file_is_precreated_exclusively_with_mode_0600_before_pg_dump(
    harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Funciona tambien en Windows, donde los bits de modo no se pueden leer del fichero.
    real_open = os.open
    calls: list[tuple[Path, int, int]] = []

    def recording_open(path, flags, mode=0o777):
        if Path(path).name == "database.dump":
            calls.append((Path(path), flags, mode))
            assert not any("-f" in argv for argv, _ in harness.calls[1:])  # aun no ha corrido pg_dump
        return real_open(path, flags, mode)

    monkeypatch.setattr(database_dump.os, "open", recording_open)
    await _backup(harness, tmp_path)

    assert len(calls) == 1
    _, flags, mode = calls[0]
    assert mode == 0o600
    assert flags & os.O_EXCL


async def test_instance_and_partial_directories_are_created_with_mode_0700(
    harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_mkdir = Path.mkdir
    calls: dict[Path, int] = {}

    def recording_mkdir(self: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False) -> None:
        if self.parent == tmp_path or self.parent.parent == tmp_path:
            calls[self] = mode
        real_mkdir(self, mode=mode, parents=parents, exist_ok=exist_ok)

    monkeypatch.setattr(Path, "mkdir", recording_mkdir)
    await _backup(harness, tmp_path)

    assert calls[tmp_path / INSTANCE_ID] == 0o700
    assert calls[tmp_path / INSTANCE_ID / "20261120T103005Z.partial"] == 0o700


async def test_missing_password_fails_before_touching_anything(harness, tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="contrasena"):
        await create_database_backup(
            _settings(tmp_path, password=None),
            KEYRING,
            engine=harness.engine,
            flush_journal=harness.flush_journal,
            export_journal_file=harness.export_journal_file,
        )

    assert harness.calls == []


def test_destination_must_be_absolute() -> None:
    with pytest.raises(BackupError, match="absoluta"):
        validate_backup_root("relativo/backups")


@pytest.mark.parametrize("path", ["/data", "/data/backups", "/data/x/../backups"])
def test_destination_inside_data_is_refused(path: str) -> None:
    with pytest.raises(BackupError, match="/data"):
        validate_backup_root(path)


def test_destination_must_be_writable(tmp_path: Path) -> None:
    blocker = tmp_path / "es-un-fichero"
    blocker.write_text("x")

    with pytest.raises(BackupError):
        validate_backup_root(blocker / "dentro")


class _SpawnSpy:
    """Envuelve `create_subprocess_exec` y recuerda los procesos REALES lanzados, para mirar su estado."""

    def __init__(self, real_spawn: object) -> None:
        self._real_spawn = real_spawn
        self.processes: list[asyncio.subprocess.Process] = []

    async def __call__(self, *args: object, **kwargs: object) -> asyncio.subprocess.Process:
        process = await self._real_spawn(*args, **kwargs)  # type: ignore[operator]
        self.processes.append(process)
        return process


async def test_run_returns_exit_code_and_output_of_a_real_process() -> None:
    program = "import sys; sys.stdout.write('hola'); sys.stderr.write('aviso'); sys.exit(3)"

    code, stdout, stderr = await database_dump._run([sys.executable, "-c", program], dict(os.environ), 30)

    assert (code, stdout, stderr) == (3, b"hola", b"aviso")


async def test_cancelling_run_kills_the_child_and_stays_a_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _SpawnSpy(asyncio.create_subprocess_exec)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    task = asyncio.create_task(
        database_dump._run([sys.executable, "-c", "import time; time.sleep(60)"], dict(os.environ), 120)
    )
    try:
        for _ in range(100):
            if spy.processes:
                break
            await asyncio.sleep(0.05)
        assert spy.processes, "el proceso hijo no llego a lanzarse"
        child = spy.processes[0]
        assert child.returncode is None, "el hijo debia seguir vivo antes de cancelar"

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 15)

        assert child.returncode is not None, "la cancelacion dejo el hijo vivo"
    finally:
        for process in spy.processes:
            if process.returncode is None:
                process.kill()
                await process.wait()


async def test_run_timeout_raises_backup_error_and_kills_the_child(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _SpawnSpy(asyncio.create_subprocess_exec)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    try:
        with pytest.raises(BackupError, match="se mato"):
            await database_dump._run([sys.executable, "-c", "import time; time.sleep(60)"], dict(os.environ), 1)

        assert spy.processes, "el proceso hijo no llego a lanzarse"
        assert spy.processes[0].returncode is not None, "el tiempo agotado dejo el hijo vivo"
    finally:
        for process in spy.processes:
            if process.returncode is None:
                process.kill()
                await process.wait()


class _ProcessThatAlreadyDied:
    """Proceso real cuyo `kill()` pierde la carrera: lo mata y avisa como si ya no existiera.

    No se puede provocar de forma portable con un proceso real (en Windows `kill()` sobre uno terminado no
    siempre lanza), asi que este doble solo fuerza el `ProcessLookupError`; el `wait()` es el real.
    """

    def __init__(self, real: asyncio.subprocess.Process) -> None:
        self.real = real

    def kill(self) -> None:
        self.real.kill()
        raise ProcessLookupError

    async def wait(self) -> int:
        return await self.real.wait()


async def test_kill_and_reap_tolerates_a_child_that_already_died() -> None:
    real = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)")
    try:
        await asyncio.wait_for(database_dump._kill_and_reap(_ProcessThatAlreadyDied(real)), 15)  # type: ignore[arg-type]

        assert real.returncode is not None
    finally:
        if real.returncode is None:
            real.kill()
            await real.wait()


class _SlowToReap:
    """Proceso real cuya recogida tarda, y que anota si `wait()` llego a completarse."""

    def __init__(self, real: asyncio.subprocess.Process) -> None:
        self.real = real
        self.reaped = False

    def kill(self) -> None:
        self.real.kill()

    async def wait(self) -> int:
        await asyncio.sleep(0.5)
        code = await self.real.wait()
        self.reaped = True
        return code


async def test_a_second_cancellation_does_not_leave_the_reaping_half_done() -> None:
    real = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)")
    slow = _SlowToReap(real)
    try:
        task = asyncio.create_task(database_dump._kill_and_reap(slow))  # type: ignore[arg-type]
        await asyncio.sleep(0.1)  # dentro de la recogida
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        for _ in range(100):
            if slow.reaped:
                break
            await asyncio.sleep(0.05)
        assert slow.reaped, "la segunda cancelacion dejo la recogida a medias"
        assert real.returncode is not None
    finally:
        if real.returncode is None:
            real.kill()
            await real.wait()
