"""Las guardas de `melora restore-historical` (M25 P9 S2a): bandera, servicios parados, `instance_id` y selección.

Establece el patrón para probar `input()`: la fixture `typed` parchea `builtins.input` con respuestas en orden y
**lanza `EOFError` cuando se agotan**, que es lo que hace un terminal cerrado. Así una prueba que olvida una respuesta
no se cuelga: el código la trata como confirmación rechazada.
"""

from __future__ import annotations

import time
import uuid
from types import SimpleNamespace
from typing import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import OperationalError

from melora.entrypoints import cli
from melora.platform.config import DatabaseRoleCredentials, Environment, Settings

INSTANCE_ID = "instancia-de-prueba"


USER_IDS = {name: uuid.uuid4() for name in ("ana", "beto")}


def _candidate(username: str, version: int = 1, generations: tuple[int, ...] = (10,)) -> cli._ResurrectionCandidate:
    return cli._ResurrectionCandidate(username, version, b"\x07" * 32, USER_IDS[username], generations)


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
def seams(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    seams = SimpleNamespace(
        count=AsyncMock(return_value=0),
        keyring=MagicMock(return_value=object()),
        state=AsyncMock(return_value=(INSTANCE_ID, [_candidate("ana"), _candidate("beto")])),
        terminal=MagicMock(return_value=True),
    )
    monkeypatch.setattr(cli, "_stdin_is_terminal", seams.terminal)
    monkeypatch.setattr("melora.backup.restore_guard.count_application_connections", seams.count)
    monkeypatch.setattr(cli, "_load_keyring_read_only", seams.keyring)
    monkeypatch.setattr(cli, "_read_resurrection_state", seams.state)
    return seams


def _forbid(monkeypatch: pytest.MonkeyPatch, called: list[str], entries: tuple[tuple[str, str], ...]) -> None:
    def forbidden(name: str) -> Callable[..., None]:
        def fail(*_args: object, **_kwargs: object) -> None:
            called.append(name)
            raise AssertionError(f"restore-historical no debe llamar a {name}")

        return fail

    for module_path, name in entries:
        monkeypatch.setattr(f"{module_path}.{name}", forbidden(name))


# Lo que la orden NUNCA llama, ni siquiera con efectos: la reconciliacion corre al arrancar `api`, no aqui, y el
# override nace en el fichero (`stage_tombstones_overridden` se retiro el 2026-11-25, ficha de P9 §0.3).
_NEVER_CALLED = (
    ("melora.platform.security_journal.reconcile", "contain_resurrected_identities"),
    ("melora.platform.security_journal.reconcile", "append_missing_tombstones"),
    ("melora.platform.security_journal.writer", "stage"),
    ("melora.platform.security_journal.writer", "flush"),
)
_EFFECT_ENTRY_POINTS = (
    ("melora.platform.security_journal.reconcile", "append_overridden_to_journal"),
    ("melora.identity.account_state_write", "write_account_status"),
    ("melora.identity.sessions", "revoke_sessions_for_user"),
    ("melora.audit.store", "record"),
)


@pytest.fixture
def no_effects(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Cada punto de entrada de un efecto (anexar, desactivar, revocar, auditar) falla si se llama."""
    called: list[str] = []
    _forbid(monkeypatch, called, _NEVER_CALLED + _EFFECT_ENTRY_POINTS)
    return called


class _FakeConnection:
    pass


class _FakeTransaction:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    async def __aenter__(self) -> _FakeConnection:
        self.events.append("begin")
        return _FakeConnection()

    async def __aexit__(self, exc_type: object, *_rest: object) -> None:
        self.events.append("rollback" if exc_type else "commit")


@pytest.fixture
def effects(monkeypatch: pytest.MonkeyPatch, tmp_path) -> SimpleNamespace:
    """Sustituye los efectos por registradores; `events` guarda el orden en que ocurren (y begin/commit/rollback)."""
    events: list[str] = []
    engine = MagicMock()
    engine.begin = lambda: _FakeTransaction(events)
    engine.dispose = AsyncMock()

    async def revoke(_engine: object, user_id: uuid.UUID, reason: str) -> int:
        events.append("revoke")
        return 0

    async def disable(_connection: object, user_id: uuid.UUID, status: str, _now: object) -> None:
        events.append("disable")
        effects.disabled.append((user_id, status))

    async def read_mirror_state(_engine: object) -> SimpleNamespace:
        return SimpleNamespace(instance_id=INSTANCE_ID)

    def append(
        _file: object,
        _keyring: object,
        generations: list[int],
        *,
        instance_id: str,
        disable_subjects: bool = False,
        on_written: Callable[[], None] | None = None,
    ) -> list[int]:
        assert disable_subjects, "la orden debe pedir las lineas user_disabled (D-93 frente al 4B)"
        events.append("append")
        effects.instance_ids.append(instance_id)
        effects.generations.append(sorted(generations))
        # Como la primitiva real: avisa justo tras el fsync, y un fallo posterior (cierre, cerrojo) llega despues.
        if on_written is not None:
            on_written()
        if effects.error_after_write is not None:
            raise effects.error_after_write
        return list(range(100, 100 + effects.lines))

    async def record(_connection: object, entry: object) -> None:
        events.append("audit")
        effects.audited.append(entry)

    effects = SimpleNamespace(
        events=events,
        disabled=[],
        generations=[],
        audited=[],
        instance_ids=[],
        lines=1,
        append=append,
        record=record,
        error_after_write=None,
    )
    monkeypatch.setattr("melora.platform.security_journal.startup.read_mirror_state", read_mirror_state)
    monkeypatch.setattr("sqlalchemy.ext.asyncio.create_async_engine", lambda *_a, **_k: engine)
    monkeypatch.setattr("melora.platform.config.security_journal_directory", lambda: tmp_path)
    monkeypatch.setattr("melora.identity.sessions.revoke_sessions_for_user", revoke)
    monkeypatch.setattr("melora.identity.account_state_write.write_account_status", disable)
    monkeypatch.setattr(
        "melora.platform.security_journal.reconcile.append_overridden_to_journal",
        lambda *args, **kwargs: effects.append(*args, **kwargs),
    )
    monkeypatch.setattr("melora.audit.store.record", lambda *args: effects.record(*args))
    _forbid(monkeypatch, [], _NEVER_CALLED)
    return effects


@pytest.fixture
def typed(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[str]]:
    """`typed("a", "b")` hace que `input()` devuelva `a` y luego `b`; después, `EOFError`. Devuelve los prompts vistos."""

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


def _args(*extra: str):
    return cli._build_parser(Environment.PRODUCTION).parse_args(["restore-historical", *extra])


def test_sin_la_bandera_no_se_hace_nada_y_lo_dice(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    prompts = typed(INSTANCE_ID)

    code = cli._restore_historical(settings, _args())

    assert code == 2
    assert "--ignore-tombstones" in capsys.readouterr().err
    assert prompts == []
    seams.count.assert_not_called()
    seams.state.assert_not_called()


def test_con_api_o_worker_vivos_se_niega(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    seams.count.return_value = 2
    prompts = typed(INSTANCE_ID)

    code = cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert code == 2
    error = capsys.readouterr().err
    assert "melora_app" in error and "melora_worker" in error
    assert prompts == []
    seams.state.assert_not_called()


def test_un_instance_id_mal_tecleado_rechaza(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    prompts = typed("otra-instancia", "all", "RESUCITAR TODAS")

    code = cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert code == 2
    captured = capsys.readouterr()
    assert INSTANCE_ID not in captured.err + captured.out
    assert len(prompts) == 1


def test_una_entrada_cerrada_en_la_confirmacion_rechaza(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    prompts = typed()

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 2
    # Se detuvo en la confirmación: ni siquiera llegó a listar las cuentas.
    assert len(prompts) == 1
    assert "1. ana" not in capsys.readouterr().out


def test_all_sin_la_segunda_confirmacion_rechaza(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    typed(INSTANCE_ID, "all", "no")

    code = cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert code == 2
    assert "Se iban a resucitar" not in capsys.readouterr().out


def test_all_con_entrada_cerrada_en_la_segunda_confirmacion_rechaza(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    typed(INSTANCE_ID, "all")

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 2


@pytest.mark.parametrize("answer", ["", "0", "3", "x", "1,,2", "-1"])
def test_una_seleccion_no_valida_rechaza(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], answer: str
) -> None:
    typed(INSTANCE_ID, answer)

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 2


def test_sin_candidatos_no_hay_nada_que_elegir(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.state.return_value = (INSTANCE_ID, [])
    prompts = typed(INSTANCE_ID, "all")

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 2
    assert len(prompts) == 1


def test_un_fallo_al_leer_el_estado_sale_1_sin_preguntar(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    seams.state.side_effect = OSError("disco")
    prompts = typed(INSTANCE_ID)

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 1
    assert prompts == []


def test_sin_terminal_rechaza_sin_preguntar_ni_tocar_nada(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """D-404: `printf 'id\\nall\\nRESUCITAR TODAS\\n' | melora restore-historical ...` no cumple la ceremonia."""
    seams.terminal.return_value = False
    prompts = typed(INSTANCE_ID, "all", "RESUCITAR TODAS")

    code = cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert code == cli._EXIT_REFUSED
    assert "terminal interactivo" in capsys.readouterr().err
    assert prompts == []
    assert effects.events == []


def test_camino_feliz_con_una_cuenta_anexa_una_vez_desactiva_audita_y_manda_arrancar(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.state.return_value = (INSTANCE_ID, [_candidate("ana", generations=(10,)), _candidate("beto", generations=(11, 12))])
    typed(INSTANCE_ID, "2")

    code = cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert code == 0
    output = capsys.readouterr().out
    assert "1 cuenta(s)" in output
    assert "- beto" in output and "- ana" not in output
    assert "identidad real" in output
    assert "07" * 8 not in output and str(USER_IDS["beto"]) not in output
    assert "Arranca ahora los servicios" in output
    # Una sola llamada, con TODAS las generaciones de la cuenta elegida y ninguna de la otra.
    assert effects.generations == [[11, 12]]
    assert effects.disabled == [(USER_IDS["beto"], "disabled")]
    # Las sesiones, la desactivacion y el anexo ocurren antes del commit, y la auditoria despues del anexo.
    assert effects.events == ["revoke", "begin", "disable", "append", "audit", "commit"]
    # El anexo se guarda contra el diario de otra instancia con la instancia de LA BASE (la del espejo).
    assert effects.instance_ids == [INSTANCE_ID]


def test_si_no_se_pueden_contar_las_conexiones_sale_1_sin_preguntar(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]]
) -> None:
    """No se ha tocado nada y la base puede volver: repetir SI ayuda, asi que es 1 y no 2."""
    seams.count.side_effect = OSError("red")
    prompts = typed(INSTANCE_ID)

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 1
    assert prompts == []
    seams.state.assert_not_called()


@pytest.mark.parametrize(("second_count", "expected_code"), [(3, 2), (OSError("red"), 1)])
def test_si_api_arranca_mientras_el_operador_lee_no_se_hace_ningun_efecto(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    second_count: object,
    expected_code: int,
) -> None:
    """TOCTOU de duracion humana: el recuento se REPITE tras las preguntas; sin el, la reconciliacion purgaria la cuenta.

    Conexiones abiertas: 2 (hay que parar los servicios). No poder contarlas: 1 (repetible)."""
    seams.count.side_effect = [0, second_count]
    typed(INSTANCE_ID, "all", "RESUCITAR TODAS")

    code = cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert code == expected_code
    assert seams.count.await_count == 2
    assert effects.events == [] and effects.instance_ids == []
    assert "no se ha hecho nada" in capsys.readouterr().err


def test_el_apunte_de_auditoria_lleva_recuentos_y_ni_nombres_ni_digests(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], effects: SimpleNamespace
) -> None:
    typed(INSTANCE_ID, "all", "RESUCITAR TODAS")

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 0

    (entry,) = effects.audited
    assert entry.action.value == "restore.tombstones_overridden"
    facts = {key.value: value for key, value in entry.change_summary.facts}
    assert facts == {"accounts_resurrected_count": 2, "override_lines_count": 1}


def test_all_desactiva_todas_y_dos_cuentas_de_la_misma_version_dan_una_linea_pero_dos_cuentas(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    typed(INSTANCE_ID, "ALL", "RESUCITAR TODAS")
    effects.lines = 1  # el diario emite una linea por version de clave: dos cuentas de la version 1, una linea

    code = cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert code == 0
    output = capsys.readouterr().out
    assert "2 cuenta(s) resucitada(s)" in output and "1 línea(s)" in output
    assert "- ana" in output and "- beto" in output
    assert effects.generations == [[10]]
    assert sorted(effects.disabled) == sorted((user_id, "disabled") for user_id in USER_IDS.values())
    facts = {key.value: value for key, value in effects.audited[0].change_summary.facts}
    assert facts["accounts_resurrected_count"] == 2 and facts["override_lines_count"] == 1


def test_una_cuenta_con_dos_versiones_cuenta_como_una_cuenta(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], effects: SimpleNamespace
) -> None:
    seams.state.return_value = (
        INSTANCE_ID,
        [_candidate("ana", version=1, generations=(10,)), _candidate("ana", version=2, generations=(20,))],
    )
    typed(INSTANCE_ID, "all", "RESUCITAR TODAS")
    effects.lines = 2

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 0

    assert effects.generations == [[10, 20]]
    assert effects.disabled == [(USER_IDS["ana"], "disabled")]
    facts = {key.value: value for key, value in effects.audited[0].change_summary.facts}
    assert facts == {"accounts_resurrected_count": 1, "override_lines_count": 2}


def test_elegir_por_numero_una_cuenta_con_dos_versiones_cubre_las_dos_generaciones(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seams.state.return_value = (
        INSTANCE_ID,
        [
            _candidate("ana", version=1, generations=(10,)),
            _candidate("ana", version=2, generations=(20,)),
            _candidate("beto", version=1, generations=(30,)),
        ],
    )
    typed(INSTANCE_ID, "1")

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 0

    out = capsys.readouterr().out
    # La misma cuenta no sale dos veces en la lista: dos «ana» indistinguibles eran la trampa.
    assert out.count("1. ana") == 1 and "2. beto" in out and "3." not in out
    # Ninguna generacion de ana queda vigente; la de beto no se toca.
    assert effects.generations == [[10, 20]]
    assert effects.disabled == [(USER_IDS["ana"], "disabled")]


def test_un_ctrl_c_despues_de_anexar_avisa_y_sale_con_el_codigo_3(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """El 3 es la senal «se toco algo y queda trabajo manual»: `SystemExit` sigue desenrollando la pila, pero el
    codigo de salida real es 3 y no 130."""

    async def interrupted_record(_connection: object, _entry: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("melora.audit.store.record", interrupted_record)
    typed(INSTANCE_ID, "1")

    with pytest.raises(SystemExit) as exit_info:
        cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert exit_info.value.code == 3
    assert "NO arranques" in capsys.readouterr().err


def test_un_ctrl_c_antes_de_anexar_se_propaga_y_no_sale_3(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def interrupted_append(*_args: object, **_kwargs: object) -> list[int]:
        raise KeyboardInterrupt

    monkeypatch.setattr("melora.platform.security_journal.reconcile.append_overridden_to_journal", interrupted_append)
    typed(INSTANCE_ID, "1")

    with pytest.raises(KeyboardInterrupt):
        cli._restore_historical(settings, _args("--ignore-tombstones"))

    error = capsys.readouterr().err
    assert "NO arranques" not in error


def test_un_fallo_de_auditoria_despues_de_anexar_sale_3_sin_volcar_el_detalle(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def failing_record(_connection: object, _entry: object) -> None:
        raise OperationalError("INSERT secreto-dato", {"p": "digest-secreto"}, Exception("DETAIL: digest-secreto"))

    monkeypatch.setattr("melora.audit.store.record", failing_record)
    typed(INSTANCE_ID, "1")

    code = cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert code == 3
    captured = capsys.readouterr()
    assert "OperationalError" in captured.err and "NO arranques" in captured.err
    assert "secreto" not in captured.out + captured.err
    # El anexo ya ocurrio y la transaccion se deshizo: la cuenta NO quedo desactivada.
    assert effects.events[-2:] == ["append", "rollback"]


def test_un_fallo_al_cerrar_despues_del_fsync_sale_3_y_no_dice_que_se_repita(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """La linea de anulacion ESTA en disco y la transaccion hace rollback: la cuenta queda activa con el tombstone
    anulado. Antes la marca la ponia el llamante al retornar y esto salia como 1 + «Repite la orden»."""
    effects.error_after_write = OSError("cierre")
    typed(INSTANCE_ID, "1")

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 3

    error = capsys.readouterr().err
    assert "NO arranques" in error and "OSError" in error
    assert "no se ha anulado ningún tombstone" not in error and "Repite la orden" not in error
    assert effects.events[-2:] == ["append", "rollback"]


def test_un_ctrl_c_mientras_el_hilo_escribe_ve_la_marca_puesta_por_la_primitiva(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`asyncio.run` une el hilo del ejecutor antes de que el manejador lea la marca; con la marca puesta tras el
    fsync por la propia primitiva, un cierre que falla despues del Ctrl-C no la deja en False."""
    import _thread

    effects.error_after_write = OSError("cierre")
    original_append = effects.append

    def interrupting_append(*args: object, **kwargs: object) -> list[int]:
        _thread.interrupt_main()
        time.sleep(0.2)
        return original_append(*args, **kwargs)

    effects.append = interrupting_append
    typed(INSTANCE_ID, "1")

    with pytest.raises(SystemExit) as exit_info:
        cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert exit_info.value.code == 3
    error = capsys.readouterr().err
    assert "NO arranques" in error and "no se ha anulado ningún tombstone" not in error


def test_un_fallo_antes_de_anexar_sale_1_y_no_deja_nada(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    effects: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from melora.platform.security_journal.reconcile import JournalReconciliationError

    def refusing_append(*_args: object, **_kwargs: object) -> list[int]:
        raise JournalReconciliationError("no es un user_deleted vigente")

    monkeypatch.setattr("melora.platform.security_journal.reconcile.append_overridden_to_journal", refusing_append)
    typed(INSTANCE_ID, "1")

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 1
    assert effects.audited == []
    assert effects.events[-1] == "rollback"


def _journal_with_enabled_then_deleted(path, digest: bytes) -> None:
    """gen 1 inicio, gen 2 `user_enabled` de la cuenta (posterior a la copia), gen 3 su `user_deleted`."""
    from datetime import datetime, timezone

    from melora.platform.security_journal.format import GENESIS_PREV, build_line

    tombstone = {
        "id": str(uuid.UUID(int=digest[0])),
        "subject_digest": digest.hex(),
        "digest_key_version": 1,
        "pseudonym": f"deleted-user:{digest[0]:026X}",
        "deleted_at": "2026-11-20T00:00:00+00:00",
    }
    entries = [
        ("journal_initialized", None, None, {}),
        ("user_enabled", digest, 1, {"via": "admin"}),
        ("user_deleted", digest, 1, {"tombstone": tombstone}),
    ]
    lines, prev = [], GENESIS_PREV
    for generation, (kind, subject, version, payload) in enumerate(entries, start=1):
        line, prev = build_line(
            kind=kind, instance_id=uuid.UUID(int=1), generation=generation,
            at=datetime(2026, 11, 25, tzinfo=timezone.utc), subject_digest=subject,
            digest_key_version=version, payload=payload, prev=prev,
        )
        lines.append(line)
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def _last_status_for(path, digest: bytes) -> str:
    from melora.platform.security_journal.reapply_plan import SetAccountStatus, plan_security_reapply
    from melora.platform.security_journal.reconcile import read_journal_fields

    operations = plan_security_reapply(read_journal_fields(path), journal_generation=1)
    return [op.status for op in operations if isinstance(op, SetAccountStatus) and op.subject.subject_digest == digest][-1]


def test_el_plan_de_reaplicacion_termina_con_la_cuenta_desactivada_aunque_hubiera_un_user_enabled_posterior(tmp_path) -> None:
    """Protege D-93 sobre el diario REAL: el 4B reaplica por generacion y gana la ultima linea de estado."""
    from melora.platform.keyring import Keyring
    from melora.platform.security_journal.reconcile import append_overridden_to_journal

    keyring = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
    journal = tmp_path / "journal.jsonl"
    digest = b"\x0a" * 32
    _journal_with_enabled_then_deleted(journal, digest)

    # Sin las lineas `user_disabled` (lo que hacia el override a secas) el 4B reactiva la cuenta.
    plain = tmp_path / "plain.jsonl"
    plain.write_bytes(journal.read_bytes())
    append_overridden_to_journal(plain, keyring, [3], instance_id=uuid.UUID(int=1))
    assert _last_status_for(plain, digest) == "active"

    written = append_overridden_to_journal(journal, keyring, [3], instance_id=uuid.UUID(int=1), disable_subjects=True)

    assert written == [4]  # solo el override se devuelve; la desactivacion va detras (gen 5)
    assert _last_status_for(journal, digest) == "disabled"
    lines = journal.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 5
    # El diario es forense: esta linea no la escribio ningun administrador.
    from melora.platform.security_journal.format import parse_line

    assert parse_line(lines[4])["payload"] == {"via": "restore_historical"}


def test_una_confirmacion_rechazada_no_toca_nada(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], no_effects: list[str]
) -> None:
    typed(INSTANCE_ID, "all", "no")

    assert cli._restore_historical(settings, _args("--ignore-tombstones")) == 2
    assert no_effects == []


def test_sin_la_bandera_ni_se_intenta_un_efecto(
    settings: Settings, seams: SimpleNamespace, typed: Callable[..., list[str]], no_effects: list[str]
) -> None:
    typed(INSTANCE_ID, "all", "RESUCITAR TODAS")

    assert cli._restore_historical(settings, _args()) == 2
    assert no_effects == []


def test_el_subcomando_esta_despachado_desde_main(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = MagicMock(return_value=0)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    # `main` reconfigura el logging de todo el proceso; sin esto la configuración se filtra a las pruebas siguientes.
    monkeypatch.setattr(cli, "configure_logging", lambda _level: None)
    monkeypatch.setattr(cli, "_restore_historical", called)

    assert cli.main(["restore-historical", "--ignore-tombstones"]) == 0
    called.assert_called_once()
