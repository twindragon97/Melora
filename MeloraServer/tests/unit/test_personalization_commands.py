"""Órdenes `melora personalization show|evaluate` (M23a S15): forma, formato y que no sale ningún nombre."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest

from melora.entrypoints import cli
from melora.lastfm import personalization_commands as commands
from melora.platform.config import Environment

NOW = datetime(2026, 10, 31, 10, 5, tzinfo=timezone.utc)
SEEDED_NAMES = ("Radiohead", "Paranoid Android", "indie-rock", "joel_lastfm")


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def scalar_one_or_none(self) -> Any:
        return next(iter(self._rows[0].values())) if self._rows else None

    def mappings(self) -> "_Result":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[dict[str, Any]]:
        return self._rows

    def __iter__(self):
        return iter(self._rows)


class _Connection:
    def __init__(self, tables: dict[str, list[dict[str, Any]]], statements: list[str]) -> None:
        self._tables = tables
        self._statements = statements

    async def __aenter__(self) -> "_Connection":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        self._statements.append(sql)
        for table, rows in self._tables.items():
            if f"FROM {table}" in sql:
                return _Result(rows)
        raise AssertionError(f"consulta inesperada: {sql}")


class _Engine:
    def __init__(self, tables: dict[str, list[dict[str, Any]]]) -> None:
        self.statements: list[str] = []
        self._tables = tables

    def connect(self) -> _Connection:
        return _Connection(self._tables, self.statements)


class _Evaluator:
    async def seed_counts(self, user_id: Any) -> tuple[int, int, int]:
        return 10, 8, 7


def _tables(**overrides: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    dimensions = {
        "dimensions": {"artist_breadth": {"observed": 14, "target": 15, "score": 0.93, "weight": 20}},
        "failed_prerequisites": [],
    }
    tables: dict[str, list[dict[str, Any]]] = {
        "lastfm_link": [{"status": "linked", "lastfm_username": "joel_lastfm"}],
        "personalization_settings": [{"use_listening_history": True}],
        "personalization_readiness": [
            {
                "engine_state": "warming",
                "published_state": "warming",
                "reason_code": "warming",
                "coverage": 58.0,
                "dimensions": json.dumps(dimensions),
                "evaluated_at": NOW,
                "initial_sweep_done_at": NOW,
            }
        ],
        "personalization_signal": [
            {"kind": "top_artist", "period": "overall", "total": 21, "artist_key": "Radiohead"},
            {"kind": "top_artist", "period": "1month", "total": 9, "artist_key": "Radiohead"},
            {"kind": "loved", "period": "", "total": 61, "title_key": "Paranoid Android"},
        ],
        "lastfm_signal_sync": [
            {
                "signal": "recent",
                "last_outcome": "ok",
                "last_success_at": NOW - timedelta(minutes=3),
                "failing_since": None,
                "observed_total": 42,
                "tag_name": "indie-rock",
            },
            {
                "signal": "top_artists_overall",
                "last_outcome": "unreadable",
                "last_success_at": None,
                "failing_since": NOW - timedelta(hours=1),
                "observed_total": None,
            },
        ],
    }
    tables.update(overrides)
    return tables


def _render(tables: dict[str, list[dict[str, Any]]]) -> tuple[str, _Engine]:
    engine = _Engine(tables)
    report = asyncio.run(commands.load_report(engine, _Evaluator(), uuid4(), "joel", NOW))  # type: ignore[arg-type]
    return commands.render_report(report), engine


def test_show_da_el_formato_de_la_especificacion() -> None:
    output, _ = _render(_tables())

    assert "user: joel  link: linked  use_listening_history: true" in output
    assert "engine: warming  published: warming / warming  coverage: 58.0  evaluated: 2026-10-31T10:05Z" in output
    assert "initial_sweep: done" in output
    assert "artist_breadth 14/15" in output and "prerequisites: ok" in output
    assert "top_artist overall 21 / 1month 9" in output and "loved 61" in output
    assert "recent total 42" in output
    assert "sync:        recent ok last_success 3 min ago" in output
    assert "top_artists_overall unreadable failing_since 2026-10-31T09:05Z" in output
    assert "seeds:       10 selected, 8 with >=5 similar, 7 with >=3 tags" in output


def test_show_no_imprime_ningun_nombre_y_no_los_selecciona() -> None:
    output, engine = _render(_tables())

    for name in SEEDED_NAMES:
        assert name not in output
    selected = " ".join(engine.statements).lower()
    for column in ("artist_key", "title_key", "lastfm_username", "artist_name", "tag_name", "similar_name"):
        assert column not in selected


def test_show_sin_vincular_dice_not_linked_y_no_lanza() -> None:
    output, _ = _render(_tables(lastfm_link=[], personalization_readiness=[], personalization_signal=[], lastfm_signal_sync=[]))

    assert "link: not_linked" in output
    assert "signals:     none" in output
    assert "sync:        none" in output


def test_usuario_inexistente_sale_con_2_y_sin_traza(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def no_user(engine: Any, login: str) -> None:
        return None

    monkeypatch.setattr(commands, "find_user_id", no_user)
    from sqlalchemy.ext import asyncio as sqlalchemy_asyncio

    class _Disposable:
        async def dispose(self) -> None:
            return None

    monkeypatch.setattr(sqlalchemy_asyncio, "create_async_engine", lambda *args, **kwargs: _Disposable())

    class _Settings:
        owner_database_url = "postgresql+asyncpg://x"

    args = cli._build_parser(Environment.PRODUCTION).parse_args(["personalization", "show", "--user", "nadie"])
    assert cli._personalization(_Settings(), args) == 2  # type: ignore[arg-type]
    captured = capsys.readouterr()
    assert "No existe el usuario `nadie`" in captured.err
    assert "Traceback" not in captured.err + captured.out


def test_evaluate_sin_resultado_dice_que_no_evaluo() -> None:
    assert "nothing evaluated" in commands.render_evaluation("joel", None)


@pytest.mark.parametrize("subcommand", ["show", "evaluate", "generate"])
def test_los_subcomandos_existen_y_exigen_user(subcommand: str) -> None:
    parser = cli._build_parser(Environment.PRODUCTION)

    assert parser.parse_args(["personalization", subcommand, "--user", "joel"]).user == "joel"
    with pytest.raises(SystemExit) as exit_info:
        parser.parse_args(["personalization", subcommand])
    assert exit_info.value.code == 2
