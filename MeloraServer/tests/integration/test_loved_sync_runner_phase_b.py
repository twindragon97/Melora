"""Fase B del `LovedSyncRunner` contra PostgreSQL real con el rol app.

El propietario siembra; stores, resolvedor, servicio de resolucion, cupo de YouTube Music, escritor de likes
y runner corren con el motor de `melora_app`. Solo se falsean la busqueda en YouTube Music (`rank_candidates`)
y la preparacion del plan (que devuelve un `MaterializationPlan` REAL), como en `test_loved_system_materialize.py`.
Cada escenario es una llamada a `run_phase_b`.

Que `resolve_queued(cap=0)` sin `system_actor` no materialice ya lo cubre
`test_loved_system_materialize.py::test_sin_modo_sistema_el_tope_cero_impide_el_alta`; no se repite aqui.

Que el sello de demanda caduca se prueba a nivel de store en `test_ytm_budget_classes.py`
(`test_mix_spends_the_sub_bucket_once_the_bulk_stamp_has_expired` y
`test_mix_is_granted_once_the_incremental_stamp_has_expired`); tampoco se repite aqui.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.materialization import plan_materialization
from melora.data.migrate import apply_migrations
from melora.lastfm.loved_case_store import LovedCaseStore
from melora.lastfm.loved_free_stages import LovedFreeStages
from melora.lastfm.loved_item_store import LovedItem, LovedItemStore
from melora.lastfm.loved_like_writer import LovedLikeWriter
from melora.lastfm.loved_resolver import LovedResolver
from melora.lastfm.loved_sync_runner import LovedSyncRunner, LovedSyncRunnerSettings, LovedTurnResult
from melora.personalization.duration_access import DurationProviders
from melora.matching import service as service_module
from melora.matching.models import Band
from melora.matching.resolver import Ranking
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.graph_provider_access import GRAPH_PROVIDERS
from melora.personalization.ytm_budget_store import PostgresYtmBudgetStore, ResolutionClass
from melora.platform.config import Settings
from melora.providers.catalog import OFFICIAL_AUDIO_VIDEO_TYPE, SongDetails
from tests.integration.test_playlist_import_runner_smoke import _candidate, _resolver
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

LOVED_AT = datetime(2024, 3, 1, 12, 0, tzinfo=timezone.utc)
ARTIST_KEY = "artist"

_RESTORE_BUDGET = (
    "UPDATE ytm_background_budget SET tokens = 15, loved_tokens = 5, breaker_open_until = NULL, "
    "rate_limited_streak = 0, refilled_at = now() - interval '1 minute', "
    "loved_refilled_at = now() - interval '1 minute', "
    "loved_incremental_demand_until = NULL, loved_bulk_demand_until = NULL WHERE id = 1"
)
# Sin fichas en ninguno de los dos cubos y con el espaciado ya cumplido: la reserva se deniega por cupo.
_EXHAUST_BUDGET = (
    "UPDATE ytm_background_budget SET tokens = 0, loved_tokens = 0, breaker_open_until = NULL, "
    "refilled_at = now() - interval '10 seconds', loved_refilled_at = now() WHERE id = 1"
)


async def _all_providers() -> DurationProviders:
    return DurationProviders(readable=GRAPH_PROVIDERS, fetchable=GRAPH_PROVIDERS)


class RaisingResolver:
    """Un resolvedor que lanza: lo que atrapa la red."""

    async def resolve(self, item: LovedItem, *, now: datetime, jitter: float):
        raise RuntimeError("fallo del resolvedor")


class Harness:
    def __init__(self, owner, app, box: dict) -> None:
        self.owner = owner
        self.app = app
        self.box = box
        self.notified: list[uuid.UUID] = []
        self.item_store = LovedItemStore(app)
        memory_store = PostgresCandidateMemoryStore(app)
        self.resolver = LovedResolver(
            item_store=self.item_store,
            free_stages=LovedFreeStages(app, memory_store),
            case_store=LovedCaseStore(app),
            memory_store=memory_store,
            budget_store=PostgresYtmBudgetStore(app),
            resolution_service=_resolver(app),
            artwork_store=None,
            resolve_timeout_seconds=30,
            duration_providers=_all_providers,
        )
        self.user_ids: list[uuid.UUID] = []
        self.video_ids: list[str] = []

    def runner(self, resolver=None) -> LovedSyncRunner:
        async def no_sleep(seconds: float) -> None:
            return None

        return LovedSyncRunner(
            item_store=self.item_store,
            like_writer=LovedLikeWriter(self.app),
            notify=self._notify,
            settings=LovedSyncRunnerSettings(),
            resolver=resolver or self.resolver,
            sleep=no_sleep,
        )

    async def _notify(self, user_id: uuid.UUID) -> None:
        self.notified.append(user_id)

    async def db_now(self) -> datetime:
        async with self.owner.connect() as connection:
            return await connection.scalar(text("SELECT now()"))

    async def phase_b(self, resolver=None) -> LovedTurnResult:
        result = LovedTurnResult()
        await self.runner(resolver).run_phase_b(result, self.db_now)
        return result

    def search_finds(self, band: Band | None) -> str | None:
        """Prepara la busqueda: un candidato de la banda dada, o ninguno. Devuelve el `video_id`."""
        if band is None:
            self.box["outcome"] = Ranking(ranked=(), filtered=())
            return None
        video_id = "t" + uuid.uuid4().hex[:10]
        self.video_ids.append(video_id)
        self.box["outcome"] = Ranking(ranked=(replace(_candidate(video_id), band=band),), filtered=())
        self.box["plan"] = plan_materialization(
            SongDetails(
                video_id=video_id,
                title="Loved Song",
                author=f"Loved Artist {uuid.uuid4().hex[:8]}",
                duration_s=200,
                video_type=OFFICIAL_AUDIO_VIDEO_TYPE,
                playability_status="OK",
            )
        )
        return video_id

    async def loved(self) -> tuple[uuid.UUID, str]:
        """Un usuario con su senal de loved y un item pendiente sin duracion que esperar."""
        user_id = uuid.uuid4()
        tag = user_id.hex[:10]
        title = f"song-{uuid.uuid4().hex[:12]}"
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                    "created_at, updated_at, subject_digest, digest_key_version) VALUES (:id, :n, :e, 'PhaseB', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                ),
                {"id": user_id, "n": f"lpb-{tag}", "e": f"lpb-{tag}@example.test"},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, 'linked')"
                ),
                {"u": user_id, "n": f"Lpb{tag}", "k": f"lpb{tag}", "c": b"\x01sk"},
            )
            await connection.execute(
                text("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)"), {"u": user_id}
            )
            await connection.execute(
                text(
                    "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, "
                    "artist_name, title, event_at, seen_pass, normalizer_version) "
                    "VALUES (:u, 'loved', '', :a, :t, 'Artist Name', :t, :at, 0, 1)"
                ),
                {"u": user_id, "a": ARTIST_KEY, "t": title, "at": LOVED_AT},
            )
            # Espera de duracion ya agotada (24 h): el resolvedor sigue sin duracion en vez de esperar.
            await connection.execute(
                text(
                    "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, "
                    "normalizer_version, resolution_class, resolution_state, loved_at, awaiting_duration_since) "
                    "VALUES (:u, :a, :t, 'Artist Name', :t, 1, 'loved_bulk', 'pending_resolution', :at, "
                    "now() - interval '25 hours')"
                ),
                {"u": user_id, "a": ARTIST_KEY, "t": title, "at": LOVED_AT},
            )
        self.user_ids.append(user_id)
        return user_id, title

    async def rows(self, sql: str, **params) -> list[dict]:
        async with self.owner.connect() as connection:
            result = await connection.execute(text(sql), params)
            return [dict(row) for row in result.mappings()]

    async def item_row(self, user_id: uuid.UUID, title: str) -> dict:
        found = await self.rows(
            "SELECT * FROM lastfm_loved_item WHERE user_id = :u AND title_key = :t", u=user_id, t=title
        )
        return found[0]

    async def likes(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM track_like WHERE user_id = :u", u=user_id)

    async def queue(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM lastfm_love_queue WHERE user_id = :u", u=user_id)

    async def cases(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM match_resolution WHERE requested_by_user_id = :u", u=user_id)

    async def has_reservable(self) -> bool:
        return await self.item_store.has_reservable(ResolutionClass.LOVED_BULK)

    async def exec_owner(self, sql: str) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(text(sql))


@pytest.fixture
async def h(test_db_env: Settings, monkeypatch: pytest.MonkeyPatch):
    await apply_migrations()
    box: dict = {"outcome": None, "plan": None}

    async def fake_rank(target, provider, settings):
        return box["outcome"]

    async def fake_prepare(*args, **kwargs):
        return box["plan"]

    monkeypatch.setattr(service_module, "rank_candidates", fake_rank)
    monkeypatch.setattr(service_module, "plan_materialization", lambda details: None)
    monkeypatch.setattr(service_module, "prepare_materialization_plan", fake_prepare)

    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    async with owner.begin() as connection:
        await connection.execute(text("TRUNCATE lastfm_loved_item, lastfm_loved_sync, audit_event, user_tombstone, security_journal_entry"))
        await connection.execute(
            text(
                "INSERT INTO ytm_background_budget (id, tokens, refilled_at) "
                "VALUES (1, 15, now() - interval '1 minute') ON CONFLICT (id) DO NOTHING"
            )
        )
        await connection.execute(text(_RESTORE_BUDGET))
        # Restos de una corrida abortada ocuparian la referencia (no lleva usuario).
        await connection.execute(
            text("DELETE FROM match_resolution WHERE source_reference LIKE 'lastfm:loved:v1:artist:song-%'")
        )
    harness = Harness(owner, app, box)
    try:
        yield harness
    finally:
        async with owner.begin() as connection:
            await connection.execute(
                text(
                    "DELETE FROM match_candidate WHERE resolution_id IN "
                    "(SELECT id FROM match_resolution WHERE requested_by_user_id = ANY(:u))"
                ),
                {"u": harness.user_ids},
            )
            await connection.execute(
                text("DELETE FROM match_resolution WHERE requested_by_user_id = ANY(:u)"), {"u": harness.user_ids}
            )
            await connection.execute(
                text("DELETE FROM app_user WHERE id = ANY(:u)"), {"u": harness.user_ids}
            )
            for video_id in harness.video_ids:
                found = (
                    await connection.execute(
                        text("SELECT t.id, t.primary_artist_id FROM track t JOIN track_recording r "
                             "ON r.track_id = t.id WHERE r.video_id = :v"),
                        {"v": video_id},
                    )
                ).all()
                for row in found:
                    await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": row.id})
                    await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": row.primary_artist_id})
            await connection.execute(text("TRUNCATE audit_event, user_tombstone, security_journal_entry"))
            await connection.execute(text(_RESTORE_BUDGET))
        await owner.dispose()
        await app.dispose()


# 1. Confianza alta -----------------------------------------------------------------------------------


async def test_confianza_alta_resuelve_materializa_sin_descarga_y_da_el_like_en_el_mismo_turno(h: Harness) -> None:
    user, title = await h.loved()
    video_id = h.search_finds(Band.HIGH)

    result = await h.phase_b()

    assert result.errors == 0
    row = await h.item_row(user, title)
    assert row["resolution_state"] == "resolved"
    track_ids = [
        r["track_id"] for r in await h.rows("SELECT track_id FROM track_recording WHERE video_id = :v", v=video_id)
    ]
    assert len(track_ids) == 1
    assert row["track_id"] == track_ids[0]
    jobs = await h.rows("SELECT count(*) AS n FROM acquisition_job WHERE track_id = :t", t=track_ids[0])
    assert jobs[0]["n"] == 0, "el alta de un loved no pide descarga"
    # El like se da en el mismo turno, con la fecha del love y sin pasar por la cola.
    assert [(r["track_id"], r["liked_at"]) for r in await h.likes(user)] == [(track_ids[0], LOVED_AT)]
    assert row["like_outcome"] == "imported"
    assert await h.queue(user) == []
    assert result.resolved == 1
    assert result.likes_imported == 1
    assert h.notified.count(user) == 1


# 2. Confianza media ----------------------------------------------------------------------------------


async def test_confianza_media_deja_needs_pick_con_su_expediente_needs_choice(h: Harness) -> None:
    user, title = await h.loved()
    h.search_finds(Band.MEDIUM)

    result = await h.phase_b()

    row = await h.item_row(user, title)
    assert row["resolution_state"] == "needs_pick"
    cases = await h.cases(user)
    assert [c["state"] for c in cases] == ["needs_choice"]
    assert row["resolution_id"] == cases[0]["id"]
    assert result.needs_pick == 1
    assert await h.likes(user) == []
    assert h.notified.count(user) == 1


# 3. Sin candidatos -----------------------------------------------------------------------------------


async def test_sin_candidatos_deja_no_match(h: Harness) -> None:
    user, title = await h.loved()
    h.search_finds(None)

    result = await h.phase_b()

    assert (await h.item_row(user, title))["resolution_state"] == "no_match"
    assert result.no_match == 1
    assert await h.likes(user) == []


# 4. Red ante un resolvedor que lanza -------------------------------------------------------------------------------------------


async def test_resolvedor_que_lanza_asienta_transient_y_deja_de_ser_reservable(h: Harness) -> None:
    user, title = await h.loved()
    assert await h.has_reservable() is True

    result = await h.phase_b(RaisingResolver())

    row = await h.item_row(user, title)
    assert row["resolution_state"] == "pending_resolution"
    assert row["transient_failures"] == 1
    assert row["not_before"] is not None
    assert result.errors == 1
    assert result.transient == 1
    assert await h.has_reservable() is False


# 5. Cupo agotado -------------------------------------------------------------------------------------


async def test_cupo_agotado_deja_el_item_pendiente_sin_contar_intento(h: Harness) -> None:
    user, title = await h.loved()
    h.search_finds(Band.HIGH)
    await h.exec_owner(_EXHAUST_BUDGET)

    result = await h.phase_b()

    row = await h.item_row(user, title)
    assert row["resolution_state"] == "pending_resolution"
    assert row["transient_failures"] == 0
    assert row["not_before"] is None
    assert result.no_budget == 1
    assert result.errors == 0
    assert await h.cases(user) == []
    assert await h.has_reservable() is True
