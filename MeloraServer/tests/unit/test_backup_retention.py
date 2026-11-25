"""Retencion de copias (`purge_old_backups`): solo contra `tmp_path`, sin base."""

from __future__ import annotations

import logging
import os
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from melora.backup.backup_pass import BackupPassStatus, run_backup_pass
from melora.backup.database_dump import DumpedDatabase, finalize_backup
from melora.backup.manifest import (
    MANIFEST_FILE_NAME,
    BackupManifest,
    DatabaseSection,
    KeyringSection,
    write_manifest_atomically,
)
from melora.backup.retention import (
    PURGING_SUFFIX,
    RETAINED_BACKUP_COUNT,
    BackupRootMissingError,
    UncountedBackup,
    latest_good_backup,
    purge_old_backups,
    scan_backups,
)
from tests.unit.test_backup_pass import _FakeConnection, _FakeEngine


def _stamp(day: int) -> str:
    return f"202611{day:02d}T030000Z"


def _make_backup(
    instance_dir: Path,
    name: str,
    *,
    valid: bool = True,
    instance_id: str | None = None,
    started_at_override: str | None = None,
    finished_at_override: str | None = None,
) -> Path:
    directory = instance_dir / name
    (directory / "media").mkdir(parents=True)
    (directory / "database.dump").write_bytes(b"PGDMP-fake")
    (directory / "media" / "a.bin").write_bytes(b"audio")
    if valid:
        started_at = f"{name[0:4]}-{name[4:6]}-{name[6:8]}T{name[9:11]}:{name[11:13]}:{name[13:15]}Z"
        manifest = BackupManifest(
            instance_id=instance_dir.name if instance_id is None else instance_id,
            started_at=started_at if started_at_override is None else started_at_override,
            finished_at=started_at if finished_at_override is None else finished_at_override,
            database=DatabaseSection("database.dump", "custom", "0" * 64, 10, "0076", 1, "17", "17"),
            keyring=KeyringSection((1,), (1,)),
        )
        write_manifest_atomically(directory, manifest)
    else:
        (directory / MANIFEST_FILE_NAME).write_text("{no es json", encoding="utf-8")
    return directory


def _names(instance_dir: Path) -> set[str]:
    return {entry.name for entry in instance_dir.iterdir()}


def test_latest_good_backup_is_the_newest_valid_one_and_none_when_there_is_none(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    instance_dir.mkdir()
    assert latest_good_backup(instance_dir) is None

    _make_backup(instance_dir, _stamp(3))
    newest = _make_backup(instance_dir, _stamp(5))
    _make_backup(instance_dir, _stamp(9), valid=False)
    # Un `.partial` real es un volcado abandonado, completo y con manifiesto valido: la exclusion NO puede venir de
    # estar vacio, y es la mas nueva, asi que si contara ganaria.
    # El mecanismo, por si alguien lo lee aqui: no hay comprobacion de sufijo. `_judge_backup` exige que el nombre
    # COMPLETO parsee como sello (`TIMESTAMP_FORMAT`), y `<sello>.partial` no parsea, asi que ni siquiera cuenta como
    # directorio de copia. Decirlo «por el sufijo» describe la propiedad, no lo que hace el codigo.
    _make_backup(instance_dir, f"{_stamp(10)}.partial")

    assert latest_good_backup(instance_dir) == newest


_NOW = datetime(2026, 11, 23, 12, 0, 0, tzinfo=UTC)


def test_a_missing_instance_directory_under_an_existing_root_means_first_time_not_an_error(tmp_path: Path) -> None:
    # Primera copia: la raiz existe y `<instance_id>` no existe hasta que se hace.
    missing = tmp_path / "inst"
    assert scan_backups(missing, _NOW) == ([], [])
    assert latest_good_backup(missing, now=_NOW) is None


def test_purge_on_a_missing_instance_directory_is_a_quiet_no_op(tmp_path: Path) -> None:
    result = purge_old_backups(tmp_path / "inst" / _stamp(1), now=_NOW)
    assert (result.kept, result.purged, result.failed, result.uncounted) == ((), (), (), ())


def test_a_missing_backup_root_is_a_failure_not_a_new_install(tmp_path: Path) -> None:
    # Volumen sin montar o MELORA_BACKUP_DIR mal apuntado: falta el PADRE, no solo `<instance_id>`.
    missing = tmp_path / "no-montado" / "inst"
    with pytest.raises(BackupRootMissingError):
        scan_backups(missing, _NOW)
    with pytest.raises(BackupRootMissingError):
        latest_good_backup(missing, now=_NOW)
    with pytest.raises(BackupRootMissingError):
        purge_old_backups(missing / _stamp(1), now=_NOW)
    assert not (tmp_path / "no-montado").exists()  # y no crea nada por el camino


def _make_instance_dir_unreadable(monkeypatch: pytest.MonkeyPatch, instance_dir: Path) -> None:
    real_iterdir = Path.iterdir

    # El EACCES real no se reproduce en este Windows: se simula haciendo que `iterdir` lance PermissionError.
    def iterdir(self: Path):  # noqa: ANN202
        if self == instance_dir:
            raise PermissionError(13, "Permission denied")
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)


def test_an_unreadable_instance_directory_is_not_no_backups(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    instance_dir = tmp_path / "inst"
    instance_dir.mkdir()
    _make_instance_dir_unreadable(monkeypatch, instance_dir)
    with pytest.raises(PermissionError):
        scan_backups(instance_dir, _NOW)
    with pytest.raises(PermissionError):
        latest_good_backup(instance_dir, now=_NOW)


def test_purge_on_an_unreadable_instance_directory_fails_instead_of_purging_blind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 10)]
    _make_instance_dir_unreadable(monkeypatch, instance_dir)
    with pytest.raises(PermissionError):
        purge_old_backups(created[-1], now=_NOW)
    monkeypatch.undo()
    assert _names(instance_dir) == {_stamp(day) for day in range(1, 10)}


def _link_source(instance_dir: Path) -> Path | None:
    return latest_good_backup(instance_dir, now=_NOW)


def test_a_future_dated_directory_is_never_the_link_source(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    honest = _make_backup(instance_dir, _stamp(20))
    _make_backup(instance_dir, "20261201T030000Z")  # coherente consigo misma, pero del futuro
    assert _link_source(instance_dir) == honest


def test_the_future_slack_is_one_hour(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    within = _make_backup(instance_dir, "20261123T125900Z")  # 59 min por delante: reloj algo adelantado
    assert _link_source(instance_dir) == within
    _make_backup(instance_dir, "20261123T130100Z")  # 61 min: fuera
    assert _link_source(instance_dir) == within


def test_a_manifest_from_another_instance_is_not_a_link_source(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    honest = _make_backup(instance_dir, _stamp(20))
    _make_backup(instance_dir, _stamp(21), instance_id="otra-instancia")
    assert _link_source(instance_dir) == honest


def test_a_manifest_date_that_does_not_match_the_name_is_not_a_link_source(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    honest = _make_backup(instance_dir, _stamp(20))
    _make_backup(instance_dir, _stamp(21), started_at_override="2026-11-05T03:00:00Z")
    assert _link_source(instance_dir) == honest


def test_a_far_future_finished_at_is_not_a_link_source_and_costs_no_slot(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(14, 21)]
    planted = _make_backup(instance_dir, _stamp(21), finished_at_override="2099-01-01T00:00:00Z")
    assert _link_source(instance_dir) == created[-1]
    result = purge_old_backups(created[-1], now=_NOW)
    assert result.purged == ()
    assert _names(instance_dir) == {*(path.name for path in created), planted.name}


def test_a_finished_at_within_the_slack_still_counts(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    _make_backup(instance_dir, _stamp(20))
    slow = _make_backup(instance_dir, _stamp(21), finished_at_override="2026-11-23T12:59:00Z")
    assert _link_source(instance_dir) == slow


def test_a_finished_at_before_started_at_is_not_a_link_source(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    honest = _make_backup(instance_dir, _stamp(20))
    _make_backup(instance_dir, _stamp(21), finished_at_override="2026-11-21T02:59:59Z")
    assert _link_source(instance_dir) == honest


def test_a_manifest_written_by_the_real_writer_counts_as_a_good_backup(tmp_path: Path) -> None:
    # Todo lo demas de este fichero fabrica sus manifiestos a mano; si el formato de las fechas del productor
    # divergiera del que lee la retencion, ninguna copia real contaria como buena y esas pruebas seguirian verdes.
    instance_dir = tmp_path / "inst"
    started = datetime(2026, 11, 20, 3, 0, 0, tzinfo=UTC)
    partial = instance_dir / f"{_stamp(20)}.partial"
    partial.mkdir(parents=True)
    (partial / "database.dump").write_bytes(b"PGDMP-fake")
    dumped = DumpedDatabase(
        partial_dir=partial,
        instance_dir=instance_dir,
        started=started,
        instance_id=instance_dir.name,
        alembic_revision="0076",
        journal_generation=1,
        key_versions=(1,),
        digest_key_versions=(1,),
        server_version="17",
        pg_dump_version="17",
        dump_sha256="0" * 64,
        dump_bytes=len(b"PGDMP-fake"),
    )

    produced = finalize_backup(dumped, clock=lambda: started + timedelta(seconds=30))

    assert _link_source(instance_dir) == produced.directory
    assert purge_old_backups(produced.directory, now=_NOW).kept == (produced.directory.name,)


def test_a_coherent_backup_is_still_the_link_source(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    _make_backup(instance_dir, _stamp(20))
    newest = _make_backup(instance_dir, _stamp(21))
    assert _link_source(instance_dir) == newest


def test_a_backup_without_its_dump_is_not_good_and_does_not_displace_a_real_one(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 8)]
    manifest_only = _make_backup(instance_dir, _stamp(8))
    (manifest_only / "database.dump").unlink()
    assert _link_source(instance_dir) == created[-1]
    result = purge_old_backups(created[-1], now=_NOW)
    assert result.purged == ()
    assert _names(instance_dir) == {*(_stamp(day) for day in range(1, 9))}


def test_a_dump_of_a_different_size_than_the_manifest_is_not_good(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    honest = _make_backup(instance_dir, _stamp(20))
    truncated = _make_backup(instance_dir, _stamp(21))
    (truncated / "database.dump").write_bytes(b"PGD")
    assert _link_source(instance_dir) == honest


def test_future_named_backups_never_cost_the_real_newest_backup(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    futures = [_make_backup(instance_dir, f"202612{day:02d}T030000Z") for day in range(1, 8)]
    tonight = _make_backup(instance_dir, _stamp(22))
    result = purge_old_backups(tonight, now=_NOW)
    assert result.purged == ()
    assert _names(instance_dir) == {f.name for f in futures} | {tonight.name}


def test_future_named_backups_do_not_evict_a_real_backup_when_the_real_ones_fill_the_slots(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    futures = [_make_backup(instance_dir, f"202612{day:02d}T030000Z") for day in range(1, 8)]
    real = [_make_backup(instance_dir, _stamp(day)) for day in range(14, 20)]  # seis copias reales
    tonight = _make_backup(instance_dir, _stamp(22))  # con la nueva, siete: no sobra ninguna
    result = purge_old_backups(tonight, now=_NOW)
    assert result.purged == ()
    assert _names(instance_dir) == {f.name for f in futures} | {r.name for r in real} | {tonight.name}


def test_a_backup_left_out_is_logged_by_name_and_reason_without_paths(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    instance_dir = tmp_path / "inst"
    honest = _make_backup(instance_dir, _stamp(20))
    moved = _make_backup(instance_dir, _stamp(21), instance_id="otra-instancia")
    no_dump = _make_backup(instance_dir, _stamp(22))
    (no_dump / "database.dump").unlink()
    (instance_dir / "notas").mkdir()
    with caplog.at_level(logging.WARNING, logger="melora.backup.retention"):
        purge_old_backups(honest, now=_NOW)
    messages = [record.getMessage() for record in caplog.records]
    assert any(moved.name in m and "instance_id_mismatch" in m for m in messages)
    assert any(no_dump.name in m and "dump_missing_or_wrong_size" in m for m in messages)
    assert not any("notas" in m for m in messages)
    assert not any(str(tmp_path) in m or os.sep in m for m in messages)


def test_after_a_backwards_clock_jump_the_new_backup_is_kept_and_listed(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    # Siete copias con nombre y fechas MAS NUEVOS (dentro de la holgura) que la recien hecha.
    older_clock = [_make_backup(instance_dir, f"20261123T12{minute:02d}00Z") for minute in range(10, 17)]
    tonight = _make_backup(instance_dir, "20261123T110000Z")
    result = purge_old_backups(tonight, now=_NOW)
    assert tonight.exists()
    assert tonight.name in result.kept
    assert len(result.kept) == RETAINED_BACKUP_COUNT
    assert result.purged == (older_clock[0].name,)
    assert not older_clock[0].exists()


def test_a_purging_leftover_without_a_timestamp_name_is_not_deleted(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 8)]
    foreign = instance_dir / "datos-del-usuario.purging"
    (foreign / "dentro").mkdir(parents=True)
    own_leftover = _make_backup(instance_dir, _stamp(20) + PURGING_SUFFIX)
    purge_old_backups(created[-1])
    assert (foreign / "dentro").is_dir()
    assert not own_leftover.exists()


def test_the_retained_count_is_seven() -> None:
    assert RETAINED_BACKUP_COUNT == 7


def test_seven_or_fewer_good_backups_delete_nothing(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 8)]
    result = purge_old_backups(created[-1])
    assert result.purged == () and result.failed == ()
    assert _names(instance_dir) == {path.name for path in created}


def test_the_oldest_surplus_good_backups_are_purged(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 11)]
    result = purge_old_backups(created[-1])
    assert set(result.purged) == {_stamp(1), _stamp(2), _stamp(3)}
    assert _names(instance_dir) == {_stamp(day) for day in range(4, 11)}


def test_unreadable_partial_and_foreign_entries_do_not_count_and_are_not_deleted(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(10, 18)]  # 8 buenas
    _make_backup(instance_dir, _stamp(2), valid=False)
    _make_backup(instance_dir, _stamp(3) + ".partial")
    (instance_dir / "notas").mkdir()
    result = purge_old_backups(created[-1])
    assert result.purged == (_stamp(10),)
    assert _names(instance_dir) == {
        *(_stamp(day) for day in range(11, 18)),
        _stamp(2),
        _stamp(3) + ".partial",
        "notas",
    }


def test_another_instance_is_never_touched(tmp_path: Path) -> None:
    mine = tmp_path / "inst"
    other = tmp_path / "other"
    for day in range(1, 11):
        _make_backup(other, _stamp(day))
    created = [_make_backup(mine, _stamp(day)) for day in range(1, 10)]
    purge_old_backups(created[-1])
    assert len(_names(other)) == 10
    assert len(_names(mine)) == 7


def test_the_new_backup_is_never_deleted_even_if_its_name_looks_old(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    for day in range(10, 18):
        _make_backup(instance_dir, _stamp(day))
    new = _make_backup(instance_dir, _stamp(1))  # reloj atrasado: parece la mas antigua
    result = purge_old_backups(new)
    assert new.exists()
    assert _stamp(1) not in result.purged


def test_an_interrupted_delete_never_leaves_a_directory_without_the_purging_suffix(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 9)]  # sobra la 1
    victim = _stamp(1)

    def interrupted_remove(directory: Path) -> None:
        # Borra la mitad y se interrumpe: el estado en disco es el de un proceso muerto a mitad.
        (directory / "media" / "a.bin").unlink()
        raise OSError("interrumpido")

    result = purge_old_backups(created[-1], remove_tree=interrupted_remove)
    assert result.failed == (victim + PURGING_SUFFIX,)
    assert victim not in _names(instance_dir)  # el nombre final ya no existe: no puede pasar por copia buena
    assert victim + PURGING_SUFFIX in _names(instance_dir)

    # Una pasada posterior termina el borrado, aunque ya no sobre ninguna copia buena.
    again = purge_old_backups(created[-1])
    assert again.failed == ()
    assert victim + PURGING_SUFFIX not in _names(instance_dir)
    assert len(_names(instance_dir)) == 7


def test_purging_leftovers_are_not_counted_as_good_backups(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 8)]
    # Copia valida a medias renombrada: su manifiesto sigue ahi, pero no debe contar.
    leftover = _make_backup(instance_dir, _stamp(20) + PURGING_SUFFIX)
    result = purge_old_backups(created[-1], remove_tree=lambda directory: None)
    assert result.kept == tuple(_stamp(day) for day in range(7, 0, -1))
    assert result.purged == ()
    assert leftover.exists()  # remove_tree de prueba no borra: solo se comprueba que se intento y no conto


@pytest.mark.skipif(os.name == "nt", reason="los enlaces simbolicos exigen privilegios en Windows")
def test_symlinks_are_not_followed(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious").write_text("x")
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(2, 10)]
    os.symlink(outside, instance_dir / _stamp(1))
    purge_old_backups(created[-1])
    assert (outside / "precious").exists()
    assert (instance_dir / _stamp(1)).is_symlink()


@pytest.mark.skipif(os.name == "nt", reason="los enlaces simbolicos exigen privilegios en Windows")
def test_a_purging_entry_that_is_a_symlink_is_not_followed_and_leaves_a_trace(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    instance_dir = tmp_path / "inst"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious").write_text("x")
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 8)]
    link = instance_dir / (_stamp(20) + PURGING_SUFFIX)
    os.symlink(outside, link)
    with caplog.at_level(logging.WARNING, logger="melora.backup.retention"):
        purge_old_backups(created[-1], now=_NOW)
    assert (outside / "precious").exists()
    assert link.is_symlink()
    messages = [record.getMessage() for record in caplog.records]
    assert any(link.name in m and "symlink_purging" in m for m in messages)


def test_an_unreadable_entry_is_skipped_with_a_trace_and_the_rest_is_still_purged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 10)]
    unreadable = instance_dir / _stamp(15)
    unreadable.mkdir()
    unreadable_leftover = instance_dir / (_stamp(16) + PURGING_SUFFIX)
    unreadable_leftover.mkdir()
    real_is_symlink = Path.is_symlink

    # Este Windows no reproduce el EACCES de Python 3.12 sobre una entrada ilegible: se simula parcheando el predicado.
    def is_symlink(self: Path) -> bool:
        if self.name in {unreadable.name, unreadable_leftover.name}:
            raise PermissionError(13, "Permission denied")
        return real_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)
    with caplog.at_level(logging.WARNING, logger="melora.backup.retention"):
        result = purge_old_backups(created[-1], now=_NOW)
    assert result.kept == tuple(_stamp(day) for day in range(9, 2, -1))
    assert result.purged == (_stamp(2), _stamp(1))
    assert unreadable.exists()
    assert unreadable_leftover.exists()
    # Una entrada con nombre de copia que no se puede inspeccionar se EXPLICA (no desaparece) y no se borra.
    assert result.uncounted == (UncountedBackup(name=unreadable.name, reason="unreadable"),)
    messages = [record.getMessage() for record in caplog.records]
    assert any(unreadable.name in m and "PermissionError" in m for m in messages)
    assert any(unreadable_leftover.name in m and "PermissionError" in m for m in messages)


@pytest.mark.skipif(os.name == "nt", reason="un salto de linea no se puede usar en un nombre en Windows")
def test_a_directory_name_with_a_newline_cannot_forge_a_log_line(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    instance_dir = tmp_path / "inst"
    honest = _make_backup(instance_dir, _stamp(20))
    hostile = instance_dir / "falso\nERROR inventado"
    hostile.mkdir()
    real_is_symlink = Path.is_symlink

    # Los nombres que no son marca de tiempo no se registran por el camino normal: se fuerza el aviso de entrada
    # ilegible, que si emite el nombre de cualquier entrada.
    def is_symlink(self: Path) -> bool:
        if self.name == hostile.name:
            raise PermissionError(13, "Permission denied")
        return real_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)
    with caplog.at_level(logging.WARNING, logger="melora.backup.retention"):
        purge_old_backups(honest, now=_NOW)
    messages = [record.getMessage() for record in caplog.records]
    assert any("falso" in m for m in messages)
    assert all("\n" not in m for m in messages)


def test_hard_links_survive_the_purge_of_the_oldest_backup(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 9)]
    os.link(created[0] / "media" / "a.bin", created[-1] / "media" / "linked.bin")
    purge_old_backups(created[-1])
    assert (created[-1] / "media" / "linked.bin").read_bytes() == b"audio"


class _PassBackup:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.manifest = None


def _pass_with(directory: Path, purge: object, *, backup_error: BaseException | None = None) -> object:
    async def create_backup(settings: object, keyring: object, **_options: object) -> _PassBackup:
        if backup_error is not None:
            raise backup_error
        return _PassBackup(directory)

    return run_backup_pass(
        _FakeEngine(_FakeConnection(acquired=True)),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        create_backup=create_backup,  # type: ignore[arg-type]
        purge=purge,  # type: ignore[arg-type]
    )


async def test_the_pass_purges_after_the_new_backup_is_done(tmp_path: Path) -> None:
    calls: list[Path] = []
    outcome = await _pass_with(tmp_path / "inst" / _stamp(5), lambda directory: calls.append(directory))  # type: ignore[attr-defined]
    assert outcome.status is BackupPassStatus.DONE  # type: ignore[attr-defined]
    assert calls == [tmp_path / "inst" / _stamp(5)]


async def test_a_failed_backup_does_not_purge(tmp_path: Path) -> None:
    calls: list[Path] = []
    outcome = await _pass_with(  # type: ignore[attr-defined]
        tmp_path, lambda directory: calls.append(directory), backup_error=OSError("disco lleno")
    )
    assert outcome.status is BackupPassStatus.FAILED  # type: ignore[attr-defined]
    assert calls == []


async def test_a_purge_failure_does_not_turn_a_good_backup_into_a_failed_one(tmp_path: Path) -> None:
    boom = OSError("volumen de solo lectura")

    def failing_purge(_directory: Path) -> None:
        raise boom

    outcome = await _pass_with(tmp_path, failing_purge)  # type: ignore[attr-defined]
    assert outcome.status is BackupPassStatus.DONE  # type: ignore[attr-defined]
    assert outcome.error is None  # type: ignore[attr-defined]
    assert outcome.retention_error is boom  # type: ignore[attr-defined]


def test_shutil_is_the_default_remover() -> None:
    import inspect

    assert inspect.signature(purge_old_backups).parameters["remove_tree"].default is shutil.rmtree


def _uncounted(instance_dir: Path) -> dict[str, str]:
    result = purge_old_backups(instance_dir / _stamp(20), now=_NOW)
    return {item.name: item.reason for item in result.uncounted}


def test_each_uncounted_directory_comes_back_with_its_own_reason(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    _make_backup(instance_dir, _stamp(20))
    _make_backup(instance_dir, "20261201T030000Z")
    _make_backup(instance_dir, _stamp(2), valid=False)
    _make_backup(instance_dir, _stamp(3)).joinpath("database.dump").unlink()
    _make_backup(instance_dir, _stamp(4)).joinpath("database.dump").write_bytes(b"corto")
    _make_backup(instance_dir, _stamp(5), instance_id="otra-instancia")
    _make_backup(instance_dir, _stamp(6), started_at_override="2026-11-05T03:00:00Z")
    _make_backup(instance_dir, _stamp(7), started_at_override="no es una fecha")
    _make_backup(instance_dir, _stamp(8), finished_at_override="2099-01-01T00:00:00Z")

    assert _uncounted(instance_dir) == {
        "20261201T030000Z": "future_name",
        _stamp(2): "manifest_unreadable",
        _stamp(3): "dump_missing_or_wrong_size",
        _stamp(4): "dump_missing_or_wrong_size",
        _stamp(5): "instance_id_mismatch",
        _stamp(6): "started_at_not_name",
        _stamp(7): "manifest_instant_format",
        _stamp(8): "finished_at_incoherent",
    }


def test_a_good_backup_is_not_listed_as_uncounted(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(18, 21)]
    result = purge_old_backups(created[-1], now=_NOW)
    assert result.uncounted == ()
    assert len(result.kept) == 3


def test_junk_with_another_name_is_not_listed_as_an_uncounted_backup(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    _make_backup(instance_dir, _stamp(20))
    (instance_dir / "notas").mkdir()
    # Con contenido (volcado y manifiesto a medio escribir, como un `.partial` interrumpido): si se juzgaran por el
    # nombre sin sufijo saldrian como copias que no cuentan, y un directorio vacio no lo demostraria.
    _make_backup(instance_dir, f"{_stamp(3)}.partial", valid=False)
    _make_backup(instance_dir, f"{_stamp(4)}{PURGING_SUFFIX}.x", valid=False)
    (instance_dir / _stamp(5)).write_text("un fichero con nombre de copia", encoding="utf-8")
    (instance_dir / "suelto.txt").write_text("x", encoding="utf-8")
    assert _uncounted(instance_dir) == {}


def test_the_uncounted_list_carries_only_names_never_paths(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    _make_backup(instance_dir, _stamp(20))
    _make_backup(instance_dir, _stamp(2), valid=False)
    result = purge_old_backups(instance_dir / _stamp(20), now=_NOW)
    assert all(item.name == Path(item.name).name and str(tmp_path) not in item.name for item in result.uncounted)


def test_uncounted_directories_change_nothing_about_what_is_kept_and_purged(tmp_path: Path) -> None:
    def build(root: Path, *, with_uncounted: bool) -> Path:
        instance_dir = root / "inst"
        created = [_make_backup(instance_dir, _stamp(day)) for day in range(10, 19)]  # 9 buenas
        if with_uncounted:
            _make_backup(instance_dir, _stamp(2), valid=False)
            _make_backup(instance_dir, "20261201T030000Z")
            _make_backup(instance_dir, _stamp(3)).joinpath("database.dump").unlink()
        return created[-1]

    control = purge_old_backups(build(tmp_path / "a", with_uncounted=False), now=_NOW)
    with_junk = purge_old_backups(build(tmp_path / "b", with_uncounted=True), now=_NOW)

    assert with_junk.kept == control.kept
    assert with_junk.purged == control.purged
    assert set(with_junk.purged) == {_stamp(10), _stamp(11)}
    assert with_junk.failed == control.failed == ()
    assert control.uncounted == ()
    assert len(with_junk.uncounted) == 3
    # lo que no cuenta sigue en el disco: informar no es borrar
    assert {_stamp(2), "20261201T030000Z", _stamp(3)} <= _names(tmp_path / "b" / "inst")
