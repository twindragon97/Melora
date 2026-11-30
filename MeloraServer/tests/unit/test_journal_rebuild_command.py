"""`melora journal rebuild-from-db` (M25 P9 S4): guardas, declaracion tecleada, mensajes y auditoria.

El motor (`security_journal/rebuild.py`) esta probado aparte. Aqui se prueba la consola; la unica prueba que ejecuta el
motor real es la del punto de control que no cuadra, porque el texto de las dos causas depende del mensaje del motor.
`typed` parchea `builtins.input` igual que `test_restore_historical_command.py`: lanza `EOFError` al agotarse.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest

from melora.entrypoints import cli
from melora.platform.config import DatabaseRoleCredentials, Environment, Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal.checkpoint import CheckpointState, write_checkpoint
from melora.platform.security_journal.rebuild import (
    JournalRebuildError,
    JournalRebuildResult,
    rebuild_journal_from_rows,
)
from melora.platform.security_journal.startup import MirrorState
from melora.platform.security_journal.writer import JournalWrittenButNotClosed

INSTANCE_ID = "0b1f4c52-7d0e-4c3a-9a55-3f6a1d2e8b90"
PHRASE = "LA BASE NO SE HA RESTAURADO"
KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
START = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)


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
    # La comprobacion previa de la orden mira el diario REAL de la instancia: se redirige a un directorio vacio.
    instance_dir = tmp_path / "instance_volume"
    instance_dir.mkdir()
    monkeypatch.setattr("melora.platform.config.security_journal_directory", lambda: instance_dir)
    seams = SimpleNamespace(
        instance_dir=instance_dir,
        count=AsyncMock(return_value=0),
        keyring=MagicMock(return_value=KEYRING),
        instance=AsyncMock(return_value=INSTANCE_ID),
        reconciliation=AsyncMock(return_value="idle"),
        rebuild=AsyncMock(return_value=JournalRebuildResult(7, 7, CheckpointState.USABLE, 7)),
        audit=AsyncMock(return_value=None),
        terminal=MagicMock(return_value=True),
    )
    monkeypatch.setattr(cli, "_stdin_is_terminal", seams.terminal)
    monkeypatch.setattr("melora.backup.restore_guard.count_application_connections", seams.count)
    monkeypatch.setattr(cli, "_load_keyring_read_only", seams.keyring)
    monkeypatch.setattr(cli, "_read_mirror_instance_id", seams.instance)
    monkeypatch.setattr(cli, "_read_reconciliation_state", seams.reconciliation)
    monkeypatch.setattr(cli, "_run_journal_rebuild", seams.rebuild)
    monkeypatch.setattr(cli, "_record_journal_rebuild_audit", seams.audit)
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


def test_con_api_o_worker_vivos_se_niega_sin_preguntar(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    seams.count.return_value = 2
    prompts = typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 2

    error = capsys.readouterr().err
    assert "melora_app" in error and "melora_worker" in error
    assert prompts == []
    seams.rebuild.assert_not_called()


def test_si_no_se_pueden_contar_las_conexiones_sale_1_sin_preguntar(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    """No se ha tocado nada y la base puede volver: repetir SI ayuda, asi que es 1 y no 2."""
    seams.count.side_effect = OSError("red")
    prompts = typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 1
    assert prompts == []
    seams.rebuild.assert_not_called()


def test_si_no_se_pueden_contar_las_conexiones_tras_las_preguntas_sale_1(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.count.side_effect = [0, OSError("red")]
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 1
    assert seams.count.await_count == 2
    seams.rebuild.assert_not_called()


def test_sin_terminal_rechaza_sin_preguntar_ni_tocar_nada(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    """D-404: `printf 'id\\nLA BASE NO SE HA RESTAURADO\\n' | melora journal rebuild-from-db` no cumple la ceremonia."""
    seams.terminal.return_value = False
    prompts = typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == cli._EXIT_REFUSED

    assert "terminal interactivo" in capsys.readouterr().err
    assert prompts == []
    seams.rebuild.assert_not_called()
    seams.audit.assert_not_called()


def test_un_instance_id_mal_tecleado_rechaza_y_no_pide_la_declaracion(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    prompts = typed("otra-instancia", PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 2
    assert len(prompts) == 1
    seams.rebuild.assert_not_called()


@pytest.mark.parametrize("declaration", ["", "la base no se ha restaurado", "LA BASE SE HA RESTAURADO", PHRASE + "."])
def test_una_declaracion_mal_tecleada_rechaza(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], declaration: str
) -> None:
    typed(INSTANCE_ID, declaration)

    assert cli._journal_rebuild_from_db(settings) == 2
    seams.rebuild.assert_not_called()
    seams.audit.assert_not_called()


def test_entrada_cerrada_en_el_instance_id_rechaza(settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]) -> None:
    typed()

    assert cli._journal_rebuild_from_db(settings) == 2
    seams.rebuild.assert_not_called()


def test_entrada_cerrada_en_la_declaracion_rechaza(settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]) -> None:
    typed(INSTANCE_ID)

    assert cli._journal_rebuild_from_db(settings) == 2
    seams.rebuild.assert_not_called()


def test_el_aviso_dice_que_si_la_base_se_restauro_se_resucitan_los_borrados(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    typed()

    cli._journal_rebuild_from_db(settings)

    warning = capsys.readouterr().err
    assert "RESUCITARÍA" in warning and "NO se ha restaurado" in warning


def test_si_api_arranca_mientras_el_operador_teclea_no_se_reconstruye(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.count.side_effect = [0, 3]
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 2
    assert seams.count.await_count == 2
    seams.rebuild.assert_not_called()


def test_camino_feliz_informa_y_escribe_un_solo_apunte(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 0

    output = capsys.readouterr().out
    assert "7 línea(s)" in output and "generación 7" in output and "VERIFICADO" in output
    seams.rebuild.assert_awaited_once()
    seams.audit.assert_awaited_once()


# La funcion real, capturada al importar: la fixture `seams` la sustituye en cada prueba que la necesita falsa.
_ORIGINAL_AUDIT = cli._record_journal_rebuild_audit


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (JournalRebuildResult(7, 7, CheckpointState.USABLE, 7), {"verified": True, "absent": False, "generation": 7}),
        (JournalRebuildResult(7, 7, CheckpointState.USABLE, 4), {"verified": True, "absent": False, "generation": 4}),
        (JournalRebuildResult(7, 7, CheckpointState.ABSENT), {"verified": False, "absent": True}),
        (JournalRebuildResult(7, 7, CheckpointState.UNVERIFIABLE), {"verified": False, "absent": False}),
    ],
)
def test_el_resumen_de_auditoria_distingue_ausente_de_inverificable_y_lleva_la_generacion_avalada(
    monkeypatch: pytest.MonkeyPatch, result: JournalRebuildResult, expected: dict[str, int | bool]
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

    asyncio.run(_ORIGINAL_AUDIT(settings, result))  # type: ignore[arg-type]

    (entry,) = audited
    assert entry.action.value == "journal.rebuilt_from_mirror"  # type: ignore[attr-defined]
    facts = {key.value: value for key, value in entry.change_summary.facts}  # type: ignore[attr-defined]
    wanted: dict[str, int | bool] = {
        "lines_rebuilt_count": 7,
        "last_generation": 7,
        "checkpoint_verified": expected["verified"],
        "checkpoint_absent": expected["absent"],
    }
    if "generation" in expected:  # sin contraste no hay generacion que registrar
        wanted["checkpoint_generation"] = expected["generation"]
    assert facts == wanted


@pytest.mark.parametrize(
    ("state", "word"),
    [(CheckpointState.ABSENT, "AUSENTE"), (CheckpointState.UNVERIFIABLE, "INVERIFICABLE")],
)
def test_punto_de_control_ausente_o_inverificable_sale_0_y_lo_dice_distinto(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
    state: CheckpointState,
    word: str,
) -> None:
    seams.rebuild.return_value = JournalRebuildResult(4, 4, state)
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 0

    output = capsys.readouterr().out
    assert word in output and "SIN contraste" in output and "VERIFICADO" not in output


def test_punto_de_control_en_la_cola_dice_prueba_completa(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    seams.rebuild.return_value = JournalRebuildResult(7, 7, CheckpointState.USABLE, 7)
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 0

    output = capsys.readouterr().out
    assert "VERIFICADO" in output and "prueba es completa" in output and "NO están atestiguadas" not in output


@pytest.mark.parametrize(
    ("state", "generation"),
    [
        (CheckpointState.USABLE, None),  # contraste sin generacion atestiguada: prueba completa de la nada
        (CheckpointState.ABSENT, 7),  # generacion atestiguada sin contraste
        (CheckpointState.UNVERIFIABLE, 7),
    ],
)
def test_no_se_puede_construir_un_resultado_con_contraste_y_generacion_discrepantes(
    state: CheckpointState, generation: int | None
) -> None:
    with pytest.raises(ValueError, match="incoherente"):
        JournalRebuildResult(7, 7, state, generation)


def test_sin_generacion_atestiguada_no_se_puede_obtener_el_texto_de_prueba_completa() -> None:
    for state in (CheckpointState.ABSENT, CheckpointState.UNVERIFIABLE):
        result = JournalRebuildResult(7, 7, state)
        assert result.checkpoint_verified is False
        text = cli._describe_checkpoint(result)
        assert "prueba es completa" not in text and "VERIFICADO" not in text


def test_punto_de_control_por_detras_dice_hasta_donde_avala_y_cuantas_lineas_quedan(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    seams.rebuild.return_value = JournalRebuildResult(7, 7, CheckpointState.USABLE, 4)
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 0  # el veredicto no cambia

    output = capsys.readouterr().out
    assert "hasta la generación 4" in output
    assert "3 línea(s)" in output and "generaciones 5 a 7" in output and "NO están atestiguadas" in output
    assert "VERIFICADO" not in output and "prueba es completa" not in output


def test_un_fallo_de_auditoria_tras_reconstruir_sale_3_sin_volcar_el_detalle(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    seams.audit.side_effect = RuntimeError("DETAIL: secreto")
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 3

    captured = capsys.readouterr()
    assert "RuntimeError" in captured.err and "NO repitas" in captured.err
    assert "secreto" not in captured.out + captured.err


def test_un_fallo_de_disco_al_reconstruir_sale_1_y_no_audita(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.rebuild.side_effect = OSError("disco lleno")
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 1
    seams.audit.assert_not_called()


def test_un_fallo_tras_el_fsync_sale_3_y_no_dice_que_el_diario_no_queda_escrito(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    seams.rebuild.side_effect = JournalWrittenButNotClosed("cierre")
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 3

    error = capsys.readouterr().err
    assert "no queda escrito" not in error and "Repite la orden" not in error
    assert "NO repitas" in error and "JournalWrittenButNotClosed" in error
    seams.audit.assert_not_called()


def test_un_ctrl_c_tras_el_fsync_sale_3_con_el_aviso_y_no_130(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    """Ctrl-C al soltar el cerrojo: la primitiva no lo envuelve (solo envuelve `OSError`), el diario esta entero."""
    from melora.platform.security_journal.writer import journal_path

    async def interrupted_after_fsync(_settings: object, _keyring: object, **_kw: object) -> JournalRebuildResult:
        journal_path(seams.instance_dir).write_text("linea\n", encoding="utf-8")
        raise KeyboardInterrupt

    seams.rebuild.side_effect = interrupted_after_fsync
    typed(INSTANCE_ID, PHRASE)

    with pytest.raises(SystemExit) as raised:
        cli._journal_rebuild_from_db(settings)

    assert raised.value.code == 3
    error = capsys.readouterr().err
    assert "NO repitas" in error and "NO arranques los servicios" in error and "KeyboardInterrupt" in error
    seams.audit.assert_not_called()


def test_un_ctrl_c_antes_de_escribir_el_diario_no_da_el_aviso_de_ya_escrito(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    """Contraprueba: la primitiva deja el fichero a 0 bytes (o sin crear) si falla antes del `fsync`."""
    from melora.platform.security_journal.writer import journal_path

    async def interrupted_before_fsync(_settings: object, _keyring: object, **_kw: object) -> JournalRebuildResult:
        journal_path(seams.instance_dir).write_text("", encoding="utf-8")
        raise KeyboardInterrupt

    seams.rebuild.side_effect = interrupted_before_fsync
    typed(INSTANCE_ID, PHRASE)

    with pytest.raises(KeyboardInterrupt):
        cli._journal_rebuild_from_db(settings)

    assert "NO repitas" not in capsys.readouterr().err
    seams.audit.assert_not_called()


def test_un_ctrl_c_durante_la_auditoria_sale_3_con_el_aviso_y_no_130(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    seams.audit.side_effect = KeyboardInterrupt
    typed(INSTANCE_ID, PHRASE)

    with pytest.raises(SystemExit) as raised:
        cli._journal_rebuild_from_db(settings)

    assert raised.value.code == 3
    error = capsys.readouterr().err
    assert "NO repitas" in error and "NO arranques los servicios" in error


def test_si_el_fichero_ya_existe_el_mensaje_lo_explica(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """La del motor es la autoritativa: aqui el fichero aparece DESPUES de la comprobacion previa de la orden."""
    journal = tmp_path / "journal.jsonl"

    async def real_engine(_settings: object, _keyring: object, **_kw: object) -> JournalRebuildResult:
        journal.write_text("algo\n", encoding="utf-8")
        return rebuild_journal_from_rows(
            MirrorState(INSTANCE_ID, 3, 3), _mirror_rows(3), journal, KEYRING, tmp_path / "journal.checkpoint"
        )

    seams.rebuild.side_effect = real_engine
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 2

    error = capsys.readouterr().err
    assert "ya existe y no esta vacio" in error and "no sobrescribe" in error
    assert journal.read_text(encoding="utf-8") == "algo\n"
    seams.audit.assert_not_called()


def test_si_el_diario_ya_existe_no_se_pregunta_nada(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.platform.security_journal.writer import journal_path

    journal = journal_path(seams.instance_dir)
    journal.write_text("algo\n", encoding="utf-8")
    prompts = typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 2

    error = capsys.readouterr().err
    assert "ya existe y no esta vacio" in error and "no sobrescribe" in error
    assert prompts == []
    seams.rebuild.assert_not_called()
    seams.audit.assert_not_called()
    assert journal.read_text(encoding="utf-8") == "algo\n"


def _assert_refused_as_restored_database(
    code: int, prompts: list[str], seams: SimpleNamespace, error: str
) -> None:
    assert code == 2
    assert prompts == []
    assert "No se ha hecho nada" in error and "borraría del diario los borrados posteriores" in error
    assert "sin esa bandera no hay ninguna opción que salte" in error
    assert "melora journal import-from-backup <directorio de la copia>" in error
    assert "--accept-journal-loss" in error
    # La segunda salida EXISTE: el mensaje la nombra con su orden y ya no dice que este pendiente.
    assert "rebuild-from-db --database-was-restored" in error
    assert "PENDIENTE" not in error and "todavía" not in error and "solo la primera" not in error
    seams.rebuild.assert_not_called()
    seams.audit.assert_not_called()
    assert not (seams.instance_dir / "journal.jsonl").exists()


def test_con_el_marcador_restore_pending_se_rechaza_sin_preguntar_nada(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup.restore_plan import RESTORE_MARKER_NAME

    (seams.instance_dir / RESTORE_MARKER_NAME).write_text("x", encoding="utf-8")
    prompts = typed(INSTANCE_ID, PHRASE)

    code = cli._journal_rebuild_from_db(settings)

    _assert_refused_as_restored_database(code, prompts, seams, capsys.readouterr().err)


def test_un_marcador_colgante_tambien_cuenta_como_presente(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    """`Path.exists` sigue el enlace y diria «no existe»; `path_presence` usa lstat."""
    from melora.backup.restore_plan import RESTORE_MARKER_NAME

    try:
        (seams.instance_dir / RESTORE_MARKER_NAME).symlink_to(seams.instance_dir / "no-existe")
    except OSError:
        pytest.skip("no se pueden crear enlaces simbolicos en esta maquina")
    prompts = typed(INSTANCE_ID, PHRASE)

    code = cli._journal_rebuild_from_db(settings)

    _assert_refused_as_restored_database(code, prompts, seams, capsys.readouterr().err)


def test_si_no_se_puede_determinar_el_marcador_se_rechaza_igual(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("melora.platform.safe_read.path_presence", lambda _path: None)
    prompts = typed(INSTANCE_ID, PHRASE)

    code = cli._journal_rebuild_from_db(settings)

    _assert_refused_as_restored_database(code, prompts, seams, capsys.readouterr().err)


@pytest.mark.parametrize("state", ["pending", "running", "failed"])
def test_con_una_reconciliacion_sin_terminar_en_la_base_se_rechaza_sin_preguntar_nada(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
    state: str,
) -> None:
    seams.reconciliation.return_value = state
    prompts = typed(INSTANCE_ID, PHRASE)

    code = cli._journal_rebuild_from_db(settings)

    _assert_refused_as_restored_database(code, prompts, seams, capsys.readouterr().err)


def test_sin_marcador_y_sin_reconciliacion_pendiente_la_orden_sigue_y_pide_el_instance_id(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    """La contraprueba: el caso legitimo (volumen perdido, base no restaurada) no se bloquea."""
    prompts = typed()

    assert cli._journal_rebuild_from_db(settings) == 2
    assert len(prompts) == 1 and "instance_id" in prompts[0]


def _mirror_rows(count: int) -> list[SimpleNamespace]:
    rows = []
    for generation in range(1, count + 1):
        initial = generation == 1
        rows.append(
            SimpleNamespace(
                generation=generation,
                at=START + timedelta(minutes=generation),
                kind="journal_initialized" if initial else "user_disabled",
                subject_digest=None if initial else bytes([generation]) * 32,
                digest_key_version=None if initial else 1,
                payload={},
            )
        )
    return rows


def test_un_punto_de_control_que_no_cuadra_nombra_las_dos_causas_y_no_escribe(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Con el motor REAL: el punto de control atestigua la generacion 4 y el espejo solo da 3 filas marcadas."""
    journal = tmp_path / "instance" / "journal.jsonl"
    checkpoint = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint.parent.mkdir()
    write_checkpoint(
        checkpoint, KEYRING, 4, "0" * 64, INSTANCE_ID, sha256_at_generation=lambda _generation: None, contrasted_after=0
    )

    async def real_engine(_settings: object, _keyring: object, **_kw: object) -> JournalRebuildResult:
        return rebuild_journal_from_rows(MirrorState(INSTANCE_ID, 3, 3), _mirror_rows(3), journal, KEYRING, checkpoint)

    seams.rebuild.side_effect = real_engine
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 2

    error = capsys.readouterr().err
    assert "se manipuló" in error
    assert "se interrumpió entre escribir una línea y marcarla" in error
    assert not journal.exists()
    seams.audit.assert_not_called()


def test_otro_rechazo_del_motor_no_lleva_el_texto_de_las_dos_causas(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    seams.rebuild.side_effect = JournalRebuildError("El espejo no tiene ninguna entrada anexada que reconstruir")
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 2
    assert "se manipuló" not in capsys.readouterr().err


def test_la_subclase_del_punto_de_control_sigue_siendo_un_rechazo_de_la_reconciliacion() -> None:
    from melora.platform.security_journal.rebuild import JournalCheckpointMismatch
    from melora.platform.security_journal.reconcile import JournalReconciliationError

    assert issubclass(JournalCheckpointMismatch, JournalRebuildError)
    assert issubclass(JournalCheckpointMismatch, JournalReconciliationError)


def test_el_subcomando_esta_despachado_desde_main(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    called = MagicMock(return_value=0)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(cli, "configure_logging", lambda _level: None)
    monkeypatch.setattr(cli, "_journal_rebuild_from_db", called)

    assert cli.main(["journal", "rebuild-from-db"]) == 0
    called.assert_called_once()


def test_el_subcomando_existe_en_el_parser() -> None:
    args = cli._build_parser(Environment.PRODUCTION).parse_args(["journal", "rebuild-from-db"])
    assert args.command == "journal" and args.journal_command == "rebuild-from-db"
    assert args.database_was_restored is False


def test_la_bandera_llega_a_la_orden_desde_main(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    called = MagicMock(return_value=0)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(cli, "configure_logging", lambda _level: None)
    monkeypatch.setattr(cli, "_journal_rebuild_from_db", called)

    assert cli.main(["journal", "rebuild-from-db", "--database-was-restored"]) == 0
    called.assert_called_once_with(settings, database_was_restored=True)


# --- La declaracion INVERSA (`--database-was-restored`, la otra mitad de D-403) -----------------------------------

RESTORED_PHRASE = "LA BASE SI SE HA RESTAURADO"


@pytest.fixture
def validate(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Seam de la entrada de SOLO validar: la consola transporta N, no lo calcula."""
    validation = AsyncMock(return_value=SimpleNamespace(records_lost=5))
    monkeypatch.setattr(cli, "_validate_journal_rebuild", validation)
    return validation


def test_con_la_bandera_se_ensena_n_y_el_aviso_de_sesiones_antes_de_la_primera_pregunta(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    shown_before_first_prompt: list[str] = []
    answers = [INSTANCE_ID, RESTORED_PHRASE]

    def fake_input(_prompt: str = "") -> str:
        if not shown_before_first_prompt:
            shown_before_first_prompt.append(capsys.readouterr().err)
        return answers.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 0

    before = shown_before_first_prompt[0]
    validate.assert_awaited_once()
    assert "AL MENOS 5 registro(s)" in before
    assert "SUELO" in before and "no cuentas de usuario" in before
    assert "revoca TODAS las sesiones y refrescos" in before
    assert "INCOGNOSCIBLES" in before and "RESUCITARÁN" in before


def test_con_la_bandera_el_exito_dice_que_la_restauracion_queda_pendiente(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 0

    assert "marcada como pendiente" in capsys.readouterr().out


def test_sin_la_bandera_el_exito_no_habla_de_restauracion_pendiente(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 0

    assert "pendiente" not in capsys.readouterr().out


def test_con_la_bandera_la_declaracion_inversa_reconstruye_audita_y_lo_dice(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.rebuild.return_value = JournalRebuildResult(5, 5, CheckpointState.USABLE, 10, True, 5)
    prompts = typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 0

    assert len(prompts) == 2 and RESTORED_PHRASE in prompts[1] and PHRASE not in prompts[1]
    seams.rebuild.assert_awaited_once_with(settings, KEYRING, database_was_restored=True)
    seams.audit.assert_awaited_once()
    seams.reconciliation.assert_not_called()
    out = capsys.readouterr().out
    assert "SUPERADO y APARTADO" in out and "ya no avala nada" in out
    assert "prueba completa" not in out and "VERIFICADO" not in out
    assert "al menos 5 registro(s)" in out
    assert "anótalo" not in out and "NO queda" not in out and "constan en la auditoría" in out
    assert seams.audit.await_args.kwargs == {"database_was_restored": True}


def test_con_un_punto_de_control_contradictorio_sale_3_y_dice_que_retirarlo_a_mano(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.rebuild.return_value = JournalRebuildResult(
        5, 5, CheckpointState.USABLE, 10, True, 5, checkpoint_reseeded=False, checkpoint_left_contradicting=True
    )
    typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 3

    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "retira ese fichero" in captured.err and "no lo borres" in captured.err
    assert "Arranca ahora" not in text and "NO se negará" not in text and "no se negará" not in text
    seams.audit.assert_awaited_once()


def test_con_la_resiembra_fallida_y_el_punto_de_control_ausente_sigue_saliendo_0(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.rebuild.return_value = JournalRebuildResult(
        5, 5, CheckpointState.USABLE, 10, True, 5, checkpoint_reseeded=False
    )
    typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 0

    out = capsys.readouterr().out
    assert "no se negará" in out and "Arranca ahora" in out


def test_el_apunte_de_un_punto_de_control_contradictorio_no_lo_da_por_ausente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contradicting = JournalRebuildResult(
        5, 5, CheckpointState.USABLE, 10, True, 5, checkpoint_reseeded=False, checkpoint_left_contradicting=True
    )
    absent = JournalRebuildResult(5, 5, CheckpointState.USABLE, 10, True, 5, checkpoint_reseeded=False)

    contradicting_facts = _audited_facts(monkeypatch, contradicting, True)
    absent_facts = _audited_facts(monkeypatch, absent, True)

    assert contradicting_facts["checkpoint_absent"] is False
    assert contradicting_facts["checkpoint_contradicts_journal"] is True
    assert absent_facts["checkpoint_absent"] is True
    assert absent_facts["checkpoint_contradicts_journal"] is False


def _audited_facts(monkeypatch: pytest.MonkeyPatch, result: JournalRebuildResult, restored: bool) -> dict[str, object]:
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

    asyncio.run(_ORIGINAL_AUDIT(settings, result, database_was_restored=restored))  # type: ignore[arg-type]

    (entry,) = audited
    return {key.value: value for key, value in entry.change_summary.facts}  # type: ignore[attr-defined]


def test_con_la_bandera_el_apunte_lleva_la_declaracion_n_y_la_generacion_superada(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    facts = _audited_facts(monkeypatch, JournalRebuildResult(5, 5, CheckpointState.USABLE, 10, True, 5), True)

    assert facts["database_declared_restored"] is True
    assert facts["records_lost_floor_count"] == 5
    assert facts["checkpoint_set_aside"] is True and facts["checkpoint_reseeded"] is True
    assert facts["superseded_checkpoint_generation"] == 10
    assert "checkpoint_generation" not in facts and facts["checkpoint_verified"] is False


def test_con_la_bandera_y_sin_perdida_el_apunte_declara_y_dice_el_estado(monkeypatch: pytest.MonkeyPatch) -> None:
    facts = _audited_facts(monkeypatch, JournalRebuildResult(7, 7, CheckpointState.ABSENT), True)

    assert facts["database_declared_restored"] is True
    assert facts["records_lost_floor_count"] == 0
    assert str(facts["checkpoint_state_at_import"].value) == "absent"  # type: ignore[attr-defined]
    assert "checkpoint_set_aside" not in facts


def test_sin_la_bandera_el_apunte_no_lleva_ningun_hecho_de_la_declaracion(monkeypatch: pytest.MonkeyPatch) -> None:
    facts = _audited_facts(monkeypatch, JournalRebuildResult(7, 7, CheckpointState.USABLE, 7), False)

    assert set(facts) == {"lines_rebuilt_count", "last_generation", "checkpoint_verified", "checkpoint_absent", "checkpoint_generation"}


def test_las_dos_declaraciones_no_conviven_la_vieja_ante_la_bandera_se_rechaza(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 2

    assert "declaraciones contrarias" in capsys.readouterr().err
    seams.rebuild.assert_not_called()
    seams.audit.assert_not_called()


def test_con_la_bandera_otra_declaracion_cualquiera_rechaza(
    settings: Settings, seams: SimpleNamespace, validate: AsyncMock, typed: Callable[..., list[str]]
) -> None:
    typed(INSTANCE_ID, "si, restaurada")

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 2
    seams.rebuild.assert_not_called()


def test_sin_la_bandera_todo_sigue_como_antes(
    settings: Settings, seams: SimpleNamespace, validate: AsyncMock, typed: Callable[..., list[str]]
) -> None:
    prompts = typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 0

    validate.assert_not_called()
    seams.reconciliation.assert_awaited_once()
    assert "no se restauró" in prompts[1]
    seams.rebuild.assert_awaited_once_with(settings, KEYRING, database_was_restored=False)


def test_sin_la_bandera_la_declaracion_inversa_no_vale(
    settings: Settings, seams: SimpleNamespace, validate: AsyncMock, typed: Callable[..., list[str]]
) -> None:
    typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 2
    seams.rebuild.assert_not_called()


def test_el_marcador_restore_pending_no_bloquea_a_quien_declara_que_se_restauro(
    settings: Settings, seams: SimpleNamespace, validate: AsyncMock, typed: Callable[..., list[str]]
) -> None:
    """El marcador solo significa «la base se restauro»: es exactamente lo que se declara."""
    from melora.backup.restore_plan import RESTORE_MARKER_NAME

    (seams.instance_dir / RESTORE_MARKER_NAME).write_text("x", encoding="utf-8")
    typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 0
    seams.rebuild.assert_awaited_once()


def test_un_marcador_indeterminable_sigue_bloqueando_incluso_con_la_bandera(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No significa «la base se restauro» sino «el volumen esta roto»: declarar no arregla un permiso."""
    monkeypatch.setattr("melora.platform.safe_read.path_presence", lambda _path: None)
    prompts = typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 2
    assert prompts == []
    seams.rebuild.assert_not_called()
    err = capsys.readouterr().err
    assert "montaje o permisos" in err and "NO es una restauración" in err


def test_un_marcador_indeterminable_sin_la_bandera_sigue_rechazando_con_la_salida_de_siempre(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("melora.platform.safe_read.path_presence", lambda _path: None)
    typed(INSTANCE_ID, PHRASE)

    assert cli._journal_rebuild_from_db(settings) == 2
    seams.rebuild.assert_not_called()
    assert "--database-was-restored" in capsys.readouterr().err


@pytest.mark.parametrize("state", ["pending", "running", "failed"])
def test_una_reconciliacion_sin_terminar_no_bloquea_a_quien_declara_que_se_restauro(
    settings: Settings, seams: SimpleNamespace, validate: AsyncMock, typed: Callable[..., list[str]], state: str
) -> None:
    """Con los servicios parados, «en curso» son restos de una ejecucion cortada: la reconciliacion solo corre
    desde el arranque de `api`. Ni se lee el estado: no decide nada con la bandera."""
    seams.reconciliation.return_value = state
    typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 0
    seams.rebuild.assert_awaited_once()


def test_con_la_bandera_siguen_bloqueando_los_servicios_vivos_sin_validar_ni_preguntar(
    settings: Settings, seams: SimpleNamespace, validate: AsyncMock, typed: Callable[..., list[str]]
) -> None:
    seams.count.return_value = 2
    prompts = typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 2
    assert prompts == []
    validate.assert_not_called()
    seams.rebuild.assert_not_called()


def test_con_la_bandera_un_diario_que_ya_existe_sigue_rechazando(
    settings: Settings, seams: SimpleNamespace, validate: AsyncMock, typed: Callable[..., list[str]]
) -> None:
    from melora.platform.security_journal.writer import journal_path

    journal_path(seams.instance_dir).write_text("algo\n", encoding="utf-8")
    prompts = typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 2
    assert prompts == []
    seams.rebuild.assert_not_called()


def test_con_la_bandera_sin_terminal_rechaza_antes_de_la_declaracion_inversa(
    settings: Settings, seams: SimpleNamespace, validate: AsyncMock, typed: Callable[..., list[str]]
) -> None:
    """La guarda de terminal (D-404) va antes de la declaracion nueva."""
    seams.terminal.return_value = False
    prompts = typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 2
    assert prompts == []
    seams.rebuild.assert_not_called()


def test_con_la_bandera_un_rechazo_de_la_validacion_sale_2_sin_preguntar(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    validate.side_effect = JournalRebuildError("El punto de control no cuadra")
    prompts = typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 2
    assert prompts == [] and "no cuadra" in capsys.readouterr().err
    seams.rebuild.assert_not_called()


def test_con_la_bandera_el_desajuste_del_punto_de_control_lleva_las_dos_causas_como_sin_ella(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from melora.platform.security_journal.rebuild import JournalCheckpointMismatch

    validate.side_effect = JournalCheckpointMismatch("no cuadra")
    typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 2
    assert cli._CHECKPOINT_MISMATCH_CAUSES in capsys.readouterr().err


def test_el_resto_de_la_perdida_nombra_lo_que_supero_al_punto_de_control_y_si_se_resembro() -> None:
    unknown = cli._journal_import_loss_leftover(4, superseded_by="lo reconstruido")
    assert "superado por lo reconstruido" in unknown and "exportación" not in unknown
    assert "puede no haberse resembrado" in unknown
    reseeded = cli._journal_import_loss_leftover(4, superseded_by="lo reconstruido", checkpoint_reseeded=True)
    assert "puede no haberse" not in reseeded and "se resembró uno nuevo" in reseeded
    failed = cli._journal_import_loss_leftover(4, superseded_by="lo reconstruido", checkpoint_reseeded=False)
    assert "NO se pudo resembrar" in failed
    assert "superado por la exportación" in cli._journal_import_loss_leftover(4)
    assert cli._journal_import_loss_leftover(0) == ""


def test_con_la_bandera_un_fallo_de_disco_al_validar_sale_1_sin_preguntar(
    settings: Settings, seams: SimpleNamespace, validate: AsyncMock, typed: Callable[..., list[str]]
) -> None:
    validate.side_effect = OSError("disco")
    prompts = typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 1
    assert prompts == []


def test_un_punto_de_control_apartado_que_no_se_pudo_devolver_sale_3_y_no_2(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Es el unico caso en que SI se toco algo: queda trabajo manual. Subclase de `JournalRebuildError` (que sale 2)."""
    from melora.platform.security_journal.rebuild import JournalRebuildRestoreFailed

    seams.rebuild.side_effect = JournalRebuildRestoreFailed("el punto de control sigue apartado")
    typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 3

    assert "sigue apartado" in capsys.readouterr().err
    seams.audit.assert_not_called()


def test_no_poder_dejar_la_restauracion_pendiente_sale_2_y_no_como_traza(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`RestoreStateNotLeftPending` NO es un `JournalRebuildError` ni un `OSError`, asi que sin su propio `except`
    caeria al `except BaseException` final y el operador veria una traza. Corre ANTES de escribir el diario: no se
    toco nada, y 2 y no 1 porque repetir sin reparar la fila unica no ayuda."""
    from melora.platform.security_journal.restore_pending import RestoreStateNotLeftPending

    seams.rebuild.side_effect = RestoreStateNotLeftPending("la fila falta")
    typed(INSTANCE_ID, RESTORED_PHRASE)

    assert cli._journal_rebuild_from_db(settings, database_was_restored=True) == 2

    err = capsys.readouterr().err
    assert "No se ha escrito nada" in err
    assert "INSERT INTO restore_reconciliation" in err
    seams.audit.assert_not_called()


def _error_text_of_rebuild_write_failure(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
    failure: BaseException,
    *,
    restored: bool,
    state_after: str | BaseException = "pending",
) -> tuple[int, str]:
    """`state_after` es lo que la consola LEE del estado de restauracion tras el fallo, o lo que lanza esa lectura.

    La nota de «quedo pendiente» no se infiere: se mide. Y hay que poder medir los tres resultados, porque
    `_read_mirror` corre ANTES de `leave_restore_pending` y un fallo suyo llega al mismo `except` con el estado
    todavia en reposo: ahi afirmar que quedo pendiente seria mentir.
    """
    seams.rebuild.side_effect = failure
    # Solo con la bandera: SIN ella la consola lee ese mismo estado como GUARDA antes de preguntar, y un valor
    # distinto de reposo la haria rechazar antes de llegar al fallo que esta prueba quiere provocar.
    if restored:
        if isinstance(state_after, BaseException):
            seams.reconciliation.side_effect = state_after
        else:
            seams.reconciliation.return_value = state_after
    typed(INSTANCE_ID, RESTORED_PHRASE if restored else PHRASE)
    code = cli._journal_rebuild_from_db(settings, database_was_restored=restored)
    return code, capsys.readouterr().err


def test_una_salida_2_al_escribir_con_la_base_restaurada_dice_que_la_restauracion_quedo_pendiente(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from melora.platform.security_journal.rebuild import JournalRebuildError

    code, err = _error_text_of_rebuild_write_failure(
        settings, seams, typed, capsys, JournalRebuildError("el diario aparecio en la ventana"), restored=True
    )

    assert code == 2  # el codigo NO sube a 3: no queda trabajo manual
    assert "ventana" in err
    assert cli._RESTORE_LEFT_PENDING_NOTE in err
    assert "revocará TODAS las sesiones y refrescos" in err


def test_una_salida_1_al_escribir_con_la_base_restaurada_dice_que_la_restauracion_quedo_pendiente(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, err = _error_text_of_rebuild_write_failure(
        settings, seams, typed, capsys, OSError("disco lleno"), restored=True
    )

    assert code == 1
    assert cli._RESTORE_LEFT_PENDING_NOTE in err


def test_una_interrupcion_al_leer_el_estado_no_se_lleva_por_delante_el_mensaje_del_rechazo(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """El ORDEN de impresion es la proteccion, no un detalle de estilo.

    La nota lee la base, y una interrupcion durante esa lectura se propaga a proposito (no se traga un Ctrl-C). Si el
    texto completo se construyera antes de imprimir, esa interrupcion se llevaria por delante el mensaje del rechazo:
    el operador no veria NADA en un camino de recuperacion. Imprimiendo primero, lo peor que se pierde es la nota.
    """
    from melora.platform.security_journal.rebuild import JournalRebuildError

    seams.rebuild.side_effect = JournalRebuildError("el diario aparecio en la ventana")
    seams.reconciliation.side_effect = KeyboardInterrupt()
    typed(INSTANCE_ID, RESTORED_PHRASE)

    with pytest.raises(KeyboardInterrupt):
        cli._journal_rebuild_from_db(settings, database_was_restored=True)

    assert "el diario aparecio en la ventana" in capsys.readouterr().err


def test_si_el_estado_sigue_en_reposo_no_se_afirma_que_quedo_pendiente(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """El caso que la nota inferida se comia: `_read_mirror` corre ANTES de dejar el estado pendiente, asi que un
    fallo suyo sale por este mismo `except` **sin** haberlo tocado. Afirmar ahi que quedo pendiente seria falso, y
    una afirmacion falsa en un camino de recuperacion se cree."""
    code, err = _error_text_of_rebuild_write_failure(
        settings, seams, typed, capsys, OSError("la base no responde"), restored=True, state_after="idle"
    )

    assert code == 1
    assert cli._RESTORE_LEFT_PENDING_NOTE not in err
    assert cli._RESTORE_PENDING_UNKNOWN_NOTE not in err


def test_si_no_se_puede_leer_el_estado_se_dice_que_no_se_sabe_y_no_se_afirma(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """El fallo de la salida 1 puede ser la base misma, y entonces la lectura de comprobacion falla tambien. No se
    enmascara el fallo original ni se afirma nada: se dice que no se sabe y que hay que comprobarlo."""
    code, err = _error_text_of_rebuild_write_failure(
        settings,
        seams,
        typed,
        capsys,
        OSError("disco lleno"),
        restored=True,
        state_after=RuntimeError("la base no responde"),
    )

    assert code == 1
    assert cli._RESTORE_PENDING_UNKNOWN_NOTE in err
    assert cli._RESTORE_LEFT_PENDING_NOTE not in err


def test_no_poder_dejar_la_restauracion_pendiente_no_lleva_la_nota_de_que_quedo_pendiente(
    settings: Settings,
    seams: SimpleNamespace,
    validate: AsyncMock,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from melora.platform.security_journal.restore_pending import RestoreStateNotLeftPending

    code, err = _error_text_of_rebuild_write_failure(
        settings, seams, typed, capsys, RestoreStateNotLeftPending("la fila falta"), restored=True
    )

    assert code == 2
    assert "No se ha escrito nada" in err
    assert cli._RESTORE_LEFT_PENDING_NOTE not in err


def test_sin_la_bandera_las_salidas_al_escribir_no_llevan_la_nota_de_restauracion_pendiente(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Sin la bandera no se toca el estado de la reconciliacion: decir que quedo pendiente seria mentir al reves."""
    from melora.platform.security_journal.rebuild import JournalRebuildError

    code_two, err_two = _error_text_of_rebuild_write_failure(
        settings, seams, typed, capsys, JournalRebuildError("rechazo"), restored=False
    )
    code_one, err_one = _error_text_of_rebuild_write_failure(
        settings, seams, typed, capsys, OSError("disco"), restored=False
    )

    assert (code_two, code_one) == (2, 1)
    assert "pendiente" not in err_two and "pendiente" not in err_one


def test_el_remedio_de_ese_fallo_no_ofrece_revocar_a_mano_las_sesiones() -> None:
    """La version anterior del mensaje decia «revoca a mano todas las sesiones y refrescos», y era INCOMPLETA: la
    reconciliacion hace cuatro cosas mas (pasa a `disabled` las identidades resucitadas y revoca invitaciones
    pendientes y vales de restablecimiento). Quien la siguiera se quedaba con cuentas resucitadas HABILITADAS. Ahora
    el estado se deja pendiente ANTES del diario, asi que no hay nada escrito y el remedio es reparar la fila."""
    message = cli._RESTORE_STATE_NOT_LEFT_MESSAGE

    assert "a mano" not in message
    assert "NO repitas" not in message  # no hay diario escrito que impida repetir
    assert "repite la orden" in message


def test_el_mensaje_de_la_segunda_salida_dice_que_existe_y_con_que_orden() -> None:
    message = cli._RESTORED_DATABASE_REFUSAL
    assert "rebuild-from-db --database-was-restored" in message
    assert "PENDIENTE" not in message and "no existe todavía" not in message
    assert "D-403 (pendiente)" not in (cli._journal_rebuild_from_db.__doc__ or "")
