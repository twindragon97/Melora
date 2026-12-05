"""Las guardas de `melora restore` (M25 P3-3): confirmación explícita y servicios parados."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from melora.backup.errors import BackupError
from melora.backup.restore import RestoredFiles, RestoreResult
from melora.entrypoints import cli
from melora.platform.config import DatabaseRoleCredentials, Environment, Settings

BACKUP = Path("/backups/2026-11-21")


def _plan() -> SimpleNamespace:
    manifest = SimpleNamespace(
        instance_id="instancia-de-prueba",
        finished_at="2026-11-21T10:00:00Z",
        database=SimpleNamespace(alembic_revision="0076"),
    )
    return SimpleNamespace(manifest=manifest)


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
def seams(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> SimpleNamespace:
    # La carpeta de media real depende de la máquina: se apunta a una carpeta escribible propia.
    monkeypatch.setattr("melora.media.servable_audio.DEFAULT_MEDIA_ROOT", tmp_path)
    plan = _plan()
    seams = SimpleNamespace(
        validate=MagicMock(return_value=plan),
        count=AsyncMock(return_value=0),
        restore=AsyncMock(
            return_value=RestoreResult(plan=plan, files=RestoredFiles(media=3, artwork=2, avatars=1))  # type: ignore[arg-type]
        ),
    )
    monkeypatch.setattr("melora.backup.restore_plan.validate_backup", seams.validate)
    monkeypatch.setattr("melora.backup.restore_guard.count_application_connections", seams.count)
    monkeypatch.setattr("melora.backup.restore.restore_backup", seams.restore)
    # La autenticacion con la clave maestra tiene su propio fichero de pruebas; aqui el manifiesto es simulado.
    monkeypatch.setattr(cli, "_authenticated_copy_instance_id", lambda *args, **kwargs: plan.manifest.instance_id)
    return seams


def _args(*extra: str):
    return cli._build_parser(Environment.PRODUCTION).parse_args(["restore", str(BACKUP), *extra])


def test_sin_yes_no_se_restaura_nada_y_se_nombra_la_copia(
    settings: Settings, seams: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli._restore(settings, _args())

    output = capsys.readouterr().out
    assert code == 0
    seams.restore.assert_not_called()
    seams.count.assert_not_called()
    assert str(BACKUP) in output
    assert "instancia-de-prueba" in output
    assert "0076" in output
    assert "2026-11-21T10:00:00Z" in output
    assert "--yes" in output


def test_una_copia_invalida_falla_antes_de_pedir_confirmacion(
    settings: Settings, seams: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    seams.validate.side_effect = BackupError("el volcado no coincide con el manifiesto")

    code = cli._restore(settings, _args())

    assert code == 2
    seams.restore.assert_not_called()
    captured = capsys.readouterr()
    assert "--yes" not in captured.out
    assert "el volcado no coincide" in captured.err
    seams.count.assert_not_called()


def test_con_media_no_escribible_se_niega_antes_de_tocar_nada(
    settings: Settings,
    seams: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    missing_media = tmp_path / "media-inexistente"
    monkeypatch.setattr("melora.media.servable_audio.DEFAULT_MEDIA_ROOT", missing_media)

    code = cli._restore(settings, _args("--yes"))

    assert code == 2
    seams.count.assert_not_called()
    seams.restore.assert_not_called()
    error = capsys.readouterr().err
    assert str(missing_media) in error
    assert "No se ha hecho nada" in error


def test_con_conexiones_de_api_o_worker_se_niega(
    settings: Settings, seams: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    seams.count.return_value = 3

    code = cli._restore(settings, _args("--yes"))

    assert code == 2
    seams.restore.assert_not_called()
    error = capsys.readouterr().err
    assert "3" in error
    assert "melora_app" in error and "melora_worker" in error


def test_con_yes_y_todo_en_orden_restaura_una_vez_y_avisa_del_marcador(
    settings: Settings, seams: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli._restore(settings, _args("--yes"))

    assert code == 0
    seams.restore.assert_awaited_once()
    assert seams.restore.await_args.args[0] == BACKUP
    output = capsys.readouterr().out
    assert "S1" in output
    assert "reconciliación" in output
    assert "media 3" in output


def test_un_fallo_de_restauracion_sale_distinto_de_cero(
    settings: Settings, seams: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    seams.restore.side_effect = BackupError("pg_restore salio con 1")

    assert cli._restore(settings, _args("--yes")) == 1
    assert "pg_restore salio con 1" in capsys.readouterr().err
