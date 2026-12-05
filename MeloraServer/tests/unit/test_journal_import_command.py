"""`melora journal import-from-backup` (M25 P9): despacho, guardas, bandera, terminal, auditoria y mensaje.

El motor (`security_journal/journal_import.py`) esta probado aparte; aqui se prueba la consola. Andamio tomado de
`test_journal_rebuild_command.py`: `typed` parchea `builtins.input` y lanza `EOFError` al agotarse.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest

from melora.backup.restore_plan import read_backup_manifest as _REAL_READ_MANIFEST
from melora.entrypoints import cli
from melora.platform.config import DatabaseRoleCredentials, Environment, Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal.checkpoint import CheckpointState
from melora.platform.security_journal.journal_import import (
    FRESHNESS_LIMIT,
    JournalImportError,
    JournalImportRestoreFailed,
    JournalImportResult,
    JournalImportValidation,
)
from melora.platform.security_journal.writer import JournalWrittenButNotClosed

VALID_BACKUP_NAME = "20261120T100000Z"
INSTANCE_ID = "0b1f4c52-7d0e-4c3a-9a55-3f6a1d2e8b90"
KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})


def _result(lines_beyond_mirror: int = 2) -> JournalImportResult:
    return JournalImportResult(
        lines_imported=5,
        last_generation=5,
        mirror_cross_checked_through=5 - lines_beyond_mirror,
        lines_beyond_mirror=lines_beyond_mirror,
        mac_verified=True,
        freshness_proven=False,
        checkpoint_state=CheckpointState.ABSENT,
        checkpoint_generation=None,
    )


def _validation(records_lost: int = 0) -> JournalImportValidation:
    return JournalImportValidation(
        last_generation=5,
        mirror_cross_checked_through=3,
        lines_beyond_mirror=2,
        checkpoint_state=CheckpointState.USABLE if records_lost else CheckpointState.ABSENT,
        checkpoint_generation=5 + records_lost if records_lost else None,
        records_lost=records_lost,
    )


def _set_aside_result(*, reseeded: bool = True, contradicting: bool = False) -> JournalImportResult:
    return JournalImportResult(
        lines_imported=5,
        last_generation=5,
        mirror_cross_checked_through=3,
        lines_beyond_mirror=2,
        mac_verified=True,
        freshness_proven=False,
        checkpoint_state=CheckpointState.USABLE,
        checkpoint_generation=9,
        checkpoint_set_aside=True,
        records_lost=4,
        checkpoint_reseeded=reseeded,
        checkpoint_left_contradicting=contradicting,
    )


@pytest.fixture
def settings() -> Settings:
    credentials = lambda user: DatabaseRoleCredentials(user=user, password="x")  # noqa: E731
    return Settings(
        db_host="localhost",
        db_port=5432,
        db_name="melora_ci",
        db_owner=credentials("melora_owner"),
        db_app=credentials("melora_app"),
        db_worker=credentials("melora_worker"),
        api_host="0.0.0.0",
        api_port=8000,
        log_level="INFO",
        migration_lock_timeout_ms=5000,
        worker_heartbeat_interval_seconds=15.0,
    )


@pytest.fixture
def args(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(backup_directory=str(tmp_path / VALID_BACKUP_NAME), accept_journal_loss=True)


@pytest.fixture
def seams(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> SimpleNamespace:
    instance_dir = tmp_path / "instance_volume"
    instance_dir.mkdir()
    monkeypatch.setattr("melora.platform.config.security_journal_directory", lambda: instance_dir)
    seams = SimpleNamespace(
        instance_dir=instance_dir,
        count=AsyncMock(return_value=0),
        keyring=MagicMock(return_value=KEYRING),
        instance=AsyncMock(return_value=INSTANCE_ID),
        validate=AsyncMock(return_value=_validation()),
        run=AsyncMock(return_value=_result()),
        audit=AsyncMock(return_value=None),
        terminal=MagicMock(return_value=True),
        manifest=MagicMock(return_value=SimpleNamespace(journal_export={"file": "journal-export.jsonl"})),
        export=MagicMock(return_value=tmp_path / "journal-export.jsonl"),
    )
    monkeypatch.setattr("melora.backup.restore_guard.count_application_connections", seams.count)
    monkeypatch.setattr("melora.backup.restore_plan.read_backup_manifest", seams.manifest)
    monkeypatch.setattr("melora.backup.restore_plan.check_journal_export", seams.export)
    monkeypatch.setattr(cli, "_load_keyring_read_only", seams.keyring)
    monkeypatch.setattr(cli, "_read_mirror_instance_id", seams.instance)
    monkeypatch.setattr(cli, "_validate_journal_import", seams.validate)
    monkeypatch.setattr(cli, "_run_journal_import", seams.run)
    monkeypatch.setattr(cli, "_record_journal_import_audit", seams.audit)
    monkeypatch.setattr(cli, "_stdin_is_terminal", seams.terminal)
    return seams


@pytest.fixture
def typed(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[str]]:
    def install(*answers: str) -> list[str]:
        remaining = list(answers)
        prompts: list[str] = []

        def fake_input(prompt: str = "") -> str:
            prompts.append(prompt)
            if not remaining:
                raise EOFError
            return remaining.pop(0)

        monkeypatch.setattr("builtins.input", fake_input)
        return prompts

    return install


# --- Despacho ---


@pytest.mark.parametrize(
    ("argv", "expected_handler", "other_handler"),
    [
        (["journal", "rebuild-from-db"], "_journal_rebuild_from_db", "_journal_import_from_backup"),
        (["journal", "import-from-backup", "copia"], "_journal_import_from_backup", "_journal_rebuild_from_db"),
    ],
)
def test_cada_subcomando_de_journal_llega_a_su_manejador(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, argv: list[str], expected_handler: str, other_handler: str
) -> None:
    expected = MagicMock(return_value=0)
    other = MagicMock(return_value=0)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(cli, "configure_logging", lambda _level: None)
    monkeypatch.setattr(cli, expected_handler, expected)
    monkeypatch.setattr(cli, other_handler, other)

    assert cli.main(argv) == 0

    expected.assert_called_once()
    other.assert_not_called()


def test_el_parser_conoce_la_orden_y_la_bandera() -> None:
    parser = cli._build_parser(Environment.PRODUCTION)
    plain = parser.parse_args(["journal", "import-from-backup", "copia"])
    flagged = parser.parse_args(["journal", "import-from-backup", "copia", "--accept-journal-loss"])
    assert plain.journal_command == "import-from-backup" and plain.backup_directory == "copia"
    assert plain.accept_journal_loss is False and flagged.accept_journal_loss is True


# --- Guardas: rechazan sin preguntar ---


def _assert_nothing_done(seams: SimpleNamespace, prompts: list[str]) -> None:
    assert prompts == []
    seams.run.assert_not_called()
    seams.audit.assert_not_called()


def test_con_api_o_worker_vivos_se_niega_con_2_sin_preguntar(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.count.return_value = 2
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 2
    _assert_nothing_done(seams, prompts)


def test_si_no_se_pueden_contar_las_conexiones_sale_1(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.count.side_effect = OSError("red")
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 1
    _assert_nothing_done(seams, prompts)


def test_una_copia_sin_manifiesto_se_rechaza_con_2_sin_preguntar(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Con el lector REAL del manifiesto: el directorio no existe."""
    monkeypatch.setattr("melora.backup.restore_plan.read_backup_manifest", _REAL_READ_MANIFEST)
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 2
    assert "no se ha hecho nada" in capsys.readouterr().err
    _assert_nothing_done(seams, prompts)


@pytest.mark.parametrize(
    "name",
    [VALID_BACKUP_NAME + ".partial", VALID_BACKUP_NAME + ".purging", "copia"],
    ids=["partial", "purging", "no-es-una-marca-de-tiempo"],
)
def test_un_directorio_sin_terminar_o_que_no_es_una_copia_se_rechaza_con_2_sin_preguntar(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    tmp_path: Path,
    name: str,
) -> None:
    """Un directorio a medias puede conservar manifiesto y exportacion integros y parecer el mas reciente."""
    args.backup_directory = str(tmp_path / name)
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 2
    _assert_nothing_done(seams, prompts)
    seams.manifest.assert_not_called()


def test_un_directorio_con_nombre_de_marca_de_tiempo_sigue_su_curso(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0
    seams.manifest.assert_called_once()
    seams.run.assert_awaited_once()


def test_una_exportacion_que_no_cuadra_con_su_sha256_se_rechaza_con_2_sin_preguntar(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    from melora.backup.errors import BackupError

    seams.export.side_effect = BackupError("el sha256 del diario no coincide")
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 2
    _assert_nothing_done(seams, prompts)


def test_un_fallo_de_disco_al_leer_la_copia_sale_2(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.export.side_effect = OSError("disco")
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 2
    _assert_nothing_done(seams, prompts)


def test_si_el_diario_ya_existe_se_rechaza_con_2_sin_preguntar_ni_sobrescribirlo(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from melora.platform.security_journal.writer import journal_path

    journal = journal_path(seams.instance_dir)
    journal.write_text("algo\n", encoding="utf-8")
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 2

    assert "no sobrescribe" in capsys.readouterr().err
    assert journal.read_text(encoding="utf-8") == "algo\n"
    _assert_nothing_done(seams, prompts)


@pytest.mark.parametrize("failure", [OSError("disco"), ConnectionError("red")])
def test_un_fallo_de_base_o_disco_al_leer_el_estado_sale_1_sin_preguntar(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]], failure: OSError
) -> None:
    seams.instance.side_effect = failure
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 1
    _assert_nothing_done(seams, prompts)


def test_si_el_llavero_no_se_puede_leer_sale_1(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    from melora.platform.errors import ConfigurationError

    seams.keyring.side_effect = ConfigurationError("llavero")
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 1
    _assert_nothing_done(seams, prompts)


# --- La bandera ---


def test_sin_la_bandera_explica_no_hace_nada_y_sale_0(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    args.accept_journal_loss = False
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0

    output = capsys.readouterr().out
    assert "INCOGNOSCIBLES" in output and "RESUCITARÁN" in output and "--accept-journal-loss" in output
    _assert_nothing_done(seams, prompts)


# --- El terminal (D-404) ---


def test_sin_terminal_se_rechaza_con_2_y_no_se_pregunta(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.terminal.return_value = False
    prompts = typed(INSTANCE_ID)  # lo que haria `printf '...' | melora ...`

    assert cli._journal_import_from_backup(settings, args) == 2

    assert "terminal interactivo" in capsys.readouterr().err
    _assert_nothing_done(seams, prompts)


def test_con_terminal_la_orden_sigue_su_curso_y_pide_el_instance_id(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0
    assert len(prompts) == 1 and "instance_id" in prompts[0]
    seams.run.assert_awaited_once()


def test_la_comprobacion_del_terminal_mira_la_entrada_estandar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: False))
    assert cli._stdin_is_terminal() is False
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    assert cli._stdin_is_terminal() is True


# --- Las preguntas ---


def test_un_instance_id_mal_tecleado_rechaza_con_2(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    typed("otra-instancia")

    assert cli._journal_import_from_backup(settings, args) == 2
    seams.run.assert_not_called()
    seams.audit.assert_not_called()


def test_entrada_cerrada_rechaza_con_2(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    typed()

    assert cli._journal_import_from_backup(settings, args) == 2
    seams.run.assert_not_called()


def test_si_api_arranca_mientras_el_operador_teclea_no_se_importa(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.count.side_effect = [0, 3]
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 2
    assert seams.count.await_count == 2
    seams.run.assert_not_called()


# --- Efectos ---


def test_con_la_bandera_importa_audita_y_el_mensaje_dice_el_limite_de_frescura(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0

    output = capsys.readouterr().out
    assert "5 línea(s) importada(s)" in output and "generación 5" in output
    assert FRESHNESS_LIMIT in output and "frescura NO se ha probado" in output and "atestiguada" not in output
    assert "2 línea(s) quedan por encima del espejo" in output and "generaciones 4 a 5" in output
    seams.run.assert_awaited_once()
    seams.audit.assert_awaited_once()


def test_si_todo_se_contrasto_con_el_espejo_no_dice_que_queden_lineas_por_encima(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.run.return_value = _result(lines_beyond_mirror=0)
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0

    output = capsys.readouterr().out
    assert "Todas las líneas se contrastaron" in output and "por encima del espejo" not in output
    assert "frescura NO se ha probado" in output


# --- Aviso de frescura no probada ---


def _usable_result() -> JournalImportResult:
    return JournalImportResult(
        lines_imported=5,
        last_generation=5,
        mirror_cross_checked_through=5,
        lines_beyond_mirror=0,
        mac_verified=True,
        freshness_proven=False,
        checkpoint_state=CheckpointState.USABLE,
        checkpoint_generation=5,
    )


def test_sin_frescura_probada_pone_el_aviso_con_la_marca_de_la_copia(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from melora.backup.database_dump import parse_backup_mark
    from melora.backup.restore_notice_marker import RestoreNoticeState, read_restore_notice

    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0

    notice = read_restore_notice(seams.instance_dir)
    assert notice.state is RestoreNoticeState.RAISED
    assert notice.backup_mark == parse_backup_mark(VALID_BACKUP_NAME)
    output = capsys.readouterr().out
    assert "NO se ha probado" in output and "atestiguada" not in output


def test_con_el_punto_de_control_apartado_sigue_sin_frescura_probada_y_pone_el_aviso(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    from melora.backup.restore_notice_marker import RestoreNoticeState, read_restore_notice

    seams.run.return_value = _set_aside_result()
    seams.validate.return_value = _validation(records_lost=4)
    typed(INSTANCE_ID)

    cli._journal_import_from_backup(settings, args)

    assert read_restore_notice(seams.instance_dir).state is RestoreNoticeState.RAISED


def test_con_frescura_probada_retira_el_aviso_de_una_restauracion_anterior(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from datetime import UTC, datetime

    from melora.backup.restore_notice_marker import RestoreNoticeState, raise_restore_notice, read_restore_notice

    raise_restore_notice(seams.instance_dir, datetime(2026, 11, 1, tzinfo=UTC), None)
    seams.run.return_value = _usable_result()
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0

    assert read_restore_notice(seams.instance_dir).state is RestoreNoticeState.NONE
    output = capsys.readouterr().out
    assert "atestiguada" in output and "NO se ha probado" not in output
    assert FRESHNESS_LIMIT not in output and "LÍMITE" not in output


def test_un_fallo_al_retirar_el_aviso_con_frescura_probada_sale_3_y_remite_al_operador(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from melora.backup import restore_notice_marker

    def failing(*args, **kwargs):
        raise OSError("detalle-secreto-de-disco")

    monkeypatch.setattr(restore_notice_marker, "withdraw_restore_notice", failing)
    seams.run.return_value = _usable_result()
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 3

    captured = capsys.readouterr()
    assert "OSError" in captured.err and "el operador debe retirar el fichero" in captured.err
    assert "detalle-secreto" not in captured.err + captured.out
    seams.audit.assert_awaited_once()


def test_un_fallo_al_poner_el_aviso_sale_3_con_el_remedio_y_audita_igual(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from melora.backup import restore_notice_marker

    def failing(*args, **kwargs):
        raise OSError("detalle-secreto-de-disco")

    monkeypatch.setattr(restore_notice_marker, "raise_restore_notice", failing)
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 3

    captured = capsys.readouterr()
    assert "NO quedó puesto" in captured.err and "OSError" in captured.err
    assert "detalle-secreto" not in captured.err + captured.out
    seams.audit.assert_awaited_once()


def test_un_ctrl_c_al_poner_el_aviso_con_punto_de_control_contradictorio_sale_3_con_los_remedios(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from melora.backup import restore_notice_marker

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt("detalle-secreto")

    monkeypatch.setattr(restore_notice_marker, "raise_restore_notice", interrupted)
    seams.run.return_value = _set_aside_result(reseeded=False, contradicting=True)
    typed(INSTANCE_ID)

    with pytest.raises(SystemExit) as raised:
        cli._journal_import_from_backup(settings, args)

    err = capsys.readouterr().err
    assert raised.value.code == 3
    assert cli._CONTRADICTING_CHECKPOINT_REMEDY in err
    assert "puede NO haber quedado puesto" in err
    assert "detalle-secreto" not in err
    seams.audit.assert_not_called()


def test_un_fallo_tras_el_fsync_sale_3_y_no_invita_a_repetir(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.run.side_effect = JournalWrittenButNotClosed("cierre")
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 3

    error = capsys.readouterr().err
    assert "Repite la orden" not in error and "no queda escrito" not in error
    assert "NO repitas" in error and "JournalWrittenButNotClosed" in error
    seams.audit.assert_not_called()


def test_un_ctrl_c_tras_el_fsync_sale_3_con_el_aviso_y_no_130(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Ctrl-C al soltar el cerrojo: la primitiva no lo envuelve (solo envuelve `OSError`), el diario esta entero."""
    from melora.platform.security_journal.writer import journal_path

    async def interrupted_after_fsync(*_args: object) -> JournalImportResult:
        journal_path(seams.instance_dir).write_text("linea\n", encoding="utf-8")
        raise KeyboardInterrupt

    seams.run.side_effect = interrupted_after_fsync
    typed(INSTANCE_ID)

    with pytest.raises(SystemExit) as raised:
        cli._journal_import_from_backup(settings, args)

    assert raised.value.code == 3
    error = capsys.readouterr().err
    assert "NO repitas" in error and "NO arranques los servicios" in error and "KeyboardInterrupt" in error
    seams.audit.assert_not_called()


def test_un_ctrl_c_antes_de_escribir_el_diario_no_da_el_aviso_de_ya_escrito(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Contraprueba: la primitiva deja el fichero a 0 bytes (o sin crear) si falla antes del `fsync`."""
    from melora.platform.security_journal.writer import journal_path

    async def interrupted_before_fsync(*_args: object) -> JournalImportResult:
        journal_path(seams.instance_dir).write_text("", encoding="utf-8")
        raise KeyboardInterrupt

    seams.run.side_effect = interrupted_before_fsync
    typed(INSTANCE_ID)

    with pytest.raises(KeyboardInterrupt):
        cli._journal_import_from_backup(settings, args)

    assert "NO repitas" not in capsys.readouterr().err
    seams.audit.assert_not_called()


def test_un_ctrl_c_durante_la_auditoria_sale_3_con_el_aviso_y_no_130(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.audit.side_effect = KeyboardInterrupt
    typed(INSTANCE_ID)

    with pytest.raises(SystemExit) as raised:
        cli._journal_import_from_backup(settings, args)

    assert raised.value.code == 3
    error = capsys.readouterr().err
    assert "NO repitas" in error and "NO arranques los servicios" in error


def test_un_fallo_de_disco_al_escribir_sale_1_y_no_audita(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.run.side_effect = OSError("disco lleno")
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 1
    seams.audit.assert_not_called()


def test_un_rechazo_del_motor_sale_2_y_no_audita(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.run.side_effect = JournalImportError("La exportacion pertenece a otra instancia")
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 2
    assert "otra instancia" in capsys.readouterr().err
    seams.audit.assert_not_called()


def test_las_salidas_1_y_2_al_escribir_dicen_que_la_restauracion_quedo_pendiente(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Importar siempre parte de la base restaurada, pero la nota se MIDE: `_read_export_and_mirror` corre antes de
    dejar el estado pendiente, asi que un fallo suyo llega al mismo `except` sin haberlo tocado."""
    monkeypatch.setattr(cli, "_read_reconciliation_state", AsyncMock(return_value="pending"))

    seams.run.side_effect = JournalImportError("el diario aparecio en la ventana")
    typed(INSTANCE_ID)
    assert cli._journal_import_from_backup(settings, args) == 2
    assert cli._RESTORE_LEFT_PENDING_NOTE in capsys.readouterr().err

    seams.run.side_effect = OSError("disco lleno")
    typed(INSTANCE_ID)
    assert cli._journal_import_from_backup(settings, args) == 1
    assert cli._RESTORE_LEFT_PENDING_NOTE in capsys.readouterr().err


def test_al_importar_un_estado_en_reposo_no_afirma_que_quedo_pendiente(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """La hermana de la de reconstruir: el rechazo puede ocurrir ANTES de tocar el estado, y entonces no se afirma."""
    monkeypatch.setattr(cli, "_read_reconciliation_state", AsyncMock(return_value="idle"))
    seams.run.side_effect = JournalImportError("la exportacion pertenece a otra instancia")
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 2

    err = capsys.readouterr().err
    assert cli._RESTORE_LEFT_PENDING_NOTE not in err
    assert cli._RESTORE_PENDING_UNKNOWN_NOTE not in err


def test_no_poder_dejar_la_restauracion_pendiente_al_importar_no_lleva_la_nota(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from melora.platform.security_journal.restore_pending import RestoreStateNotLeftPending

    seams.run.side_effect = RestoreStateNotLeftPending("la fila falta")
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 2

    err = capsys.readouterr().err
    assert "No se ha escrito nada" in err
    assert cli._RESTORE_LEFT_PENDING_NOTE not in err


def test_un_fallo_de_auditoria_tras_importar_sale_3_sin_volcar_el_detalle(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.audit.side_effect = RuntimeError("DETAIL: secreto")
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 3

    captured = capsys.readouterr()
    assert "RuntimeError" in captured.err and "NO repitas" in captured.err
    assert "secreto" not in captured.out + captured.err


# La funcion real, capturada al importar: la fixture `seams` la sustituye en cada prueba que la necesita falsa.
_ORIGINAL_AUDIT = cli._record_journal_import_audit


@pytest.mark.parametrize("checkpoint_generation", [None, 3])
def test_el_resumen_de_auditoria_lleva_los_recuentos_y_el_reconocimiento(
    monkeypatch: pytest.MonkeyPatch, checkpoint_generation: int | None
) -> None:
    import asyncio

    audited: list[object] = []

    async def record(_connection: object, entry: object) -> None:
        audited.append(entry)

    class _Transaction:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *_rest: object) -> None:
            return None

    engine = MagicMock()
    engine.begin = lambda: _Transaction()
    engine.dispose = AsyncMock()
    monkeypatch.setattr("sqlalchemy.ext.asyncio.create_async_engine", lambda *_a, **_k: engine)
    monkeypatch.setattr("melora.audit.store.record", record)
    settings = SimpleNamespace(owner_database_url="postgresql+asyncpg://x")
    result = _result()
    if checkpoint_generation is not None:
        result = JournalImportResult(5, 5, 3, 2, True, False, CheckpointState.USABLE, checkpoint_generation)

    asyncio.run(_ORIGINAL_AUDIT(settings, result))  # type: ignore[arg-type]

    (entry,) = audited
    assert entry.action.value == "journal.imported_from_backup"  # type: ignore[attr-defined]
    facts = {key.value: value for key, value in entry.change_summary.facts}  # type: ignore[attr-defined]
    wanted: dict[str, int | bool | str] = {
        "lines_imported_count": 5,
        "last_generation": 5,
        "mirror_cross_checked_through": 3,
        "lines_beyond_mirror_count": 2,
        "freshness_loss_accepted": True,
        # Siempre, para que un N = 0 se lea con su contexto: AUSENTE no es «no hubo perdida».
        "checkpoint_state_at_import": result.checkpoint_state.value,
    }
    if checkpoint_generation is not None:
        wanted["checkpoint_generation"] = checkpoint_generation
    assert facts == wanted


def test_el_resumen_de_auditoria_con_apartado_lleva_los_tres_hechos_y_no_avala(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    audited: list[object] = []

    async def record(_connection: object, entry: object) -> None:
        audited.append(entry)

    class _Transaction:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *_rest: object) -> None:
            return None

    engine = MagicMock()
    engine.begin = lambda: _Transaction()
    engine.dispose = AsyncMock()
    monkeypatch.setattr("sqlalchemy.ext.asyncio.create_async_engine", lambda *_a, **_k: engine)
    monkeypatch.setattr("melora.audit.store.record", record)
    settings = SimpleNamespace(owner_database_url="postgresql+asyncpg://x")

    asyncio.run(_ORIGINAL_AUDIT(settings, _set_aside_result(reseeded=False)))  # type: ignore[arg-type]

    (entry,) = audited
    facts = {key.value: value for key, value in entry.change_summary.facts}  # type: ignore[attr-defined]
    assert facts["checkpoint_set_aside"] is True
    assert facts["records_lost_floor_count"] == 4
    assert facts["checkpoint_reseeded"] is False
    assert facts["superseded_checkpoint_generation"] == 9
    assert "checkpoint_generation" not in facts
    assert facts["checkpoint_state_at_import"] == "usable"


# --- Lo que queda al operador cuando sale 3 con perdida aceptada ---


def test_un_fallo_tras_el_fsync_con_perdida_dice_el_apartado_y_n(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.validate.return_value = _validation(records_lost=4)
    seams.run.side_effect = JournalWrittenButNotClosed("cierre")
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 3

    error = capsys.readouterr().err
    assert "APARTADO" in error and "al menos 4 registro(s)" in error and "NO queda auditado" in error


def test_un_fallo_de_auditoria_con_perdida_dice_el_apartado_y_n(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.validate.return_value = _validation(records_lost=4)
    seams.run.return_value = _set_aside_result()
    seams.audit.side_effect = RuntimeError("x")
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 3

    error = capsys.readouterr().err
    assert "APARTADO" in error and "al menos 4 registro(s)" in error


def test_un_ctrl_c_tras_el_fsync_con_perdida_dice_el_apartado_y_n(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from melora.platform.security_journal.writer import journal_path

    async def interrupted_after_fsync(*_args: object) -> JournalImportResult:
        journal_path(seams.instance_dir).write_text("linea\n", encoding="utf-8")
        raise KeyboardInterrupt

    seams.validate.return_value = _validation(records_lost=4)
    seams.run.side_effect = interrupted_after_fsync
    typed(INSTANCE_ID)

    with pytest.raises(SystemExit):
        cli._journal_import_from_backup(settings, args)

    error = capsys.readouterr().err
    assert "APARTADO" in error and "al menos 4 registro(s)" in error


def test_sin_perdida_los_avisos_de_salida_3_no_hablan_de_apartado(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.run.side_effect = JournalWrittenButNotClosed("cierre")
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 3

    assert "APARTADO" not in capsys.readouterr().err


# --- N antes de la declaracion (D-403) ---


def test_con_el_punto_de_control_por_delante_se_ensena_n_antes_de_la_primera_pregunta_y_se_reconoce(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.validate.return_value = _validation(records_lost=4)
    shown_before_first_question: list[str] = []

    def fake_input(_prompt: str = "") -> str:
        shown_before_first_question.append(capsys.readouterr().out)
        return INSTANCE_ID

    monkeypatch.setattr("builtins.input", fake_input)

    assert cli._journal_import_from_backup(settings, args) == 0

    (before,) = shown_before_first_question
    assert "AL MENOS 4 registro(s)" in before
    assert "SUELO" in before and "no cuentas de usuario" in before
    assert "TODAS las sesiones" in before
    assert seams.run.await_args.args[-1] == 4


def test_sin_la_bandera_la_explicacion_incluye_n_y_las_sesiones_y_no_escribe(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    args.accept_journal_loss = False
    seams.validate.return_value = _validation(records_lost=4)
    prompts = typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0

    output = capsys.readouterr().out
    assert "AL MENOS 4 registro(s)" in output and "TODAS las sesiones" in output
    _assert_nothing_done(seams, prompts)


def test_si_no_se_pierde_nada_no_se_enseña_ninguna_perdida_pero_si_el_aviso_de_sesiones(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0

    output = capsys.readouterr().out
    assert "PÉRDIDA" not in output and "TODAS las sesiones" in output
    assert seams.run.await_args.args[-1] == 0


def test_el_aviso_de_las_sesiones_sale_antes_de_la_declaracion(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    shown: list[str] = []

    def fake_input(_prompt: str = "") -> str:
        shown.append(capsys.readouterr().out)
        return INSTANCE_ID

    monkeypatch.setattr("builtins.input", fake_input)

    assert cli._journal_import_from_backup(settings, args) == 0
    assert "volver a entrar" in shown[0]


def test_un_fallo_al_validar_sale_2_o_1_y_no_pregunta(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.validate.side_effect = JournalImportError("MAC no valido")
    prompts = typed(INSTANCE_ID)
    assert cli._journal_import_from_backup(settings, args) == 2
    _assert_nothing_done(seams, prompts)

    seams.validate.side_effect = OSError("disco")
    assert cli._journal_import_from_backup(settings, args) == 1
    _assert_nothing_done(seams, prompts)


def test_una_excepcion_inesperada_al_validar_sale_2_sin_preguntar_y_sin_echar_su_texto(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.validate.side_effect = RuntimeError("texto-secreto-de-la-entrada")
    prompts = typed(INSTANCE_ID)
    assert cli._journal_import_from_backup(settings, args) == 2
    _assert_nothing_done(seams, prompts)
    stderr = capsys.readouterr().err
    assert "RuntimeError" in stderr
    assert "texto-secreto-de-la-entrada" not in stderr


def test_un_error_de_base_al_validar_sigue_dando_1(
    settings: Settings, args: SimpleNamespace, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    from sqlalchemy.exc import OperationalError

    seams.validate.side_effect = OperationalError("SELECT 1", {}, Exception("caida"))
    prompts = typed(INSTANCE_ID)
    assert cli._journal_import_from_backup(settings, args) == 1
    _assert_nothing_done(seams, prompts)


def test_si_el_punto_de_control_no_se_repuso_se_avisa_despues_del_resultado(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.run.return_value = _set_aside_result(reseeded=False)
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0

    output = capsys.readouterr().out
    assert "punto de control quedó AUSENTE" in output and "NO se negará" in output


def test_con_un_punto_de_control_contradictorio_sale_3_y_dice_que_retirarlo_a_mano(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.run.return_value = _set_aside_result(reseeded=False, contradicting=True)
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 3

    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "retira ese fichero" in captured.err and "no lo borres" in captured.err
    assert "Arranca ahora" not in text and "NO se negará" not in text
    assert "quedó AUSENTE" not in text


def test_con_el_punto_de_control_repuesto_no_sale_el_aviso_de_ausente(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.run.return_value = _set_aside_result(reseeded=True)
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 0
    assert "quedó AUSENTE" not in capsys.readouterr().out


def test_la_descripcion_con_apartado_no_dice_que_coincide_con_la_exportacion() -> None:
    text = cli._describe_journal_import(_set_aside_result())

    assert "coincide con la exportación" not in text and "avala hasta" not in text
    assert "SUPERADO y APARTADO" in text and "generación 9" in text and "al menos 4" in text


def test_un_punto_de_control_que_no_se_pudo_devolver_sale_3_y_un_rechazo_normal_sigue_en_2(
    settings: Settings,
    args: SimpleNamespace,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.run.side_effect = JournalImportRestoreFailed("el punto de control quedo apartado")
    typed(INSTANCE_ID)

    assert cli._journal_import_from_backup(settings, args) == 3
    assert "apartado" in capsys.readouterr().err
    seams.audit.assert_not_called()

    seams.run.side_effect = JournalImportError("rechazada")
    typed(INSTANCE_ID)
    assert cli._journal_import_from_backup(settings, args) == 2
