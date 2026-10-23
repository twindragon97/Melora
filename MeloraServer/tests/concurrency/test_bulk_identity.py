"""Scheduler Concurrency Gate, pieza G-d1: I12 (identidad de lote) e I13 (cancelar, D-237).

Las dos topologías (B = 4 procesos x 1 slot, A = 1 proceso x 4 slots). Los selectores reales
reclaman mientras el proceso de pytest hace de API: crea lotes, se une a ellos, los cancela y
retira solicitudes sueltas, todo con `asyncio.gather` y una conexión física por llamada.

`start_gate` retiene en vuelo lo que los selectores reclaman, así que ninguna pista llega a la
pool mientras se opera (una pista ya descargada no da item y haría el recuento ambiguo). Las
afirmaciones sobre el estado se hacen **antes** de soltar la puerta; después se suelta y se
comprueba que lo que debía descargarse se descarga.
"""

from __future__ import annotations

import asyncio
import random
import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.bulk_service import (
    LIKED_SOURCE_REF,
    BulkDownloadService,
    CreateBulkOutcome,
)
from melora.acquisition import store
from melora.acquisition.models import BulkSourceKind, RequesterOrigin
from melora.acquisition.service import AcquisitionService, WithdrawOutcome
from melora.acquisition.settings import AcquisitionSettings
from melora.catalog.queries import CatalogStore
from melora.platform.config import Settings
from tests.concurrency.conftest import (
    PYTEST_LOCK_TIMEOUT_MS,
    PYTEST_STATEMENT_TIMEOUT_MS,
    REPETITIONS,
    USER_PREFIX,
    SchedulerRepetition,
    query_rows,
    run_sql,
)
from tests.concurrency.selector_process import SelectorConfig

pytestmark = pytest.mark.concurrency

CREATES_PER_USER = 5
STEP_TIMEOUT_SECONDS = 40.0
LIVE_ITEM_STATES = "('active', 'needs_pick')"


# ---------------------------------------------------------------------------
# Siembra
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Seeded:
    users: list[uuid.UUID]
    tracks: list[uuid.UUID]
    variant_keys: list[str]


def _seed(run: SchedulerRepetition, *, users: int, tracks: int) -> Seeded:
    """`users` usuarios que dan Me gusta a las mismas `tracks` pistas, con identidad confirmada
    y fuera de la pool (la liked de cada usuario es la lista del lote)."""
    artist_id = uuid.uuid4()
    user_ids = [uuid.uuid4() for _ in range(users)]
    track_ids = [uuid.uuid4() for _ in range(tracks)]
    variant_keys = [f"cc-bulk-{index}" for index in range(tracks)]
    statements: list[tuple[str, dict | None]] = [
        (
            "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
            "VALUES (:id, 'Artist', 'artist', 1, now())",
            {"id": artist_id},
        )
    ]
    for index, user_id in enumerate(user_ids):
        statements.append(
            (
                "INSERT INTO app_user (id, username, email, display_name, password_hash, "
                "role, status, created_at, updated_at) VALUES (:id, :username, :email, "
                "'Concurrency', "
                "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                "'listener', 'active', now(), now())",
                {
                    "id": user_id,
                    "username": f"{USER_PREFIX}bulk-user-{index}",
                    "email": f"{USER_PREFIX}bulk-user-{index}@example.test",
                },
            )
        )
    for track_id, variant_key in zip(track_ids, variant_keys, strict=True):
        statements += [
            (
                "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
                "duration_ms_canonical, version_type, explicitness, version_label, "
                "is_official_audio, variant_key, normalizer_version, created_at) "
                "VALUES (:id, 'T', 't', :artist_id, 149181, 'original', 'explicit', '', "
                "true, :variant_key, 1, now())",
                {"id": track_id, "artist_id": artist_id, "variant_key": variant_key},
            ),
            (
                "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                "VALUES (:id, :track_id, :video_id, 'asserted')",
                {"id": uuid.uuid4(), "track_id": track_id, "video_id": variant_key},
            ),
        ]
        for user_id in user_ids:
            statements.append(
                (
                    "INSERT INTO track_like (user_id, track_id, liked_at) "
                    "VALUES (:user_id, :track_id, now())",
                    {"user_id": user_id, "track_id": track_id},
                )
            )
    run_sql(run.settings, statements)
    return Seeded(user_ids, track_ids, variant_keys)


# ---------------------------------------------------------------------------
# La API, desde el proceso de pytest
# ---------------------------------------------------------------------------


class Api:
    """Servicios de producción con un motor `NullPool` por llamada (una conexión física cada una,
    que es lo que hace real la carrera)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._engines: list[AsyncEngine] = []

    def _services_engine(self) -> AsyncEngine:
        engine = create_async_engine(
            self._settings.app_database_url,
            poolclass=NullPool,
            connect_args={
                "server_settings": {
                    "lock_timeout": str(PYTEST_LOCK_TIMEOUT_MS),
                    "statement_timeout": str(PYTEST_STATEMENT_TIMEOUT_MS),
                }
            },
        )
        self._engines.append(engine)
        return engine

    def _services(self) -> tuple[BulkDownloadService, AcquisitionService]:
        engine = self._services_engine()
        acquisition = AcquisitionService(engine=engine, settings=AcquisitionSettings())
        bulk = BulkDownloadService(
            engine=engine,
            acquisition=acquisition,
            catalog=CatalogStore(engine),
            search_result_daily_cap=100,
        )
        return bulk, acquisition

    async def create_liked_bulk(self, user_id: uuid.UUID):
        bulk, _ = self._services()
        return await bulk.create_bulk(
            user_id=user_id,
            session_id=None,
            source_kind=BulkSourceKind.LIKED,
            source_ref=LIKED_SOURCE_REF,
        )

    async def cancel_bulk(self, user_id: uuid.UUID, bulk_id: uuid.UUID) -> None:
        bulk, _ = self._services()
        await bulk.cancel_bulk(user_id=user_id, bulk_id=bulk_id)

    async def request_loose(self, user_id: uuid.UUID, track_id: uuid.UUID, variant_key: str):
        _, acquisition = self._services()
        return await acquisition.ensure_playable(
            track_id=track_id,
            variant_key=variant_key,
            user_id=user_id,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )

    async def attach_loose_over_batch(self, user_id: uuid.UUID, job_id: uuid.UUID) -> None:
        """Una suelta sobre una pista que el usuario ya tiene en un lote.

        `ensure_playable` no llega a `attach_requester` cuando el usuario ya es solicitante
        `active` del job (atajo de idempotencia), así que ese camino no fija
        `loose_requested_at`; esta llamada ejercita `attach_requester` tal como lo hace la prueba
        de integración de S6a, bajo la clave 5.
        """
        engine = self._services_engine()
        async with engine.begin() as connection:
            await store.lock_active_request_quota(connection, user_id=user_id)
            await store.attach_requester(
                connection,
                job_id=job_id,
                user_id=user_id,
                origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
            )

    async def withdraw(self, user_id: uuid.UUID, job_id: uuid.UUID) -> WithdrawOutcome:
        _, acquisition = self._services()
        return await acquisition.withdraw_request(job_id=job_id, user_id=user_id)

    async def active_bulk_ids(self, user_id: uuid.UUID) -> list[uuid.UUID]:
        engine = self._services_engine()
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT id FROM bulk_download_request "
                    "WHERE user_id = :user_id AND state = 'active'"
                ),
                {"user_id": user_id},
            )
            return [row.id for row in result]

    async def job_ids_by_track(self) -> dict[uuid.UUID, uuid.UUID]:
        engine = self._services_engine()
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT id, track_id FROM acquisition_job"))
            return {row.track_id: row.id for row in result}

    async def dispose(self) -> None:
        for engine in self._engines:
            await engine.dispose()


def _in_parallel(settings: Settings, work):
    """Ejecuta `work(api)` en un bucle propio y libera los motores al terminar."""

    async def runner():
        api = Api(settings)
        try:
            return await work(api)
        finally:
            await api.dispose()

    return asyncio.run(runner())


async def _jitter() -> None:
    await asyncio.sleep(random.uniform(0.0, 0.03))


# ---------------------------------------------------------------------------
# Afirmaciones sobre el estado
# ---------------------------------------------------------------------------


def _assert_batch_requesters_match_live_items(run: SchedulerRepetition) -> None:
    """I12: ningún job queda con una solicitud de lote activa de un usuario sin un item vivo
    suyo en ese job, y ningún item vivo queda sin la solicitud activa de su usuario."""
    requesters_without_item = query_rows(
        run.settings,
        "SELECT requester.job_id, requester.user_id FROM job_requester AS requester "
        "WHERE requester.state = 'active' AND requester.origin = 'download_all' "
        "AND NOT EXISTS (SELECT 1 FROM bulk_download_item AS item "
        "  JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id "
        f"  WHERE bulk.user_id = requester.user_id AND item.job_id = requester.job_id "
        f"  AND item.state IN {LIVE_ITEM_STATES})",
    )
    assert requesters_without_item == [], (
        f"I12: solicitudes de lote sin item vivo: {requesters_without_item}"
    )
    items_without_requester = query_rows(
        run.settings,
        "SELECT item.id, item.job_id, bulk.user_id FROM bulk_download_item AS item "
        "JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id "
        f"WHERE item.state IN {LIVE_ITEM_STATES} AND item.job_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM job_requester AS requester "
        "  WHERE requester.job_id = item.job_id AND requester.user_id = bulk.user_id "
        "  AND requester.state = 'active')",
    )
    assert items_without_requester == [], (
        f"I12: items vivos sin solicitud activa de su usuario: {items_without_requester}"
    )


def _assert_items_point_at_the_right_job(run: SchedulerRepetition) -> None:
    """I12: cada item con job apunta a un job de **su** pista y variante, y no hay dos items
    de la misma pista en un mismo lote."""
    wrong = query_rows(
        run.settings,
        "SELECT item.id FROM bulk_download_item AS item "
        "JOIN acquisition_job AS job ON job.id = item.job_id "
        "WHERE job.track_id IS DISTINCT FROM item.track_id "
        "OR job.variant_key IS DISTINCT FROM item.variant_key",
    )
    assert wrong == [], f"I12: items apuntando a un job de otra pista o variante: {wrong}"
    duplicated = query_rows(
        run.settings,
        "SELECT bulk_id, track_id, count(*) AS n FROM bulk_download_item "
        "WHERE track_id IS NOT NULL GROUP BY bulk_id, track_id HAVING count(*) > 1",
    )
    assert duplicated == [], f"I12: pista repetida dentro de un lote: {duplicated}"
    duplicated_requesters = query_rows(
        run.settings,
        "SELECT job_id, user_id, count(*) AS n FROM job_requester WHERE state = 'active' "
        "GROUP BY job_id, user_id HAVING count(*) > 1",
    )
    assert duplicated_requesters == [], f"I12: dos solicitudes activas: {duplicated_requesters}"


def _assert_one_job_per_track(run: SchedulerRepetition, seeded: Seeded) -> None:
    jobs = query_rows(
        run.settings,
        "SELECT track_id, count(*) AS n FROM acquisition_job GROUP BY track_id",
    )
    by_track = {row["track_id"]: row["n"] for row in jobs}
    assert by_track == {track_id: 1 for track_id in seeded.tracks}, (
        f"I12: debía haber un job por pista y hay {by_track}"
    )


def _assert_effective_rank_is_the_derivation(run: SchedulerRepetition) -> None:
    """`eff_*` de toda solicitud viva = derivación de ADR-0028 §5.2, calculada aquí aparte:
    suelta => (-1, NULL, NULL); si no, el item vivo de menor `position` (a igualdad, el lote más
    reciente y luego el de menor id) en un lote activo del propio usuario."""
    requesters = query_rows(
        run.settings,
        "SELECT id, job_id, user_id, loose_requested_at, eff_local_rank, eff_bulk_created_at, "
        "eff_bulk_id FROM job_requester WHERE state IN ('active', 'paused')",
    )
    items = query_rows(
        run.settings,
        "SELECT item.job_id, item.position, bulk.user_id, bulk.created_at, bulk.id AS bulk_id "
        "FROM bulk_download_item AS item JOIN bulk_download_request AS bulk "
        "ON bulk.id = item.bulk_id WHERE bulk.state = 'active' "
        "AND item.state IN ('deferred', 'active', 'needs_pick') AND item.job_id IS NOT NULL",
    )
    for requester in requesters:
        candidates = [
            item
            for item in items
            if item["job_id"] == requester["job_id"] and item["user_id"] == requester["user_id"]
        ]
        if requester["loose_requested_at"] is not None or not candidates:
            expected = (-1, None, None)
        else:
            head = min(
                candidates,
                key=lambda item: (item["position"], -item["created_at"].timestamp(), item["bulk_id"]),
            )
            expected = (head["position"], head["created_at"], head["bulk_id"])
        actual = (
            requester["eff_local_rank"],
            requester["eff_bulk_created_at"],
            requester["eff_bulk_id"],
        )
        assert actual == expected, (
            f"eff_* de la solicitud {requester['id']} es {actual} y la derivación da {expected}"
        )


def _start_held_selectors(run: SchedulerRepetition):
    """Selectores reales con la puerta cerrada: reclaman, pero nada termina de descargarse."""
    gate = run.new_event()
    handles, stop_event = run.start_topology(SelectorConfig(start_gate=gate))
    return gate, handles, stop_event


def _release_and_drain(run: SchedulerRepetition, gate, handles) -> None:
    gate.set()
    run.wait_until(
        "todos los jobs terminados",
        lambda: query_rows(
            run.settings,
            "SELECT count(*) = 0 AS drained FROM acquisition_job "
            "WHERE state IN ('queued', 'downloading', 'validating')",
        )[0]["drained"],
        handles,
        STEP_TIMEOUT_SECONDS,
    )


# ---------------------------------------------------------------------------
# I12
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i12_concurrent_download_all_keeps_one_item_per_track_and_one_job_each(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """I12: N creaciones simultáneas del mismo «Download all» de dos usuarios con las mismas
    pistas, mientras los selectores reclaman y el segundo usuario cancela sus lotes al azar.

    Un item por pista y lote, cada item en el job de su pista y variante, una solicitud por
    job y usuario, ningún job duplicado, y ninguna solicitud de lote sin item vivo.
    """
    run = scheduler_repetition
    run.configure(max_parallel_jobs=4, start_interval_ms=0)
    seeded = _seed(run, users=2, tracks=8)
    steady_user, cancelling_user = seeded.users
    gate, handles, stop_event = _start_held_selectors(run)
    try:

        async def work(api: Api) -> None:
            async def create_and_maybe_cancel(user_id: uuid.UUID, cancel: bool) -> None:
                await _jitter()
                result = await api.create_liked_bulk(user_id)
                assert result.outcome in (CreateBulkOutcome.CREATED, CreateBulkOutcome.JOINED)
                if cancel:
                    await _jitter()
                    await api.cancel_bulk(user_id, result.bulk.id)

            await asyncio.gather(
                *(create_and_maybe_cancel(steady_user, False) for _ in range(CREATES_PER_USER)),
                *(
                    create_and_maybe_cancel(cancelling_user, index % 2 == 0)
                    for index in range(CREATES_PER_USER)
                ),
            )
            # Lo que haya quedado vivo del segundo usuario se cancela al final: así su estado
            # final es conocido aunque el reparto de las carreras no lo sea.
            for bulk_id in await api.active_bulk_ids(cancelling_user):
                await api.cancel_bulk(cancelling_user, bulk_id)

        _in_parallel(run.settings, work)

        # Usuario estable: un lote activo, un item vivo por pista, cada uno en su job.
        bulks = query_rows(
            run.settings,
            "SELECT id, state FROM bulk_download_request WHERE user_id = :user_id",
            {"user_id": steady_user},
        )
        assert [bulk["state"] for bulk in bulks] == ["active"], f"I12: lotes {bulks}"
        items = query_rows(
            run.settings,
            "SELECT track_id, variant_key, state, job_id FROM bulk_download_item "
            "WHERE bulk_id = :bulk_id",
            {"bulk_id": bulks[0]["id"]},
        )
        assert sorted(item["track_id"] for item in items) == sorted(seeded.tracks), (
            "I12: no hay exactamente un item por pista"
        )
        assert all(item["state"] == "active" and item["job_id"] for item in items)
        _assert_items_point_at_the_right_job(run)
        _assert_one_job_per_track(run, seeded)
        requesters = query_rows(
            run.settings,
            "SELECT job_id FROM job_requester WHERE user_id = :user_id AND state = 'active' "
            "AND origin = 'download_all'",
            {"user_id": steady_user},
        )
        assert sorted(row["job_id"] for row in requesters) == sorted(
            item["job_id"] for item in items
        ), "I12: una solicitud de lote por job del usuario estable"

        # Usuario que cancela: nada vivo ni solicitado por lote, y el estable no lo notó.
        assert query_rows(
            run.settings,
            "SELECT 1 FROM bulk_download_item AS item JOIN bulk_download_request AS bulk "
            f"ON bulk.id = item.bulk_id WHERE bulk.user_id = :user_id "
            f"AND item.state IN {LIVE_ITEM_STATES}",
            {"user_id": cancelling_user},
        ) == [], "I12: el usuario que cancela conserva items vivos"
        assert query_rows(
            run.settings,
            "SELECT 1 FROM job_requester WHERE user_id = :user_id AND state = 'active'",
            {"user_id": cancelling_user},
        ) == [], "I12: el usuario que cancela conserva solicitudes activas"
        _assert_batch_requesters_match_live_items(run)
        _assert_effective_rank_is_the_derivation(run)

        _release_and_drain(run, gate, handles)
        run.assert_every_active_requester_has_scheduler_state()
        unfinished = query_rows(
            run.settings,
            "SELECT count(*) AS n FROM acquisition_job WHERE state <> 'available'",
        )[0]["n"]
        assert unfinished == 0, f"I12: {unfinished} jobs sin descargar para el usuario estable"
    finally:
        run.stop_selectors(handles, stop_event)


# ---------------------------------------------------------------------------
# I13 (D-237)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i13_cancelling_a_loose_request_leaves_the_other_users_batch_and_job_alone(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """I13 / D-237: el usuario 1 pide suelta una pista que también está en su lote, el usuario 2
    la tiene en el suyo, y el usuario 1 la cancela desde la fila (varias veces a la vez).

    Su solicitud queda cancelada y sus items en lotes, cancelados; el lote del usuario 2, su
    solicitud y el job siguen vivos, y el job acaba descargándose para él.
    """
    run = scheduler_repetition
    run.configure(max_parallel_jobs=4, start_interval_ms=0)
    seeded = _seed(run, users=2, tracks=6)
    first_user, second_user = seeded.users
    tracks = list(zip(seeded.tracks, seeded.variant_keys, strict=True))
    loose_before_bulk, loose_after_bulk = tracks[0:2], tracks[2:4]
    loose = loose_before_bulk + loose_after_bulk
    gate, handles, stop_event = _start_held_selectors(run)
    try:

        job_id_of: dict[uuid.UUID, uuid.UUID] = {}

        async def first_phase(api: Api) -> None:
            async def ask_loose(track_id: uuid.UUID, variant_key: str) -> None:
                await _jitter()
                await api.request_loose(first_user, track_id, variant_key)

            async def ask_loose_over_batch(track_id: uuid.UUID) -> None:
                await _jitter()
                await api.attach_loose_over_batch(first_user, job_id_of[track_id])

            async def create(user_id: uuid.UUID) -> None:
                await _jitter()
                await api.create_liked_bulk(user_id)

            await asyncio.gather(
                create(first_user),
                create(second_user),
                *(ask_loose(track_id, key) for track_id, key in loose_before_bulk),
            )
            # Las del segundo grupo se piden suelta cuando el lote ya las tiene.
            job_id_of.update(await api.job_ids_by_track())
            await asyncio.gather(
                *(ask_loose_over_batch(track_id) for track_id, _ in loose_after_bulk),
                create(second_user),
            )

        _in_parallel(run.settings, first_phase)
        # `attach_requester` ya recalculó: una suelta manda sobre el lote que la contiene.
        _assert_effective_rank_is_the_derivation(run)
        jobs_before = {
            row["track_id"]: row["id"]
            for row in query_rows(run.settings, "SELECT id, track_id FROM acquisition_job")
        }
        assert set(jobs_before) == set(seeded.tracks)
        loose_job_ids = [jobs_before[track_id] for track_id, _ in loose]

        async def second_phase(api: Api) -> list[WithdrawOutcome]:
            async def withdraw(job_id: uuid.UUID) -> WithdrawOutcome:
                await _jitter()
                return await api.withdraw(first_user, job_id)

            async def rejoin() -> None:
                await _jitter()
                await api.create_liked_bulk(second_user)

            outcomes = await asyncio.gather(
                *(withdraw(job_id) for job_id in loose_job_ids for _ in range(2)),
                rejoin(),
            )
            return [outcome for outcome in outcomes if isinstance(outcome, WithdrawOutcome)]

        outcomes = _in_parallel(run.settings, second_phase)
        withdrawn = sum(outcome is WithdrawOutcome.WITHDRAWN for outcome in outcomes)
        assert withdrawn == len(loose_job_ids), (
            f"I13: cada solicitud suelta se retira una vez ({withdrawn} de {len(loose_job_ids)})"
        )

        # Usuario 1: lo cancelado, cancelado; lo que sólo estaba en su lote, intacto.
        loose_job_set = set(loose_job_ids)
        first_requesters = query_rows(
            run.settings,
            "SELECT job_id, state FROM job_requester WHERE user_id = :user_id",
            {"user_id": first_user},
        )
        for row in first_requesters:
            expected = "cancelled" if row["job_id"] in loose_job_set else "active"
            assert row["state"] == expected, (
                f"I13: solicitud del usuario 1 en {row['job_id']} es {row['state']}"
            )
        first_items = query_rows(
            run.settings,
            "SELECT item.job_id, item.state FROM bulk_download_item AS item "
            "JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id "
            "WHERE bulk.user_id = :user_id",
            {"user_id": first_user},
        )
        assert len(first_items) == len(tracks)
        for row in first_items:
            expected = "cancelled" if row["job_id"] in loose_job_set else "active"
            assert row["state"] == expected, (
                f"I13: item del usuario 1 en {row['job_id']} es {row['state']}"
            )

        # Usuario 2: su lote, sus items y sus solicitudes no se enteraron.
        second_bulks = query_rows(
            run.settings,
            "SELECT id, state FROM bulk_download_request WHERE user_id = :user_id",
            {"user_id": second_user},
        )
        assert [bulk["state"] for bulk in second_bulks] == ["active"]
        second_items = query_rows(
            run.settings,
            "SELECT track_id, job_id, state FROM bulk_download_item WHERE bulk_id = :bulk_id",
            {"bulk_id": second_bulks[0]["id"]},
        )
        assert {item["track_id"]: item["job_id"] for item in second_items} == jobs_before
        assert {item["state"] for item in second_items} == {"active"}, (
            "I13: el lote del usuario 2 perdió items al cancelar el usuario 1"
        )
        second_requesters = query_rows(
            run.settings,
            "SELECT job_id, state, origin FROM job_requester WHERE user_id = :user_id",
            {"user_id": second_user},
        )
        assert sorted(row["job_id"] for row in second_requesters) == sorted(jobs_before.values())
        assert {(row["state"], row["origin"]) for row in second_requesters} == {
            ("active", "download_all")
        }

        # El job sigue vivo, sin marca de cancelación, y es el mismo.
        jobs_now = query_rows(
            run.settings,
            "SELECT id, track_id, state, cancel_requested FROM acquisition_job",
        )
        assert {row["track_id"]: row["id"] for row in jobs_now} == jobs_before
        for row in jobs_now:
            assert row["state"] in ("queued", "downloading"), f"I13: job en {row['state']}"
            assert not row["cancel_requested"], "I13: el job quedó marcado para cancelarse"
        _assert_batch_requesters_match_live_items(run)
        _assert_items_point_at_the_right_job(run)
        _assert_effective_rank_is_the_derivation(run)

        # Y acaba descargándose para el usuario 2.
        _release_and_drain(run, gate, handles)
        assert query_rows(
            run.settings,
            "SELECT 1 FROM acquisition_job WHERE state <> 'available'",
        ) == [], "I13: un job compartido no llegó a descargarse"
        with_asset = query_rows(
            run.settings,
            "SELECT track_id FROM track_asset WHERE track_id = ANY(:tracks)",
            {"tracks": seeded.tracks},
        )
        assert {row["track_id"] for row in with_asset} == set(seeded.tracks)
        run.assert_every_active_requester_has_scheduler_state()
    finally:
        run.stop_selectors(handles, stop_event)
