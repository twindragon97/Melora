"""El alta de un loved como actor de sistema, con el rol `melora_app` (M22b I-S4c).

`ResolutionService.resolve_queued(..., system_actor=True)` da de alta la pista sin tope diario y la audita
como `catalog.loved_sync.created/reused` con actor de sistema. Aquí NO se sustituye ninguna materializacion:
sólo se falsean el buscador, el plan puro y la preparacion del plan (que devuelve un `MaterializationPlan`
REAL, construido con `plan_materialization`). Lo que se mide es el SQL del alta.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.materialization import MaterializationPlan, plan_materialization
from melora.lastfm.loved_item_store import LovedItem
from melora.matching import service as service_module
from melora.matching.models import ResolutionState
from melora.matching.resolver import Ranking
from melora.matching.service import ResolutionService
from melora.platform.config import Settings
from melora.providers.catalog import OFFICIAL_AUDIO_VIDEO_TYPE, SongDetails
from tests.integration.test_lastfm_loved_case_and_settle import Harness, h  # noqa: F401  (fixture)
from tests.integration.test_playlist_import_runner_smoke import _candidate, _resolver


def _video_id() -> str:
    """11 caracteres `[A-Za-z0-9_-]`, la forma que exige la auditoria."""
    return "t" + uuid.uuid4().hex[:10]


def _real_plan(video_id: str, author: str) -> MaterializationPlan:
    return plan_materialization(
        SongDetails(
            video_id=video_id,
            title="Loved Song",
            author=author,
            duration_s=200,
            video_type=OFFICIAL_AUDIO_VIDEO_TYPE,
            playability_status="OK",
        )
    )


class World:
    """Estado del escenario: la app (rol `melora_app`), el resolvedor y los restos a limpiar."""

    def __init__(self, harness: Harness, app, box: dict) -> None:
        self.harness = harness
        self.app = app
        self.box = box
        self.video_ids: list[str] = []

    def prepare(self, video_id: str) -> None:
        """El buscador devuelve un candidato de confianza alta y la preparacion un plan real."""
        self.video_ids.append(video_id)
        self.box["outcome"] = Ranking(ranked=(_candidate(video_id),), filtered=())
        self.box["plan"] = _real_plan(video_id, f"Loved Artist {uuid.uuid4().hex[:8]}")

    async def case(self, user_id: uuid.UUID, title: str) -> tuple[LovedItem, uuid.UUID]:
        item = await self.harness.item(user_id, title)
        opened = await self.harness.cases.open_case(item)
        assert opened is not None and opened.created is True
        return item, opened.case_id

    async def resolve(self, case_id: uuid.UUID, *, cap: int, system_actor: bool):
        return await _resolver(self.app).resolve_queued(case_id, cap=cap, system_actor=system_actor)

    async def scalar(self, sql: str, **params):
        async with self.harness.owner.connect() as connection:
            return (await connection.execute(text(sql), params)).scalar()

    async def rows(self, sql: str, **params):
        async with self.harness.owner.connect() as connection:
            return (await connection.execute(text(sql), params)).mappings().all()

    async def track_ids(self, video_id: str) -> list[uuid.UUID]:
        rows = await self.rows("SELECT track_id FROM track_recording WHERE video_id = :v", v=video_id)
        return [row["track_id"] for row in rows]

    async def case_track(self, case_id: uuid.UUID) -> uuid.UUID | None:
        return await self.scalar("SELECT track_id FROM match_resolution WHERE id = :i", i=case_id)

    async def case_state(self, case_id: uuid.UUID) -> str:
        return await self.scalar("SELECT state FROM match_resolution WHERE id = :i", i=case_id)

    async def audit(self, video_id: str):
        return await self.rows(
            "SELECT action, actor_kind, actor_user_id, resource_type, resource_id FROM audit_event "
            "WHERE action LIKE 'catalog.%' AND change_summary::text LIKE :like ORDER BY occurred_at",
            like=f"%{video_id}%",
        )


@pytest.fixture
async def w(h: Harness, test_db_env: Settings, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    box: dict = {"outcome": None, "plan": None}

    async def fake_rank(target, provider, settings):
        return box["outcome"]

    async def fake_prepare(*args, **kwargs):
        return box["plan"]

    monkeypatch.setattr(service_module, "rank_candidates", fake_rank)
    monkeypatch.setattr(service_module, "plan_materialization", lambda details: None)
    monkeypatch.setattr(service_module, "prepare_materialization_plan", fake_prepare)

    async with h.owner.begin() as connection:
        await connection.execute(text("TRUNCATE audit_event, user_tombstone, security_journal_entry"))
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    world = World(h, app, box)
    try:
        yield world
    finally:
        async with h.owner.begin() as connection:
            await connection.execute(
                text(
                    "DELETE FROM match_candidate WHERE resolution_id IN "
                    "(SELECT id FROM match_resolution WHERE requested_by_user_id = ANY(:u))"
                ),
                {"u": h.user_ids},
            )
            await connection.execute(
                text("DELETE FROM match_resolution WHERE requested_by_user_id = ANY(:u)"), {"u": h.user_ids}
            )
            for video_id in world.video_ids:
                found = (
                    await connection.execute(
                        text("SELECT track_id FROM track_recording WHERE video_id = :v"), {"v": video_id}
                    )
                ).all()
                for row in found:
                    artist_id = (
                        await connection.execute(
                            text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": row.track_id}
                        )
                    ).scalar()
                    await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": row.track_id})
                    if artist_id is not None:
                        h.artist_ids.append(artist_id)
            # `audit_event` es append-only: la batería la vacia con TRUNCATE, como el resto de pruebas.
            await connection.execute(text("TRUNCATE audit_event, user_tombstone, security_journal_entry"))
        await app.dispose()


async def test_loved_como_sistema_da_de_alta_sin_tope_y_sin_descarga(w: World) -> None:
    user = await w.harness.user()
    _, case_id = await w.case(user, "song one")
    video_id = _video_id()
    w.prepare(video_id)

    outcome = await w.resolve(case_id, cap=0, system_actor=True)

    assert outcome.state is ResolutionState.RESOLVED_AUTO
    assert outcome.daily_cap is False
    track_ids = await w.track_ids(video_id)
    assert len(track_ids) == 1, "cap=0 no debe impedir el alta: no hay tope en el modo sistema"
    assert outcome.track_id == track_ids[0]
    assert await w.case_track(case_id) == track_ids[0]
    assert await w.case_state(case_id) == "resolved_auto"

    created = await w.audit(video_id)
    assert [row["action"] for row in created] == ["catalog.loved_sync.created"]
    assert created[0]["actor_kind"] == "system"
    assert created[0]["actor_user_id"] is None
    assert created[0]["resource_type"] == "track"
    assert created[0]["resource_id"] == str(track_ids[0])

    jobs = await w.scalar("SELECT count(*) FROM acquisition_job WHERE track_id = :t", t=track_ids[0])
    assert jobs == 0, "el alta de un loved no pide descarga"


async def test_sin_modo_sistema_el_tope_cero_impide_el_alta(w: World) -> None:
    user = await w.harness.user()
    _, case_id = await w.case(user, "song two")
    video_id = _video_id()
    w.prepare(video_id)

    outcome = await w.resolve(case_id, cap=0, system_actor=False)

    assert outcome.daily_cap is True
    assert outcome.state is ResolutionState.QUEUED
    assert await w.case_track(case_id) is None
    assert await w.case_state(case_id) == "queued"
    assert await w.track_ids(video_id) == []
    assert await w.audit(video_id) == []


async def test_mismo_video_id_de_otro_usuario_reutiliza_la_pista(w: World) -> None:
    user_a = await w.harness.user()
    user_b = await w.harness.user()
    _, case_a = await w.case(user_a, "song three")
    # Otro título: otra `source_reference`, para que no se adopte el mapeo y se llegue a materializar.
    _, case_b = await w.case(user_b, "song four")
    video_id = _video_id()
    w.prepare(video_id)

    first = await w.resolve(case_a, cap=0, system_actor=True)
    second = await w.resolve(case_b, cap=0, system_actor=True)

    assert first.state is ResolutionState.RESOLVED_AUTO
    assert second.state is ResolutionState.RESOLVED_AUTO
    track_ids = await w.track_ids(video_id)
    assert len(track_ids) == 1
    assert first.track_id == second.track_id == track_ids[0]
    assert await w.case_track(case_b) == track_ids[0]

    audit = await w.audit(video_id)
    assert [row["action"] for row in audit] == ["catalog.loved_sync.created", "catalog.loved_sync.reused"]
    assert all(row["actor_kind"] == "system" and row["actor_user_id"] is None for row in audit)
    assert await w.scalar("SELECT count(*) FROM track WHERE id = :t", t=track_ids[0]) == 1
