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
from melora.platform.security_journal.rebuild import JournalRebuildError, JournalRebuildResult, rebuild_journal_from_rows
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

    async def interrupted_after_fsync(_settings: object, _keyring: object) -> JournalRebuildResult:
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

    async def interrupted_before_fsync(_settings: object, _keyring: object) -> JournalRebuildResult:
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

    async def real_engine(_settings: object, _keyring: object) -> JournalRebuildResult:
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
    assert "solo la primera está implementada" in error and "no hay ninguna opción que salte" in error
    assert "melora journal import-from-backup <directorio de la copia>" in error
    assert "--accept-journal-loss" in error and "PENDIENTE" in error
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

    async def real_engine(_settings: object, _keyring: object) -> JournalRebuildResult:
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
