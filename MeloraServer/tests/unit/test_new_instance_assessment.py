from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from melora.backup.new_instance import FreshnessEvidence, NotNewInstanceReason
from melora.backup.new_instance_assessment import assess_new_instance, describe_assessment
from melora.platform.safe_read import path_presence
from melora.platform.security_journal.checkpoint import CheckpointReading, CheckpointState, UnverifiableReason
from melora.platform.security_journal.format import SUBJECTLESS_KIND
from melora.platform.security_journal.startup import MirrorState

COPY_ID = "copy-instance"
DEST_ID = "dest-instance"
COPY_MARK = "20261201T100000Z"
OLDER_MARK = "20261101T100000Z"

_OTHER_INSTANCE = CheckpointReading(CheckpointState.UNVERIFIABLE, reason=UnverifiableReason.OTHER_INSTANCE)
_KEYRING: Any = object()


@pytest.fixture
def copy_directory(tmp_path: Path) -> Path:
    parent = tmp_path / "backups" / COPY_ID
    for mark in (OLDER_MARK, COPY_MARK):
        (parent / mark).mkdir(parents=True)
    return parent / COPY_MARK


def _assess(
    copy_directory: Path,
    tmp_path: Path,
    *,
    keyring: Any = _KEYRING,
    state: MirrorState | None = MirrorState(DEST_ID, 1, 1),
    journal_reader=None,
    checkpoint: CheckpointReading = _OTHER_INSTANCE,
    presence=path_presence,
    instance_id: str = COPY_ID,
):
    def unused(_path: Path) -> list[dict[str, Any]]:
        raise AssertionError("no se debia leer el diario")

    return assess_new_instance(
        copy_directory=copy_directory,
        copy_instance_id=instance_id,
        backup_root=tmp_path / "backups",
        journal_presence=presence,
        keyring=keyring,
        journal_file=tmp_path / "journal.jsonl",
        checkpoint_file=tmp_path / "journal.checkpoint",
        read_destination_state=lambda: state,
        read_journal=journal_reader or unused,
        read_checkpoint_file=lambda _path, _keyring, _instance_id: checkpoint,
    )


def _initialized_only(_path: Path) -> list[dict[str, Any]]:
    return [{"kind": SUBJECTLESS_KIND, "instance_id": DEST_ID}]


def test_absent_journal_is_a_new_instance(copy_directory: Path, tmp_path: Path) -> None:
    result = _assess(copy_directory, tmp_path)

    assert result.could_not_check is None
    assert result.verdict is not None and result.verdict.is_new_instance
    assert result.verdict.freshness is FreshnessEvidence.NOT_PROVEN
    assert "instancia nueva" in describe_assessment(result)


def test_journal_with_only_initialization_is_a_new_instance(copy_directory: Path, tmp_path: Path) -> None:
    (tmp_path / "journal.jsonl").write_text("linea\n")

    result = _assess(copy_directory, tmp_path, journal_reader=_initialized_only)

    assert result.verdict is not None and result.verdict.is_new_instance


def test_unreadable_journal_counts_as_history_not_as_absent(copy_directory: Path, tmp_path: Path) -> None:
    (tmp_path / "journal.jsonl").write_text("basura\n")

    def broken(_path: Path) -> list[dict[str, Any]]:
        raise ValueError("cadena rota")

    result = _assess(copy_directory, tmp_path, journal_reader=broken)

    assert result.verdict is not None
    assert not result.verdict.is_new_instance
    assert result.verdict.reasons == (NotNewInstanceReason.JOURNAL_HAS_HISTORY,)


def test_journal_with_more_records_is_history(copy_directory: Path, tmp_path: Path) -> None:
    (tmp_path / "journal.jsonl").write_text("linea\n")

    def two_records(path: Path) -> list[dict[str, Any]]:
        return _initialized_only(path) + [{"kind": "user_deleted", "instance_id": DEST_ID}]

    result = _assess(copy_directory, tmp_path, journal_reader=two_records)

    assert result.verdict is not None
    assert result.verdict.reasons == (NotNewInstanceReason.JOURNAL_HAS_HISTORY,)


def test_newer_sibling_is_reported_with_its_mark(tmp_path: Path) -> None:
    parent = tmp_path / "backups" / COPY_ID
    newer = "20261202T100000Z"
    for mark in (COPY_MARK, newer):
        (parent / mark).mkdir(parents=True)

    result = _assess(parent / COPY_MARK, tmp_path)

    assert result.verdict is not None
    assert result.verdict.newer_backup_marks == (newer,)
    assert result.verdict.reasons == (NotNewInstanceReason.NEWER_BACKUP_EXISTS,)
    text = describe_assessment(result)
    assert newer in text and "NO se reconoció" in text


@pytest.mark.parametrize("unsafe_id", [".", "..", "/abs", "a/b", "C:\\x", ""])
def test_an_instance_id_that_is_not_one_path_component_gives_no_verdict(
    unsafe_id: str, copy_directory: Path, tmp_path: Path
) -> None:
    # Una carpeta que, de listarse, haria salir «es nueva»: ninguna copia posterior a la elegida.
    trap = tmp_path / "trap"
    (trap / COPY_MARK).mkdir(parents=True)

    result = _assess(copy_directory, tmp_path, instance_id=unsafe_id)

    assert result.verdict is None
    assert result.could_not_check == "identificador de instancia no válido"


def test_an_absolute_or_climbing_id_never_lists_the_folder_it_points_to(
    copy_directory: Path, tmp_path: Path
) -> None:
    trap = tmp_path / "trap"
    (trap / COPY_MARK).mkdir(parents=True)

    for hostile_id in (str(trap), "../trap"):
        result = _assess(trap / COPY_MARK, tmp_path, instance_id=hostile_id)

        assert result.verdict is None
        assert result.could_not_check == "identificador de instancia no válido"


def test_an_instance_directory_that_resolves_outside_the_backup_root_gives_no_verdict(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    (outside / COPY_MARK).mkdir(parents=True)
    root = tmp_path / "backups"
    root.mkdir()
    try:
        (root / COPY_ID).symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("no se pueden crear enlaces simbolicos aqui")

    result = _assess(outside / COPY_MARK, tmp_path)

    assert result.verdict is None
    assert "bajo la raíz" in (result.could_not_check or "")


def test_a_newer_partial_sibling_counts_as_a_newer_backup(tmp_path: Path) -> None:
    parent = tmp_path / "backups" / COPY_ID
    newer_partial = "20261202T100000Z.partial"
    for name in (COPY_MARK, newer_partial):
        (parent / name).mkdir(parents=True)

    result = _assess(parent / COPY_MARK, tmp_path)

    assert result.verdict is not None
    assert result.verdict.reasons == (NotNewInstanceReason.NEWER_BACKUP_EXISTS,)
    assert result.verdict.newer_backup_marks == (newer_partial,)


def test_the_copy_itself_and_older_siblings_are_not_newer(copy_directory: Path, tmp_path: Path) -> None:
    result = _assess(copy_directory, tmp_path)

    assert result.verdict is not None and result.verdict.newer_backup_marks == ()


def test_missing_destination_table_is_not_an_error(copy_directory: Path, tmp_path: Path) -> None:
    result = _assess(copy_directory, tmp_path, state=None)

    assert result.could_not_check is None
    assert result.verdict is not None and result.verdict.is_new_instance


def test_usable_checkpoint_attests_freshness(copy_directory: Path, tmp_path: Path) -> None:
    result = _assess(copy_directory, tmp_path, checkpoint=CheckpointReading(CheckpointState.USABLE, 5, "ab"))

    assert result.verdict is not None and result.verdict.freshness is FreshnessEvidence.ATTESTED


def test_absent_checkpoint_does_not_reject(copy_directory: Path, tmp_path: Path) -> None:
    result = _assess(copy_directory, tmp_path, checkpoint=CheckpointReading(CheckpointState.ABSENT))

    assert result.verdict is not None and result.verdict.is_new_instance


def test_database_failure_gives_no_verdict(copy_directory: Path, tmp_path: Path) -> None:
    def failing() -> MirrorState | None:
        raise OSError("sin red")

    result = assess_new_instance(
        copy_directory=copy_directory,
        copy_instance_id=COPY_ID,
        backup_root=tmp_path / "backups",
        keyring=_KEYRING,
        journal_file=tmp_path / "journal.jsonl",
        checkpoint_file=tmp_path / "journal.checkpoint",
        read_destination_state=failing,
    )

    assert result.verdict is None
    assert "OSError" in (result.could_not_check or "")
    assert "no se pudo comprobar" in describe_assessment(result)


def test_missing_keyring_gives_no_verdict(copy_directory: Path, tmp_path: Path) -> None:
    result = _assess(copy_directory, tmp_path, keyring=None)

    assert result.verdict is None
    assert "llavero" in (result.could_not_check or "")


def test_missing_instance_directory_gives_no_verdict(tmp_path: Path) -> None:
    result = _assess(tmp_path / "no-existe" / COPY_MARK, tmp_path)

    assert result.verdict is None
    assert "hermanas" in (result.could_not_check or "")


def test_copy_outside_its_instance_directory_gives_no_verdict(copy_directory: Path, tmp_path: Path) -> None:
    moved = tmp_path / "restore" / COPY_MARK
    moved.mkdir(parents=True)

    result = _assess(moved, tmp_path)

    assert result.verdict is None
    assert "no está en la carpeta de copias de su instancia" in (result.could_not_check or "")


def test_copy_that_is_a_symlink_gives_no_verdict(copy_directory: Path, tmp_path: Path) -> None:
    link = copy_directory.parent / "20261203T100000Z"
    try:
        link.symlink_to(copy_directory, target_is_directory=True)
    except OSError:
        pytest.skip("no se pueden crear enlaces simbolicos aqui")

    result = _assess(link, tmp_path)

    assert result.verdict is None
    assert "no está en la carpeta de copias de su instancia" in (result.could_not_check or "")


def test_journal_presence_that_cannot_be_checked_gives_no_verdict(copy_directory: Path, tmp_path: Path) -> None:
    result = _assess(copy_directory, tmp_path, presence=lambda _path: None)

    assert result.verdict is None
    assert "diario" in (result.could_not_check or "")


def test_journal_that_is_a_symlink_counts_as_history(copy_directory: Path, tmp_path: Path) -> None:
    target = tmp_path / "otro.jsonl"
    target.write_text("linea\n")
    try:
        (tmp_path / "journal.jsonl").symlink_to(target)
    except OSError:
        pytest.skip("no se pueden crear enlaces simbolicos aqui")

    result = _assess(copy_directory, tmp_path)

    assert result.verdict is not None
    assert result.verdict.reasons == (NotNewInstanceReason.JOURNAL_HAS_HISTORY,)


def test_configuration_error_building_the_inputs_gives_no_verdict(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from melora.entrypoints import cli
    from melora.platform import config
    from melora.platform import keyring as keyring_module
    from melora.platform.errors import ConfigurationError

    def failing() -> Path:
        raise ConfigurationError("ruta invalida")

    monkeypatch.setattr(config, "load_keyring_settings", lambda: None)
    monkeypatch.setattr(keyring_module, "load_keyring_if_present", lambda _settings: None)
    monkeypatch.setattr(config, "security_journal_directory", failing)

    result = cli._assess_restore_destination(
        None, tmp_path / "backups" / COPY_ID / COPY_MARK, COPY_ID  # type: ignore[arg-type]
    )

    assert result.verdict is None
    assert "ConfigurationError" in (result.could_not_check or "")
    assert "ruta invalida" not in (result.could_not_check or "")
