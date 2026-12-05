"""`melora restore` autentica el instance_id de la copia con la clave maestra antes de tocar nada. Sin base."""

from __future__ import annotations

import base64
import hashlib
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
from melora.platform.keyring import Keyring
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


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, signed_copy: tuple[Path, SimpleNamespace]) -> _Run:
    media = tmp_path / "cli-media"
    media.mkdir()
    monkeypatch.setattr("melora.media.servable_audio.DEFAULT_MEDIA_ROOT", media)
    state = _Run()
    copy, manifest = signed_copy
    plan = SimpleNamespace(manifest=manifest)

    def assess(settings: Any, directory: Path, instance_id: str) -> NewInstanceAssessment:
        state.assessed_instance_ids.append(instance_id)
        return NewInstanceAssessment(None, "prueba")

    async def zero_connections(engine: Any, settings: Any) -> int:
        state.connection_counts += 1
        return 0

    async def fake_restore(directory: Path, settings: Any) -> Any:
        state.restore_calls += 1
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
    return KeyringSettings(secret_key_file=file, inline_secret_key=inline)


def _restore_with_key_file(copy: Path, key_file: Path, yes: bool = True) -> int:
    namespace = Namespace(backup_directory=str(copy), yes=yes, key_file=str(key_file))
    return cli._restore(SimpleNamespace(owner_database_url="postgresql+asyncpg://u:p@localhost/db"), namespace)  # type: ignore[arg-type]


@pytest.fixture
def key_file_run(run: _Run, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Run:
    monkeypatch.setattr("melora.platform.config.load_keyring_settings", lambda: _keyring_settings())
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


def test_without_yes_the_key_file_is_not_read(
    run: _Run, signed_copy: tuple[Path, SimpleNamespace], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = _restore_with_key_file(signed_copy[0], tmp_path / "no-existe.key", yes=False)

    assert code == 0
    assert run.restore_calls == 0
    assert "--yes" in capsys.readouterr().out
