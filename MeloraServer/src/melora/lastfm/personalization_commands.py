"""Órdenes `melora personalization show` y `evaluate` (M23a S15, spec m23a-signals §10, DM-4).

Corren con el rol propietario, como `create-user`: la caché compartida de Last.fm no da `GRANT` a
`melora_app` y `melora_worker` no puede leer `app_user.username`, así que sólo el propietario sirve para
ambas cosas. Por eso se lanzan en el contenedor `api`, que es el que recibe esa contraseña.

La salida lleva recuentos, estados y fechas, **nunca** un nombre: ni artistas, pistas ni etiquetas, ni el
usuario de Last.fm. Ninguna consulta de este módulo selecciona esas columnas, y es lo que comprueban las
pruebas. `show` no escribe nada; `evaluate` no llama a Last.fm.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.readiness_policy import ReadinessResult
from melora.lastfm.readiness_store import PostgresReadinessEvaluator

NOT_LINKED = "not_linked"

_SELECT_USER = text("SELECT id FROM app_user WHERE lower(username) = lower(:username)")
_SELECT_LINK_STATUS = text("SELECT status FROM lastfm_link WHERE user_id = :user_id")
_SELECT_SETTING = text("SELECT use_listening_history FROM personalization_settings WHERE user_id = :user_id")
_SELECT_READINESS = text(
    "SELECT engine_state, published_state, reason_code, coverage, dimensions, evaluated_at, "
    "initial_sweep_done_at FROM personalization_readiness WHERE user_id = :user_id"
)
_SELECT_SIGNAL_COUNTS = text(
    "SELECT kind, period, count(*) AS total FROM personalization_signal WHERE user_id = :user_id "
    "GROUP BY kind, period ORDER BY kind, period"
)
_SELECT_SYNC = text(
    "SELECT signal, last_outcome, last_success_at, failing_since, observed_total FROM lastfm_signal_sync "
    "WHERE user_id = :user_id ORDER BY signal"
)


@dataclass(frozen=True, slots=True)
class SyncLine:
    signal: str
    last_outcome: str | None
    last_success_at: datetime | None
    failing_since: datetime | None


@dataclass(frozen=True, slots=True)
class PersonalizationReport:
    login: str
    link_status: str
    use_listening_history: bool
    readiness: dict[str, Any] | None
    signal_counts: list[tuple[str, str, int]]
    recent_total: int | None
    sync: list[SyncLine]
    seeds: tuple[int, int, int]
    now: datetime


async def find_user_id(engine: AsyncEngine, login: str) -> UUID | None:
    async with engine.connect() as connection:
        return (await connection.execute(_SELECT_USER, {"username": login})).scalar_one_or_none()


async def load_report(
    engine: AsyncEngine, evaluator: PostgresReadinessEvaluator, user_id: UUID, login: str, now: datetime
) -> PersonalizationReport:
    params = {"user_id": user_id}
    async with engine.connect() as connection:
        link_status = (await connection.execute(_SELECT_LINK_STATUS, params)).scalar_one_or_none()
        use_history = (await connection.execute(_SELECT_SETTING, params)).scalar_one_or_none()
        readiness = (await connection.execute(_SELECT_READINESS, params)).mappings().first()
        counts = [
            (row["kind"], row["period"], row["total"])
            for row in (await connection.execute(_SELECT_SIGNAL_COUNTS, params)).mappings()
        ]
        sync_rows = (await connection.execute(_SELECT_SYNC, params)).mappings().all()
    seeds = await evaluator.seed_counts(user_id)
    return PersonalizationReport(
        login=login,
        link_status=link_status or NOT_LINKED,
        use_listening_history=True if use_history is None else use_history,
        readiness=None if readiness is None else dict(readiness),
        signal_counts=counts,
        recent_total=next((row["observed_total"] for row in sync_rows if row["signal"] == "recent"), None),
        sync=[
            SyncLine(row["signal"], row["last_outcome"], row["last_success_at"], row["failing_since"])
            for row in sync_rows
        ],
        seeds=seeds,
        now=now,
    )


def _stamp(moment: datetime | None) -> str:
    return "never" if moment is None else moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def _age(moment: datetime, now: datetime) -> str:
    minutes = max(0, int((now - moment).total_seconds() // 60))
    return f"{minutes} min ago"


def _dimensions(raw: Any) -> tuple[dict[str, Any], list[str]]:
    document = json.loads(raw) if isinstance(raw, str) else (raw or {})
    return document.get("dimensions", {}), list(document.get("failed_prerequisites", []))


def render_report(report: PersonalizationReport) -> str:
    lines = [
        f"user: {report.login}  link: {report.link_status}  "
        f"use_listening_history: {str(report.use_listening_history).lower()}"
    ]
    readiness = report.readiness
    if readiness is None:
        lines.append("engine: none  (sin fila de readiness: aún no se ha evaluado)")
    else:
        coverage = "none" if readiness["coverage"] is None else f"{float(readiness['coverage']):.1f}"
        lines.append(
            f"engine: {readiness['engine_state']}  published: {readiness['published_state']} / "
            f"{readiness['reason_code']}  coverage: {coverage}  evaluated: {_stamp(readiness['evaluated_at'])}  "
            f"initial_sweep: {'done' if readiness['initial_sweep_done_at'] else 'pending'}"
        )
        dimensions, failed = _dimensions(readiness["dimensions"])
        rendered = "  ".join(
            f"{name} {item['observed']:g}/{item['target']:g} (score {item['score']:.2f}, weight {item['weight']:g})"
            for name, item in dimensions.items()
        )
        prerequisites = ", ".join(failed) if failed else "ok"
        lines.append(f"dimensions:  {rendered or 'none'}  prerequisites: {prerequisites}")
    by_kind: dict[str, list[str]] = {}
    for kind, period, total in report.signal_counts:
        by_kind.setdefault(kind, []).append(f"{period} {total}" if period else str(total))
    signals = " · ".join(f"{kind} {' / '.join(parts)}" for kind, parts in by_kind.items()) or "none"
    recent_total = "" if report.recent_total is None else f" · recent total {report.recent_total}"
    lines.append(f"signals:     {signals}{recent_total}")
    for item in report.sync:
        outcome = item.last_outcome or "never_run"
        when = "" if item.last_success_at is None else f" last_success {_age(item.last_success_at, report.now)}"
        failing = "" if item.failing_since is None else f" failing_since {_stamp(item.failing_since)}"
        lines.append(f"sync:        {item.signal} {outcome}{when}{failing}")
    if not report.sync:
        lines.append("sync:        none")
    selected, with_similars, with_tags = report.seeds
    lines.append(f"seeds:       {selected} selected, {with_similars} with >=5 similar, {with_tags} with >=3 tags")
    return "\n".join(lines)


def render_evaluation(login: str, result: ReadinessResult | None) -> str:
    if result is None:
        return f"user: {login}  nothing evaluated: link is not `linked` or there is no readiness row"
    coverage = "none" if result.coverage is None else f"{float(result.coverage):.1f}"
    return (
        f"user: {login}  evaluated: engine {result.engine_state}  published {result.published_state} / "
        f"{result.reason_code}  coverage: {coverage}"
    )
