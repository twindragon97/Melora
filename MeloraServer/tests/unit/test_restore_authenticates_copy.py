"""`melora restore` autentica el instance_id de la copia con la clave maestra antes de tocar nada. Sin base."""

from __future__ import annotations

import base64
import hashlib
import os
import stat
from argparse import Namespace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from melora.backup import restore, restore_guard, restore_plan
from melora.backup.new_instance_assessment import NewInstanceAssessment
from melora.entrypoints import cli
from melora.platform import config
from melora.platform.config import KeyringSettings
from melora.platform.errors import ConfigurationError
from melora.platform import keyring as keyring_module
from melora.platform.keyring import (
    InstalledKey,
    Keyring,
    SetAsideExposure,
    UnsafeKeyDestinationError,
    UnsafeKeyDestinationReason,
    check_key_destination_writable as _REAL_CHECK_KEY_DESTINATION,
    read_key_source,
)
from melora.platform.security_journal.checkpoint import checkpoint_mac
from melora.platform.security_journal.format import GENESIS_PREV, build_line, validate_chain

_REAL_LOAD_KEYRING_SETTINGS = config.load_keyring_settings
INSTANCE = "0b1f4c52-7d0e-4c3a-9a55-3f6a1d2e8b90"
FORGED_INSTANCE = "7c2d9e10-1a2b-4c3d-8e4f-5a6b7c8d9e0f"
KEY_BYTES = bytes(range(32))
OTHER_KEY_BYTES = bytes(range(100, 132))
START = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)


def _keyring(key: bytes) -> Keyring:
    return Keyring(active_version=1, keys_by_version={1: key})


def _lines() -> list[str]:
    lines: list[str] = []
    previous = GENESIS_PREV
    for generation in (1, 2):
        line, previous = build_line(
            instance_id=INSTANCE,  # type: ignore[arg-type]
            generation=generation,
            at=START + timedelta(minutes=generation),
            prev=previous,
            kind="journal_initialized" if generation == 1 else "user_disabled",
            subject_digest=None if generation == 1 else bytes([generation]) * 32,
            digest_key_version=None if generation == 1 else 1,
            payload={} if generation == 1 else {"n": generation},
        )
        lines.append(line)
    return lines


@pytest.fixture
def signed_copy(tmp_path: Path) -> tuple[Path, SimpleNamespace]:
    copy = tmp_path / "copy"
    copy.mkdir()
    lines = _lines()
    export = copy / "journal.jsonl"
    export.write_text("\n".join(lines) + "\n", encoding="utf-8")
    last_generation, last_sha256 = validate_chain(lines)
    block: dict[str, Any] = {
        "file": "journal.jsonl",
        "sha256": hashlib.sha256(export.read_bytes()).hexdigest(),
        "lines": len(lines),
        "last_generation": last_generation,
        "last_sha256": last_sha256,
        "key_version": 1,
        "mac": checkpoint_mac(_keyring(KEY_BYTES), last_generation, last_sha256, 1, INSTANCE),
    }
    manifest = SimpleNamespace(
        instance_id=INSTANCE,
        finished_at="f",
        database=SimpleNamespace(alembic_revision="r"),
        journal_export=block,
    )
    return copy, manifest


class _Run:
    def __init__(self) -> None:
        self.restore_calls = 0
        self.connection_counts = 0
        self.assessed_instance_ids: list[str] = []
        self.assessed_keyrings: list[Keyring | None] = []
        self.events: list[str] = []


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, signed_copy: tuple[Path, SimpleNamespace]) -> _Run:
    media = tmp_path / "cli-media"
    media.mkdir()
    monkeypatch.setattr("melora.media.servable_audio.DEFAULT_MEDIA_ROOT", media)
    state = _Run()
    copy, manifest = signed_copy
    plan = SimpleNamespace(manifest=manifest)

    def assess(
        settings: Any, directory: Path, instance_id: str, supplied_keyring: Keyring | None = None
    ) -> NewInstanceAssessment:
        state.assessed_instance_ids.append(instance_id)
        state.assessed_keyrings.append(supplied_keyring)
        return NewInstanceAssessment(None, "prueba")

    async def zero_connections(engine: Any, settings: Any) -> int:
        state.connection_counts += 1
        return 0

    async def fake_restore(directory: Path, settings: Any) -> Any:
        state.restore_calls += 1
        state.events.append("restore")
        return SimpleNamespace(
            plan=plan,
            files=SimpleNamespace(media=0, artwork=0, avatars=0),
            purge_notice=restore.PurgeNoticeStatus.SETTLED,
            purge_backup_taken_at=None,
            purge_last_purge_at=None,
        )

    monkeypatch.setattr(cli, "_assess_restore_destination", assess)
    monkeypatch.setattr(restore_plan, "validate_backup", lambda directory: plan)
    monkeypatch.setattr(restore_guard, "count_application_connections", zero_connections)
    monkeypatch.setattr(restore, "restore_backup", fake_restore)
    monkeypatch.setattr("melora.platform.config.load_keyring_settings", lambda: None)
    monkeypatch.setattr("melora.platform.keyring.load_keyring_if_present", lambda settings: _keyring(KEY_BYTES))
    return state


def _restore(copy: Path) -> int:
    return cli._restore(SimpleNamespace(owner_database_url="postgresql+asyncpg://u:p@localhost/db"), Namespace(backup_directory=str(copy), yes=True))  # type: ignore[arg-type]


def test_the_right_key_lets_the_restore_run_and_the_assessment_gets_the_signed_instance_id(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace]
) -> None:
    code = _restore(signed_copy[0])

    assert code == 0
    assert run.restore_calls == 1
    assert run.assessed_instance_ids == [INSTANCE]


def test_no_key_refuses_with_2_and_does_not_restore(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("melora.platform.keyring.load_keyring_if_present", lambda settings: None)

    code = _restore(signed_copy[0])

    err = capsys.readouterr().err
    assert code == 2
    assert run.restore_calls == 0
    assert "clave maestra" in err and "No se ha hecho nada" in err


def test_a_keyring_configuration_error_refuses_with_2_naming_only_the_error_type(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.platform.errors import ConfigurationError

    def broken(settings: Any) -> Keyring:
        raise ConfigurationError("/secreto/ruta/clave.key tiene permisos")

    monkeypatch.setattr("melora.platform.keyring.load_keyring_if_present", broken)

    code = _restore(signed_copy[0])

    err = capsys.readouterr().err
    assert code == 2
    assert run.restore_calls == 0
    assert "ConfigurationError" in err and "/secreto" not in err


def test_another_key_refuses_with_2_and_does_not_restore(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("melora.platform.keyring.load_keyring_if_present", lambda settings: _keyring(OTHER_KEY_BYTES))

    code = _restore(signed_copy[0])

    err = capsys.readouterr().err
    assert code == 2
    assert run.restore_calls == 0
    assert "no verifica con la clave maestra" in err
    assert "JournalImportError" in err
    assert base64.b64encode(OTHER_KEY_BYTES).decode() not in err
    assert base64.b64encode(KEY_BYTES).decode() not in err
    assert run.assessed_instance_ids == []
    assert run.connection_counts == 0


def test_a_manifest_instance_id_that_is_not_the_signed_one_refuses_with_2(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], capsys: pytest.CaptureFixture[str]
) -> None:
    signed_copy[1].instance_id = FORGED_INSTANCE

    code = _restore(signed_copy[0])

    err = capsys.readouterr().err
    assert code == 2
    assert run.restore_calls == 0
    assert run.assessed_instance_ids == []
    assert run.connection_counts == 0
    assert "no es el firmado" in err


def test_a_missing_export_block_refuses_with_2(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], capsys: pytest.CaptureFixture[str]
) -> None:
    signed_copy[1].journal_export = None

    assert _restore(signed_copy[0]) == 2
    err = capsys.readouterr().err
    assert run.restore_calls == 0
    assert run.connection_counts == 0
    assert "BackupError" in err


def test_a_key_version_the_keyring_does_not_cover_refuses_with_2(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], capsys: pytest.CaptureFixture[str]
) -> None:
    signed_copy[1].journal_export["key_version"] = 2

    assert _restore(signed_copy[0]) == 2
    err = capsys.readouterr().err
    assert run.restore_calls == 0
    assert run.connection_counts == 0
    assert "JournalImportError" in err
    assert "Falta la version 2 del llavero" in err


def test_an_export_over_the_size_cap_refuses_with_2_and_is_not_hashed(
    run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(restore_plan, "JOURNAL_EXPORT_MAX_BYTES", 10)

    def must_not_hash(path: Path) -> tuple[str, int]:
        raise AssertionError("no se debe leer una exportacion que supera el tope")

    monkeypatch.setattr(restore_plan, "_hash_file", must_not_hash)

    assert _restore(signed_copy[0]) == 2
    assert run.restore_calls == 0
    assert "BackupError" in capsys.readouterr().err
    with pytest.raises(restore_plan.BackupError, match="supera el tope"):
        restore_plan.check_journal_export(signed_copy[0], signed_copy[1])


def test_an_export_that_is_a_directory_refuses_with_2(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], capsys: pytest.CaptureFixture[str]
) -> None:
    export = signed_copy[0] / "journal.jsonl"
    export.unlink()
    export.mkdir()

    assert _restore(signed_copy[0]) == 2
    assert run.restore_calls == 0
    assert "BackupError" in capsys.readouterr().err
    with pytest.raises(restore_plan.BackupError, match="no es un fichero corriente"):
        restore_plan.check_journal_export(signed_copy[0], signed_copy[1])


def test_an_export_that_is_a_symlink_refuses_with_2(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], capsys: pytest.CaptureFixture[str]
) -> None:
    export = signed_copy[0] / "journal.jsonl"
    real = signed_copy[0].parent / "real-journal.jsonl"
    real.write_bytes(export.read_bytes())
    export.unlink()
    try:
        export.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no permite crear enlaces simbolicos")

    assert _restore(signed_copy[0]) == 2
    assert run.restore_calls == 0
    assert "BackupError" in capsys.readouterr().err
    with pytest.raises(restore_plan.BackupError, match="no es un fichero corriente"):
        restore_plan.check_journal_export(signed_copy[0], signed_copy[1])


def test_a_hostile_lines_value_never_reaches_the_terminal(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], capsys: pytest.CaptureFixture[str]
) -> None:
    signed_copy[1].journal_export["lines"] = "\x1b[2Jborrado"

    assert _restore(signed_copy[0]) == 2
    captured = capsys.readouterr()
    assert run.restore_calls == 0
    assert "\x1b" not in captured.err and "\x1b" not in captured.out
    with pytest.raises(restore_plan.BackupError, match="'lines'"):
        restore_plan.check_journal_export(signed_copy[0], signed_copy[1])


@pytest.mark.parametrize("field", ["lines", "last_generation"])
@pytest.mark.parametrize("bad_value", [True, -1, "3", 2.5, None])
def test_journal_export_counters_must_be_non_negative_integers(
    signed_copy: tuple[Path, SimpleNamespace], field: str, bad_value: Any
) -> None:
    signed_copy[1].journal_export[field] = bad_value

    with pytest.raises(restore_plan.BackupError, match=f"'{field}'"):
        restore_plan.check_journal_export(signed_copy[0], signed_copy[1])


def test_the_journal_export_is_hashed_from_the_descriptor_opened_safely(
    signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch
) -> None:
    def must_not_reopen(path: Path) -> tuple[str, int]:
        raise AssertionError("el diario no se vuelve a abrir por nombre")

    monkeypatch.setattr(restore_plan, "_hash_file", must_not_reopen)

    assert restore_plan.check_journal_export(signed_copy[0], signed_copy[1]) == signed_copy[0] / "journal.jsonl"


def test_no_message_carries_key_bytes(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    signed_copy[1].instance_id = FORGED_INSTANCE
    _restore(signed_copy[0])
    monkeypatch.setattr("melora.platform.keyring.load_keyring_if_present", lambda settings: _keyring(OTHER_KEY_BYTES))
    _restore(signed_copy[0])

    captured = capsys.readouterr()
    for key in (KEY_BYTES, OTHER_KEY_BYTES):
        for text in (base64.b64encode(key).decode(), key.hex()):
            assert text not in captured.err and text not in captured.out


# --- --key-file: la clave aportada sustituye a la del llavero ----------------------------------------------------


def _keyring_settings(file: Path | None = None, inline: str | None = None) -> KeyringSettings:
    return KeyringSettings(secret_key_file=file, inline_secret_key=inline, default_key_file=Path("/keyring-de-prueba/secret.key"))


def _restore_with_key_file(copy: Path, key_file: Path, yes: bool = True) -> int:
    namespace = Namespace(backup_directory=str(copy), yes=yes, key_file=str(key_file))
    return cli._restore(SimpleNamespace(owner_database_url="postgresql+asyncpg://u:p@localhost/db"), namespace)  # type: ignore[arg-type]


@pytest.fixture
def key_file_run(run: _Run, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Run:
    monkeypatch.setattr("melora.platform.config.load_keyring_settings", lambda: _keyring_settings())

    def check(destination: Path) -> None:
        run.events.append("check")

    def install(key: bytes, destination: Path) -> InstalledKey:
        run.events.append("install")
        return InstalledKey(key=key, set_aside_path=Path("/keyring-de-prueba/secret.key.anterior"), already_installed=False)

    monkeypatch.setattr("melora.platform.keyring.check_key_destination_writable", check)
    monkeypatch.setattr("melora.platform.keyring.install_key", install)
    return run


def _write_key(tmp_path: Path, key: bytes, name: str = "aportada.key") -> Path:
    path = tmp_path / name
    path.write_text(base64.b64encode(key).decode() + "\n", encoding="ascii")
    return path


def test_a_supplied_key_authenticates_the_copy_even_when_the_keyring_has_another_key(
    key_file_run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("melora.platform.keyring.load_keyring_if_present", lambda settings: _keyring(OTHER_KEY_BYTES))

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    assert code == 0
    assert key_file_run.restore_calls == 1
    assert key_file_run.assessed_instance_ids == [INSTANCE]


def test_a_supplied_key_authenticates_the_copy_when_there_is_no_keyring(
    key_file_run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("melora.platform.keyring.load_keyring_if_present", lambda settings: None)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    assert code == 0
    assert key_file_run.restore_calls == 1


def test_a_supplied_key_that_is_not_the_copys_refuses_even_if_the_keyring_has_the_right_one(
    key_file_run: _Run, signed_copy: tuple[Path, SimpleNamespace], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, OTHER_KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 2
    assert key_file_run.restore_calls == 0
    assert "no verifica con la clave maestra aportada" in err
    assert "de este llavero" not in err
    assert base64.b64encode(OTHER_KEY_BYTES).decode() not in err


@pytest.mark.parametrize(
    "content",
    ["esto no es base64!!\n", base64.b64encode(bytes(range(16))).decode() + "\n"],
    ids=["bad-base64", "wrong-length"],
)
def test_an_invalid_key_file_refuses_without_restoring_and_without_printing_the_key(
    key_file_run: _Run, signed_copy: tuple[Path, SimpleNamespace], tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    key_file = tmp_path / "mala.key"
    key_file.write_text(content, encoding="ascii")

    code = _restore_with_key_file(signed_copy[0], key_file)

    err = capsys.readouterr().err
    assert code == 2
    assert key_file_run.restore_calls == 0
    assert key_file_run.assessed_instance_ids == []
    assert "No se ha hecho nada" in err
    assert content.strip() not in err


@pytest.mark.parametrize(
    ("file_setting", "inline_setting", "variable"),
    [("fichero.key", None, "MELORA_SECRET_KEY_FILE"), (None, "valor-secreto-en-linea", "MELORA_SECRET_KEY")],
    ids=["key-file-variable", "inline-variable"],
)
def test_a_supplied_key_is_refused_when_a_key_variable_is_defined_and_nothing_is_read(
    run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    file_setting: str | None,
    inline_setting: str | None,
    variable: str,
) -> None:
    settings = _keyring_settings(Path(file_setting) if file_setting else None, inline_setting)
    monkeypatch.setattr("melora.platform.config.load_keyring_settings", lambda: settings)
    authenticated: list[bool] = []
    monkeypatch.setattr(cli, "_authenticated_copy_instance_id", lambda *arguments: authenticated.append(True))
    reads: list[Path] = []
    monkeypatch.setattr("melora.platform.keyring.read_key_source", lambda source: reads.append(source))

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 2
    assert variable in err
    assert "valor-secreto-en-linea" not in err
    assert "no se ha hecho nada" in err
    assert reads == [] and authenticated == []
    assert run.restore_calls == 0


def test_empty_key_variables_do_not_block_a_supplied_key(
    key_file_run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MELORA_SECRET_KEY_FILE", "")
    monkeypatch.setenv("MELORA_SECRET_KEY", "")
    monkeypatch.setattr("melora.platform.config.load_keyring_settings", _REAL_LOAD_KEYRING_SETTINGS)
    monkeypatch.setattr(config, "load_dotenv_into_environ", lambda: None)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    assert code == 0
    assert key_file_run.restore_calls == 1


def test_the_assessment_gets_the_supplied_key_and_without_key_file_it_gets_none(
    key_file_run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("melora.platform.keyring.load_keyring_if_present", lambda settings: _keyring(OTHER_KEY_BYTES))

    assert _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES)) == 0
    assert _restore(signed_copy[0]) == 2  # sin --key-file el llavero (otra clave) no autentica la copia

    assert len(key_file_run.assessed_keyrings) == 1
    assert key_file_run.assessed_keyrings[0] == _keyring(KEY_BYTES)


def test_the_assessment_uses_the_supplied_key_and_never_reads_the_keyring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_assess(**kwargs: Any) -> str:
        seen.update(kwargs)
        return "valoracion"

    def forbidden(settings: Any) -> None:
        raise AssertionError("no debe leer el llavero con una clave aportada")

    monkeypatch.setattr(config, "security_journal_directory", lambda: tmp_path / "journal")
    monkeypatch.setattr(config, "security_journal_checkpoint_directory", lambda: tmp_path / "checkpoint")
    monkeypatch.setattr("melora.backup.new_instance_assessment.assess_new_instance", fake_assess)
    monkeypatch.setattr("melora.platform.keyring.load_keyring_if_present", forbidden)

    result = cli._assess_restore_destination(
        SimpleNamespace(backup_dir=str(tmp_path / "backups")), tmp_path, "copy", _keyring(KEY_BYTES)  # type: ignore[arg-type]
    )

    assert result == "valoracion"
    assert seen["keyring"] == _keyring(KEY_BYTES)


def test_the_journal_import_uses_the_supplied_key_to_set_aside_and_validate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, signed_copy: tuple[Path, SimpleNamespace]
) -> None:
    used: dict[str, Keyring] = {}

    def forbidden(settings: Any) -> None:
        raise AssertionError("no debe leer el llavero con una clave aportada")

    def set_aside(keyring: Keyring, copy_instance_id: str) -> list[Path]:
        used["set_aside"] = keyring
        return []

    async def validate(settings: Any, keyring: Keyring, export_file: Path, export_block: Any) -> Any:
        used["validate"] = keyring
        return SimpleNamespace(records_lost=1)

    monkeypatch.setattr(config, "security_journal_directory", lambda: tmp_path / "journal")
    monkeypatch.setattr("melora.platform.keyring.load_keyring_if_present", forbidden)
    monkeypatch.setattr(cli, "_application_services_block", lambda settings, after_restore: None)
    monkeypatch.setattr(cli, "_set_aside_destination_journal", set_aside)
    monkeypatch.setattr(restore_plan, "check_journal_export", lambda directory, manifest: tmp_path / "journal.jsonl")
    monkeypatch.setattr(cli, "_validate_journal_import", validate)

    code = cli._import_journal_steps(
        SimpleNamespace(), signed_copy[0], signed_copy[1], INSTANCE, cli._JournalImportProgress(), _keyring(KEY_BYTES)  # type: ignore[arg-type]
    )

    assert code == cli._EXIT_RESTORED_JOURNAL_NOT_IMPORTED
    assert used == {"set_aside": _keyring(KEY_BYTES), "validate": _keyring(KEY_BYTES)}


def test_a_supplied_key_does_not_cover_a_key_version_other_than_the_initial_one(
    key_file_run: _Run, signed_copy: tuple[Path, SimpleNamespace], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    signed_copy[1].journal_export["key_version"] = 2

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 2
    assert key_file_run.restore_calls == 0
    assert "Falta la version 2 del llavero" in err
    assert "clave maestra aportada" in err


# --- --key-file: instalación de la clave tras restaurar la base ---------------------------------------------------


def _make_destination_new(run: _Run, monkeypatch: pytest.MonkeyPatch) -> None:
    verdict = SimpleNamespace(is_new_instance=True, reasons=frozenset())
    monkeypatch.setattr(cli, "_assess_restore_destination", lambda *arguments: SimpleNamespace(verdict=verdict))
    monkeypatch.setattr("melora.backup.new_instance_assessment.describe_assessment", lambda assessment: "destino nuevo")

    def import_journal(*arguments: Any) -> int:
        run.events.append("import")
        return 0

    monkeypatch.setattr(cli, "_import_journal_after_restore", import_journal)


def test_an_unwritable_keyring_refuses_with_2_before_anything_is_touched(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def unwritable(destination: Path) -> None:
        raise ConfigurationError("el llavero no admite escritura")

    monkeypatch.setattr("melora.platform.keyring.check_key_destination_writable", unwritable)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 2
    assert key_file_run.restore_calls == 0
    assert key_file_run.connection_counts == 0
    assert "el llavero no admite escritura" in err and "con escritura" in err and "No se ha hecho nada" in err


def test_the_key_is_installed_after_the_restore_and_before_the_journal_import(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _make_destination_new(key_file_run, monkeypatch)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    assert code == 0
    assert key_file_run.events == ["check", "restore", "install", "import"]
    out = capsys.readouterr().out
    assert str(Path("/keyring-de-prueba/secret.key")) in out and "secret.key.anterior" in out and "apartada" in out


def test_a_failed_install_exits_3_without_importing_and_explains_the_remedy_without_the_key(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _make_destination_new(key_file_run, monkeypatch)

    def failing(key: bytes, destination: Path) -> InstalledKey:
        key_file_run.events.append("install")
        raise OSError(f"fallo con {key!r} {base64.b64encode(key).decode()}")

    monkeypatch.setattr("melora.platform.keyring.install_key", failing)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    captured = capsys.readouterr()
    assert code == 3
    assert "import" not in key_file_run.events
    assert "NO está instalada" in captured.err and "secret.key" in captured.err and "600" in captured.err
    assert "--accept-journal-loss" in captured.err
    for text in (base64.b64encode(KEY_BYTES).decode(), KEY_BYTES.hex(), repr(KEY_BYTES)):
        assert text not in captured.err and text not in captured.out


def _failing_install(run: _Run, monkeypatch: pytest.MonkeyPatch) -> None:
    def failing(key: bytes, destination: Path) -> InstalledKey:
        run.events.append("install")
        raise ConfigurationError("no se pudo publicar la clave")

    monkeypatch.setattr("melora.platform.keyring.install_key", failing)


def _unsettled_restore(run: _Run, monkeypatch: pytest.MonkeyPatch, manifest: Any) -> None:
    async def unsettled(directory: Path, settings: Any) -> Any:
        run.events.append("restore")
        return SimpleNamespace(
            plan=SimpleNamespace(manifest=manifest),
            files=SimpleNamespace(media=0, artwork=0, avatars=0),
            purge_notice=restore.PurgeNoticeStatus.OWED_NOT_WRITTEN,
            purge_backup_taken_at=None,
            purge_last_purge_at=None,
        )

    monkeypatch.setattr(restore, "restore_backup", unsettled)


def test_a_failed_install_does_not_swallow_the_purge_notice_nor_the_restore_text(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _make_destination_new(key_file_run, monkeypatch)
    _unsettled_restore(key_file_run, monkeypatch, signed_copy[1])
    _failing_install(key_file_run, monkeypatch)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    captured = capsys.readouterr()
    assert code == 3
    assert "import" not in key_file_run.events
    assert "Restaurada la copia" in captured.out and "restore-pending" in captured.out and "destino nuevo" in captured.out
    assert "purgado" in captured.err.lower()
    assert "no se pudo publicar la clave" in captured.err and "NO está instalada" in captured.err
    assert captured.err.index("purgado") < captured.err.index("NO está instalada")


def test_a_failed_install_on_a_destination_that_is_not_new_does_not_advise_importing_the_journal(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _failing_install(key_file_run, monkeypatch)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 3
    assert "NO está instalada" in err and "secret.key" in err
    assert "import-from-backup" not in err


def test_an_install_that_cannot_confirm_durability_warns_and_follows_the_normal_flow(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _make_destination_new(key_file_run, monkeypatch)

    def unconfirmed(key: bytes, destination: Path) -> InstalledKey:
        key_file_run.events.append("install")
        return InstalledKey(key=key, set_aside_path=None, durability_confirmed=False)

    monkeypatch.setattr("melora.platform.keyring.install_key", unconfirmed)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    captured = capsys.readouterr()
    assert code == 0
    assert key_file_run.events == ["check", "restore", "install", "import"]
    assert "no se pudo confirmar" in captured.err and "tras un reinicio" in captured.err
    assert "NO está instalada" not in captured.err and "NO está instalada" not in captured.out


def test_an_exposed_previous_key_is_reported_as_compromised_with_its_path(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    aside = Path("/keyring-de-prueba/secret.key.anterior")

    def exposed(key: bytes, destination: Path) -> InstalledKey:
        return InstalledKey(
            key=key,
            set_aside_path=aside,
            set_aside_exposure=SetAsideExposure.RESTRICTED,
        )

    monkeypatch.setattr("melora.platform.keyring.install_key", exposed)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 0
    assert "comprometida" in err and str(aside) in err and "600" in err


def test_an_interruption_during_the_restore_with_key_file_exits_3_and_says_the_key_is_not_installed(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def interrupted(directory: Path, settings: Any) -> Any:
        key_file_run.events.append("restore")
        raise KeyboardInterrupt

    monkeypatch.setattr(restore, "restore_backup", interrupted)

    with pytest.raises(SystemExit) as raised:
        _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert raised.value.code == 3
    assert "install" not in key_file_run.events
    assert "se interrumpió" in err and "NO se ha instalado" in err and "secret.key" in err
    assert "No repitas" in err and "puede que la base" in err
    assert base64.b64encode(KEY_BYTES).decode() not in err


def test_an_interruption_without_key_file_propagates_untouched(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def interrupted(directory: Path, settings: Any) -> Any:
        raise KeyboardInterrupt

    monkeypatch.setattr(restore, "restore_backup", interrupted)

    with pytest.raises(KeyboardInterrupt):
        _restore(signed_copy[0])


def test_an_interruption_during_the_install_exits_3_and_asks_to_check_the_keyring(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def interrupted(key: bytes, destination: Path) -> InstalledKey:
        raise KeyboardInterrupt

    monkeypatch.setattr("melora.platform.keyring.install_key", interrupted)

    with pytest.raises(SystemExit) as raised:
        _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert raised.value.code == 3
    assert "durante la instalación" in err and "comprueba" in err
    assert "No repitas" in err and "set-aside" in err and "600" in err
    assert "la base ya está restaurada" in err and "puede que" not in err
    assert "Mira antes su modo" in err and "comprometida" in err
    assert err.index("Mira antes su modo") < err.index("permisos 600")
    assert "no generes otra clave" in err and "rótala" not in err


def test_an_interruption_during_the_install_of_an_incomplete_restore_says_the_database_is_restored(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def incomplete(directory: Path, settings: Any) -> Any:
        raise restore.RestoreIncompleteAfterDatabaseError("ficheros sin restaurar")

    def interrupted(key: bytes, destination: Path) -> InstalledKey:
        raise KeyboardInterrupt

    monkeypatch.setattr(restore, "restore_backup", incomplete)
    monkeypatch.setattr("melora.platform.keyring.install_key", interrupted)

    with pytest.raises(SystemExit) as raised:
        _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert raised.value.code == 3
    assert "la base ya está restaurada" in err and "puede que" not in err
    assert "set-aside" in err and "No repitas" in err


def test_a_system_exit_from_the_restore_with_key_file_keeps_its_code(
    key_file_run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def exiting(directory: Path, settings: Any) -> Any:
        raise SystemExit(7)

    monkeypatch.setattr(restore, "restore_backup", exiting)

    with pytest.raises(SystemExit) as raised:
        _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    assert raised.value.code == 7


def test_a_runtime_error_from_the_restore_with_key_file_propagates_untouched(
    key_file_run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def failing(directory: Path, settings: Any) -> Any:
        raise RuntimeError("fallo inesperado")

    monkeypatch.setattr(restore, "restore_backup", failing)

    with pytest.raises(RuntimeError, match="fallo inesperado"):
        _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))


def test_a_failed_install_on_a_new_destination_with_an_unsettled_notice_says_the_journal_was_not_imported(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _make_destination_new(key_file_run, monkeypatch)
    _unsettled_restore(key_file_run, monkeypatch, signed_copy[1])
    _failing_install(key_file_run, monkeypatch)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 3
    assert "El diario de la copia NO se ha importado porque queda una obligación de purgado sin dejar" in err
    assert err.index("El diario de la copia NO") < err.index("NO está instalada")


def _exposed_previous_key(
    monkeypatch: pytest.MonkeyPatch,
    set_aside_content: bytes | None,
    exposure: SetAsideExposure = SetAsideExposure.RESTRICTED,
) -> Path:
    aside = Path("/keyring-de-prueba/secret.key.anterior")

    def exposed(key: bytes, destination: Path) -> InstalledKey:
        return InstalledKey(key=key, set_aside_path=aside, set_aside_exposure=exposure)

    monkeypatch.setattr("melora.platform.keyring.install_key", exposed)
    monkeypatch.setattr("melora.platform.keyring.read_set_aside_key", lambda path: set_aside_content)
    return aside


def test_an_exposed_previous_key_with_the_same_bytes_says_the_installed_key_is_compromised(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    aside = _exposed_previous_key(monkeypatch, KEY_BYTES)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    captured = capsys.readouterr()
    assert code == 0
    assert "La clave instalada" in captured.err and "comprometida" in captured.err and str(aside) in captured.err
    assert "rótala" not in captured.err and "no generes otra clave" in captured.err
    assert "no permite rotar" in captured.err
    assert "La clave anterior" not in captured.err
    for text in (base64.b64encode(KEY_BYTES).decode(), KEY_BYTES.hex(), repr(KEY_BYTES)):
        assert text not in captured.err and text not in captured.out


@pytest.mark.parametrize("set_aside_content", [OTHER_KEY_BYTES, None])
def test_an_exposed_previous_key_with_other_or_unreadable_bytes_talks_about_the_previous_key(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    set_aside_content: bytes | None,
) -> None:
    _exposed_previous_key(monkeypatch, set_aside_content)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 0
    assert "La clave anterior" in err and "comprometida" in err
    assert "rótala" not in err and "no generes otra clave" in err
    assert "ya se ha dejado con permisos 600" in err


@pytest.mark.parametrize("set_aside_content", [KEY_BYTES, OTHER_KEY_BYTES, None])
def test_an_exposed_previous_key_that_could_not_be_restricted_does_not_claim_the_600(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    set_aside_content: bytes | None,
) -> None:
    _exposed_previous_key(monkeypatch, set_aside_content, SetAsideExposure.EXPOSED_NOT_RESTRICTED)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 0
    assert "ya se ha dejado con permisos 600" not in err and "ya se dejó" not in err
    assert "chmod 600" in err
    assert "rótala" not in err and "no generes otra clave" in err
    assert "no permite rotar" in err
    unreadable = set_aside_content is None
    assert ("ni comprobar su contenido" in err) is unreadable
    assert ("No se pudieron dejar con permisos 600" in err) is not unreadable
    assert ("no se puede descartar que la clave instalada sea la misma" in err.lower()) is unreadable


@pytest.mark.parametrize(
    ("raised", "must_mention", "must_not_mention"),
    [
        (
            UnsafeKeyDestinationError("no es un fichero regular", UnsafeKeyDestinationReason.NOT_REGULAR),
            ("retira o aparta esa entrada",),
            ("chown",),
        ),
        (
            UnsafeKeyDestinationError("pertenece a otro usuario", UnsafeKeyDestinationReason.FOREIGN_OWNER),
            ("retira o aparta esa entrada", "chown", "no arranques `api` antes de instalar la clave"),
            ("arranca `api` una vez",),
        ),
        (
            UnsafeKeyDestinationError("otro dispositivo", UnsafeKeyDestinationReason.OTHER_MOUNT),
            ("copia el fichero de la clave",),
            ("retira o aparta", "chown"),
        ),
        # El texto ya no decide: una excepción genérica con las mismas palabras no trae remedio de propietario.
        (ConfigurationError("pertenece a otro usuario"), ("copia el fichero de la clave",), ("retira o aparta", "chown")),
        (ConfigurationError("no se pudo publicar la clave"), ("copia el fichero de la clave",), ("retira o aparta", "chown")),
    ],
)
def test_the_install_failure_remedy_depends_on_why_the_destination_was_rejected(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    raised: ConfigurationError,
    must_mention: tuple[str, ...],
    must_not_mention: tuple[str, ...],
) -> None:
    def failing(key: bytes, destination: Path) -> InstalledKey:
        raise raised

    monkeypatch.setattr("melora.platform.keyring.install_key", failing)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 3
    assert "NO está instalada" in err
    for fragment in must_mention:
        assert fragment.lower() in err.lower()
    for fragment in must_not_mention:
        assert fragment.lower() not in err.lower()
    if "retira o aparta" in must_mention:
        assert err.lower().index("retira o aparta") < err.lower().index("copia el fichero de la clave")


def test_the_earlier_rejection_of_an_unsafe_destination_gives_the_same_first_remedy(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def rejecting(destination: Path) -> None:
        raise UnsafeKeyDestinationError(
            f"{destination} pertenece a otro usuario (uid 1)", UnsafeKeyDestinationReason.FOREIGN_OWNER
        )

    monkeypatch.setattr("melora.platform.keyring.check_key_destination_writable", rejecting)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 2
    assert "retira o aparta esa entrada" in err and "chown" in err and "No se ha hecho nada" in err
    assert "arranca `api`" not in err.lower().replace("no arranques `api`", "")


@pytest.mark.parametrize(
    ("file_type", "uid", "must_mention", "must_not_mention"),
    [
        (stat.S_IFLNK, None, ("retira o aparta esa entrada",), ("chown",)),
        (stat.S_IFREG, 2000, ("retira o aparta esa entrada", "chown", "no arranques `api`"), ()),
    ],
)
def test_the_real_keyring_rejection_gives_the_remedy_chosen_by_its_type(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    file_type: int,
    uid: int | None,
    must_mention: tuple[str, ...],
    must_not_mention: tuple[str, ...],
) -> None:
    destination = tmp_path / "llavero" / "secret.key"
    destination.parent.mkdir()
    destination.write_bytes(b"x")
    real_lstat = os.lstat

    def fake_lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        real = real_lstat(path, *args, **kwargs)
        if Path(str(path)).name != destination.name:
            return real
        fields = list(tuple(real))
        fields[0] = file_type | 0o600
        if uid is not None:
            fields[4] = uid
        return os.stat_result(tuple(fields))

    monkeypatch.setattr(keyring_module.os, "lstat", fake_lstat)
    monkeypatch.setattr(keyring_module, "_permissions_are_checkable", lambda: True)
    monkeypatch.setattr(keyring_module.os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr("melora.platform.keyring.check_key_destination_writable", _REAL_CHECK_KEY_DESTINATION)
    monkeypatch.setattr(
        "melora.platform.config.load_keyring_settings",
        lambda: KeyringSettings(secret_key_file=None, inline_secret_key=None, default_key_file=destination),
    )

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    err = capsys.readouterr().err
    assert code == 2
    for fragment in must_mention:
        assert fragment.lower() in err.lower()
    for fragment in must_not_mention:
        assert fragment.lower() not in err.lower()


def test_an_incomplete_restore_still_installs_the_key_and_exits_3(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def incomplete(directory: Path, settings: Any) -> Any:
        key_file_run.events.append("restore")
        raise restore.RestoreIncompleteAfterDatabaseError("ficheros sin restaurar")

    monkeypatch.setattr(restore, "restore_backup", incomplete)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    assert code == 3
    assert key_file_run.events == ["check", "restore", "install"]
    assert "secret.key.anterior" in capsys.readouterr().err


def test_an_unsettled_notice_installs_the_key_too(
    key_file_run: _Run,
    signed_copy: tuple[Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _make_destination_new(key_file_run, monkeypatch)
    plan = SimpleNamespace(manifest=signed_copy[1])

    async def unsettled(directory: Path, settings: Any) -> Any:
        key_file_run.events.append("restore")
        return SimpleNamespace(
            plan=plan,
            files=SimpleNamespace(media=0, artwork=0, avatars=0),
            purge_notice=restore.PurgeNoticeStatus.FAILED,
            purge_backup_taken_at=None,
            purge_last_purge_at=None,
        )

    monkeypatch.setattr(restore, "restore_backup", unsettled)

    assert _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES)) == 3
    assert key_file_run.events == ["check", "restore", "install"]


def test_a_destination_that_is_not_new_installs_the_key_too(
    key_file_run: _Run, signed_copy: tuple[Path, SimpleNamespace], tmp_path: Path
) -> None:
    assert _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES)) == 0
    assert key_file_run.events == ["check", "restore", "install"]


def test_without_key_file_no_key_function_is_called(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*arguments: Any) -> None:
        raise AssertionError("sin --key-file no se toca el llavero")

    monkeypatch.setattr("melora.platform.keyring.check_key_destination_writable", forbidden)
    monkeypatch.setattr("melora.platform.keyring.install_key", forbidden)

    assert _restore(signed_copy[0]) == 0
    assert run.restore_calls == 1


def test_the_real_install_writes_the_supplied_key_and_sets_the_previous_one_aside_intact(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    keyring_directory = tmp_path / "keyring"
    keyring_directory.mkdir()
    destination = keyring_directory / "secret.key"
    previous = base64.b64encode(OTHER_KEY_BYTES).decode() + "\n"
    destination.write_text(previous, encoding="ascii")
    settings = KeyringSettings(secret_key_file=None, inline_secret_key=None, default_key_file=destination)
    monkeypatch.setattr("melora.platform.config.load_keyring_settings", lambda: settings)

    code = _restore_with_key_file(signed_copy[0], _write_key(tmp_path, KEY_BYTES))

    assert code == 0
    assert read_key_source(destination) == KEY_BYTES
    set_aside = [path for path in keyring_directory.iterdir() if path != destination]
    assert len(set_aside) == 1
    assert set_aside[0].read_text(encoding="ascii") == previous


def test_without_yes_the_key_file_is_not_read(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = _restore_with_key_file(signed_copy[0], tmp_path / "no-existe.key", yes=False)

    assert code == 0
    assert run.restore_calls == 0
    assert "--yes" in capsys.readouterr().out
