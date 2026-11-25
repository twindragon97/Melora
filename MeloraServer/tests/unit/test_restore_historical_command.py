"""Las guardas de `melora restore-historical` (M25 P9 S2a): bandera, servicios parados, `instance_id` y selección.

Establece el patrón para probar `input()`: la fixture `typed` parchea `builtins.input` con respuestas en orden y
**lanza `EOFError` cuando se agotan**, que es lo que hace un terminal cerrado. Así una prueba que olvida una respuesta
no se cuelga: el código la trata como confirmación rechazada.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest

from melora.entrypoints import cli
from melora.platform.config import DatabaseRoleCredentials, Environment, Settings

INSTANCE_ID = "instancia-de-prueba"


def _candidate(username: str, version: int = 1) -> cli._ResurrectionCandidate:
    return cli._ResurrectionCandidate(username, version, b"\x07" * 32)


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
    )
    monkeypatch.setattr("melora.backup.restore_guard.count_application_connections", seams.count)
    monkeypatch.setattr(cli, "_load_keyring_read_only", seams.keyring)
    monkeypatch.setattr(cli, "_read_resurrection_state", seams.state)
    return seams


@pytest.fixture
def no_effects(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Cada punto de entrada de un efecto (anexar, reconciliar, contener, auditar) falla si se llama."""
    called: list[str] = []

    def forbidden(name: str) -> Callable[..., None]:
        def fail(*_args: object, **_kwargs: object) -> None:
            called.append(name)
            raise AssertionError(f"restore-historical no debe llamar a {name}")

        return fail

    for module_path, name in (
        # `stage_tombstones_overridden` ya no esta en la lista porque ya no existe: se retiro el 2026-11-25 al medir
        # que anexar el override por el espejo no puede funcionar con una base restaurada (ficha de P9 §0.3).
        ("melora.platform.security_journal.reconcile", "contain_resurrected_identities"),
        ("melora.platform.security_journal.reconcile", "append_missing_tombstones"),
        ("melora.platform.security_journal.writer", "stage"),
        ("melora.platform.security_journal.writer", "flush"),
    ):
        monkeypatch.setattr(f"{module_path}.{name}", forbidden(name))
    return called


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


def test_camino_feliz_con_una_cuenta_imprime_y_sale_0_sin_efectos(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    no_effects: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    typed(INSTANCE_ID, "2")

    code = cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert code == 0
    output = capsys.readouterr().out
    assert "1 cuenta(s)" in output
    assert "- beto" in output and "- ana" not in output
    assert "identidad real" in output
    assert "No se ha hecho nada" in output
    assert "07" * 8 not in output
    assert no_effects == []


def test_camino_feliz_con_all_y_segunda_confirmacion_lista_todas(
    settings: Settings,
    seams: SimpleNamespace,
    typed: Callable[..., list[str]],
    no_effects: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    typed(INSTANCE_ID, "ALL", "RESUCITAR TODAS")

    code = cli._restore_historical(settings, _args("--ignore-tombstones"))

    assert code == 0
    output = capsys.readouterr().out
    assert "2 cuenta(s)" in output
    assert "- ana" in output and "- beto" in output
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
