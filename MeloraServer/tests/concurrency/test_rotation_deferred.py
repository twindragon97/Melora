"""Scheduler Concurrency Gate, pieza G-d2: I14 (rotaciones concurrentes) e I15 (diferidas con
cuota de prueba).

Las dos topologías (B = 4 procesos x 1 slot, A = 1 proceso x 4 slots). Los selectores reales
reclaman con la puerta cerrada (`start_gate`): lo reclamado queda en vuelo y fuera de `Q`, y nada
más se reclama, así que `Q` es estable mientras el proceso de pytest, que hace de API, rota
con `asyncio.gather` y una conexión física por llamada.

I14 afirma, sobre el estado y con una derivación escrita aparte de la de producción:
`eff_*` = ADR-0028 §5.2 en todas las filas, orden total, multiconjunto de `position` de `Q`
conservado (y el orden de `Q` sigue siendo una rotación cíclica del inicial), items fuera de `Q`
intactos, `revision` +1 por rotación efectiva (sin huecos) y rotar el primero de `Q` sin cambiar
`revision` ni `user_download_version`.

I15 fija una cuota de prueba por ajuste (no hay cuota en producción, D-231), rota el lote mientras
espera y después drena con `BulkDrainer.run_turn()` **sin llamar nunca a `wake()`**: sólo cuenta el
sondeo, que es el disparador por evento desactivado.
"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.bulk_drainer import BulkDrainer, BulkDrainSettings
from melora.acquisition.bulk_service import LIKED_SOURCE_REF, BulkDownloadService
from melora.acquisition.models import BulkSourceKind
from melora.acquisition.queue_rotation import (
    NotQueuedError,
    QueueRotationService,
    RotationResult,
)
from melora.acquisition.service import AcquisitionService
from melora.acquisition.settings import AcquisitionSettings
from melora.catalog.queries import CatalogStore
from melora.data.versioned_read import read_download_version
from melora.identity.permission_store import PermissionStore
from tests.concurrency.conftest import (
    PYTEST_LOCK_TIMEOUT_MS,
    PYTEST_STATEMENT_TIMEOUT_MS,
    REPETITIONS,
    SchedulerRepetition,
    assert_effective_rank_is_the_derivation,
    query_rows,
    run_sql,
)
from tests.concurrency.test_bulk_identity import (
    Api,
    Seeded,
    _jitter,
    _release_and_drain,
    _seed,
    _start_held_selectors,
)

pytestmark = pytest.mark.concurrency

STEP_TIMEOUT_SECONDS = 40.0
DRAIN_DEADLINE_SECONDS = 45.0
#: Menor que las diferidas (10): la ventana SQL de `list_due_deferred_items` decide qué se intenta.
DRAIN_BATCH = 3
I14_TRACKS = 10
I14_PLAYLIST_TRACKS = 7
TAPS_PER_BULK = 10
I15_TRACKS = 12
I15_QUOTA = 2
CLAIMED_SLOTS = 4


# ---------------------------------------------------------------------------
# La API, desde el proceso de pytest
# ---------------------------------------------------------------------------


class RotationApi(Api):
    """`Api` de G-d1 más la rotación, con cuota de prueba opcional."""

    def __init__(self, settings, quota: int | None = None) -> None:
        super().__init__(settings)
        self._quota = quota

    def _services(self):
        # Mismo montaje que `Api._services`, con la cuota de prueba en `AcquisitionSettings`.
        engine = self._services_engine()
        acquisition = AcquisitionService(
            engine=engine, settings=AcquisitionSettings(max_active_requests_per_user=self._quota)
        )
        bulk = BulkDownloadService(
            engine=engine,
            acquisition=acquisition,
            catalog=CatalogStore(engine),
            search_result_daily_cap=100,
        )
        return bulk, acquisition

    async def create_bulk(self, user_id: uuid.UUID, kind: BulkSourceKind, source_ref: str):
        bulk, _ = self._services()
        created = await bulk.create_bulk(
            user_id=user_id, session_id=None, source_kind=kind, source_ref=source_ref
        )
        assert created.bulk is not None
        return created.bulk.id

    async def rotate_bulk_item(
        self, user_id: uuid.UUID, bulk_id: uuid.UUID, track_id: uuid.UUID
    ) -> RotationResult | None:
        service = QueueRotationService(engine=self._services_engine())
        try:
            return await service.rotate_bulk_item(
                user_id=user_id, bulk_id=bulk_id, track_id=track_id
            )
        except NotQueuedError:
            return None

    async def rotate_download_row(
        self, user_id: uuid.UUID, job_id: uuid.UUID
    ) -> RotationResult | None:
        service = QueueRotationService(engine=self._services_engine())
        try:
            return await service.rotate_download_row(user_id=user_id, job_id=job_id)
        except NotQueuedError:
            return None

    async def download_version(self, user_id: uuid.UUID) -> int:
        engine = self._services_engine()
        async with engine.connect() as connection:
            return await read_download_version(connection, user_id=user_id)


# ---------------------------------------------------------------------------
# Lectura del estado (derivaciones escritas aparte de las de producción)
# ---------------------------------------------------------------------------

_ITEMS_SQL = (
    "SELECT item.id, item.bulk_id, item.position, item.state, item.track_id, item.job_id, "
    "bulk.user_id, "
    "((item.state = 'active' AND job.state = 'queued' AND requester.state = 'active') "
    " OR (item.state = 'deferred' "
    "     AND item.deferred_reason NOT IN ('identity', 'materialization'))) AS in_queue "
    "FROM bulk_download_item AS item "
    "JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id "
    "LEFT JOIN acquisition_job AS job ON job.id = item.job_id "
    "LEFT JOIN job_requester AS requester ON requester.job_id = item.job_id "
    "  AND requester.user_id = bulk.user_id AND requester.state IN ('active', 'paused') "
    "WHERE bulk.state = 'active'"
)


def _read_items(run: SchedulerRepetition) -> list[dict]:
    return query_rows(run.settings, _ITEMS_SQL)


def _read_revisions(run: SchedulerRepetition) -> dict[uuid.UUID, int]:
    rows = query_rows(run.settings, "SELECT id, revision FROM bulk_download_request")
    return {row["id"]: row["revision"] for row in rows}


def _order(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda row: (row["position"], row["id"]))


def _assert_rotation_invariants(before: list[dict], after: list[dict]) -> None:
    """Sobre cada lote: `Q` no cambia de miembros, conserva su multiconjunto de `position`, su
    orden es una rotación cíclica del anterior y todo lo que está fuera de `Q` queda igual."""
    after_by_id = {row["id"]: row for row in after}
    assert set(after_by_id) == {row["id"] for row in before}, "I14: cambió el conjunto de items"
    for bulk_id in {row["bulk_id"] for row in before}:
        bulk_before = [row for row in before if row["bulk_id"] == bulk_id]
        queue_before = _order([row for row in bulk_before if row["in_queue"]])
        queue_ids = [row["id"] for row in queue_before]
        queue_after = _order([after_by_id[item_id] for item_id in queue_ids])
        assert all(row["in_queue"] for row in queue_after), "I14: un item salió de Q"

        assert sorted(row["position"] for row in queue_after) == sorted(
            row["position"] for row in queue_before
        ), f"I14: el multiconjunto de position de Q cambió en el lote {bulk_id}"

        after_ids = [row["id"] for row in queue_after]
        if queue_ids:
            start = queue_ids.index(after_ids[0])
            assert queue_ids[start:] + queue_ids[:start] == after_ids, (
                f"I14: Q no es una rotación cíclica de la anterior en el lote {bulk_id}"
            )
        for row in bulk_before:
            if not row["in_queue"]:
                assert after_by_id[row["id"]]["position"] == row["position"], (
                    f"I14: un item fuera de Q cambió de position: {row['id']}"
                )
                assert after_by_id[row["id"]]["state"] == row["state"]
        positions = [after_by_id[row["id"]]["position"] for row in bulk_before]
        assert len(set(positions)) == len(positions), f"I14: position repetida en {bulk_id}"


def _assert_effective_order_is_total(run: SchedulerRepetition) -> None:
    """Dos solicitudes vivas de un mismo usuario con lote nunca comparten el rango efectivo
    completo `(eff_local_rank, eff_bulk_created_at, eff_bulk_id)`: el orden no tiene empates."""
    ties = query_rows(
        run.settings,
        "SELECT user_id, eff_local_rank, eff_bulk_created_at, eff_bulk_id, count(*) AS n "
        "FROM job_requester WHERE state IN ('active', 'paused') AND eff_bulk_id IS NOT NULL "
        "GROUP BY user_id, eff_local_rank, eff_bulk_created_at, eff_bulk_id HAVING count(*) > 1",
    )
    assert ties == [], f"I14: el orden efectivo tiene empates: {ties}"


# ---------------------------------------------------------------------------
# I14
# ---------------------------------------------------------------------------


def _seed_two_overlapping_bulks(
    run: SchedulerRepetition, rng: random.Random
) -> tuple[Seeded, dict[uuid.UUID, uuid.UUID]]:
    """Dos usuarios, cada uno con sus Me gusta (todas las pistas) y una lista con un subconjunto
    barajado: dos lotes solapados por usuario, con órdenes distintos. Devuelve la lista de cada
    usuario."""
    seeded = _seed(run, users=2, tracks=I14_TRACKS)
    playlists: dict[uuid.UUID, uuid.UUID] = {}
    statements: list[tuple[str, dict | None]] = []
    for user_id in seeded.users:
        playlist_id = uuid.uuid4()
        playlists[user_id] = playlist_id
        statements.append(
            (
                "INSERT INTO playlist (id, user_id, name) VALUES (:id, :user_id, 'P')",
                {"id": playlist_id, "user_id": user_id},
            )
        )
        for position, track_id in enumerate(rng.sample(seeded.tracks, I14_PLAYLIST_TRACKS)):
            statements.append(
                (
                    "INSERT INTO playlist_item (id, playlist_id, track_id, position) "
                    "VALUES (:id, :playlist_id, :track_id, :position)",
                    {
                        "id": uuid.uuid4(),
                        "playlist_id": playlist_id,
                        "track_id": track_id,
                        "position": position,
                    },
                )
            )
    run_sql(run.settings, statements)
    return seeded, playlists


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i14_concurrent_rotations_on_overlapping_bulks_keep_the_queue_consistent(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """I14: rotaciones concurrentes sobre dos lotes solapados de cada uno de dos usuarios.

    Fase A (sólo por item del lote): contabilidad exacta de `revision`. Fase B (mezcla con la
    rotación por fila de descargas): las mismas invariantes de estado. Al final, rotar el
    primero de `Q` (en concurrencia) no mueve `revision` ni `user_download_version`.
    """
    run = scheduler_repetition
    rng = random.Random(repetition)
    run.configure(max_parallel_jobs=CLAIMED_SLOTS, start_interval_ms=0)
    seeded, playlists = _seed_two_overlapping_bulks(run, rng)

    bulk_ids: dict[uuid.UUID, list[uuid.UUID]] = {}

    async def create_bulks(api: RotationApi) -> None:
        for user_id in seeded.users:
            liked = await api.create_bulk(user_id, BulkSourceKind.LIKED, LIKED_SOURCE_REF)
            playlist = await api.create_bulk(
                user_id, BulkSourceKind.PLAYLIST, str(playlists[user_id])
            )
            bulk_ids[user_id] = [liked, playlist]

    _in_parallel_with(run, create_bulks)

    gate, handles, stop_event = _start_held_selectors(run)
    try:
        # Con la puerta cerrada, lo reclamado queda en vuelo (fuera de `Q`) y nada más se reclama.
        run.wait_until(
            "los slots llenos de jobs en vuelo",
            lambda: query_rows(
                run.settings,
                "SELECT count(*) = :slots AS full FROM acquisition_job "
                "WHERE state IN ('downloading', 'validating')",
                {"slots": CLAIMED_SLOTS},
            )[0]["full"],
            handles,
            STEP_TIMEOUT_SECONDS,
        )
        initial = _read_items(run)
        assert any(not row["in_queue"] for row in initial), "I14: nada quedó fuera de Q"
        assert any(row["in_queue"] for row in initial)
        assert_effective_rank_is_the_derivation(run)

        # Fase A: por item del lote.
        revisions_before = _read_revisions(run)
        returned: dict[uuid.UUID, list[int]] = {}

        async def phase_a(api: RotationApi) -> None:
            async def tap(user_id: uuid.UUID, bulk_id: uuid.UUID) -> None:
                row = rng.choice([r for r in initial if r["bulk_id"] == bulk_id])
                await _jitter()
                result = await api.rotate_bulk_item(user_id, bulk_id, row["track_id"])
                if result is not None:
                    returned.setdefault(bulk_id, []).append(result.revision)

            await asyncio.gather(
                *(
                    tap(user_id, bulk_id)
                    for user_id, bulks in bulk_ids.items()
                    for bulk_id in bulks
                    for _ in range(TAPS_PER_BULK)
                )
            )

        _in_parallel_with(run, phase_a)
        after_a = _read_items(run)
        _assert_rotation_invariants(initial, after_a)
        assert_effective_rank_is_the_derivation(run)
        _assert_effective_order_is_total(run)
        revisions_after = _read_revisions(run)
        for bulk_id, values in returned.items():
            start, final = revisions_before[bulk_id], revisions_after[bulk_id]
            bumped = {value for value in values if value > start}
            assert bumped == set(range(start + 1, final + 1)), (
                f"I14: revision {start} -> {final} y las rotaciones devolvieron {sorted(values)}"
            )

        # Fase B: mezcla con la rotación por fila de descargas.
        async def phase_b(api: RotationApi) -> None:
            async def tap(user_id: uuid.UUID, bulk_id: uuid.UUID) -> None:
                row = rng.choice([r for r in after_a if r["bulk_id"] == bulk_id])
                await _jitter()
                if rng.random() < 0.5:
                    await api.rotate_bulk_item(user_id, bulk_id, row["track_id"])
                else:
                    await api.rotate_download_row(user_id, row["job_id"])

            await asyncio.gather(
                *(
                    tap(user_id, bulk_id)
                    for user_id, bulks in bulk_ids.items()
                    for bulk_id in bulks
                    for _ in range(TAPS_PER_BULK)
                )
            )

        _in_parallel_with(run, phase_b)
        after_b = _read_items(run)
        _assert_rotation_invariants(after_a, after_b)
        assert_effective_rank_is_the_derivation(run)
        _assert_effective_order_is_total(run)

        # Rotar el primero de `Q`, varias veces y a la vez: no escribe nada.
        first_by_bulk = {
            bulk_id: _order([r for r in after_b if r["bulk_id"] == bulk_id and r["in_queue"]])[0]
            for bulks in bulk_ids.values()
            for bulk_id in bulks
        }
        revisions_before = _read_revisions(run)
        versions_before: dict[uuid.UUID, int] = {}
        noop_results: list[tuple[uuid.UUID, RotationResult]] = []

        async def noop_phase(api: RotationApi) -> None:
            for user_id in bulk_ids:
                versions_before[user_id] = await api.download_version(user_id)

            async def tap(user_id: uuid.UUID, bulk_id: uuid.UUID) -> None:
                await _jitter()
                result = await api.rotate_bulk_item(
                    user_id, bulk_id, first_by_bulk[bulk_id]["track_id"]
                )
                assert result is not None
                noop_results.append((bulk_id, result))

            await asyncio.gather(
                *(
                    tap(user_id, bulk_id)
                    for user_id, bulks in bulk_ids.items()
                    for bulk_id in bulks
                    for _ in range(3)
                )
            )

        _in_parallel_with(run, noop_phase)
        assert _order(_read_items(run)) == _order(after_b)
        assert _read_revisions(run) == revisions_before, "I14: rotar el primero movió revision"
        user_of = {bulk: user for user, bulks in bulk_ids.items() for bulk in bulks}
        for bulk_id, result in noop_results:
            assert result.revision == revisions_before[bulk_id]
            assert result.version == versions_before[user_of[bulk_id]], (
                "I14: rotar el primero de Q cambió user_download_version"
            )
        _release_and_drain(run, gate, handles)
    finally:
        run.stop_selectors(handles, stop_event)


def _in_parallel_with(run: SchedulerRepetition, work, quota: int | None = None):
    """`_in_parallel` de G-d1 con la `RotationApi` (la cuota de prueba la fija el caso)."""

    async def runner():
        api = RotationApi(run.settings, quota)
        try:
            return await work(api)
        finally:
            await api.dispose()

    return asyncio.run(runner())


# ---------------------------------------------------------------------------
# I15
# ---------------------------------------------------------------------------


class _NoProviderCalls:
    """Resolución y proveedor de este caso: las diferidas son todas `quota` con pista del
    catálogo, así que llamarlos es un fallo."""

    def request(self, *args, **kwargs):
        raise AssertionError("el drenador llamó a ResolutionService.request")

    def __call__(self, *args, **kwargs):
        raise AssertionError("el drenador construyó el proveedor del catálogo")


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i15_batch_much_larger_than_quota_enters_whole_in_effective_rank_order(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """I15: lote de 12 con cuota de prueba 2. Mientras los dos primeros están en vuelo se rota
    el lote en concurrencia (el orden de las diferidas deja de ser el de creación). Después se
    suelta la puerta y sólo el sondeo (`run_turn`, sin `wake()`) admite lo diferido.

    El lote entra entero, nada falla, y las diferidas se admiten en el orden de `position`
    (= `effective_rank` con un solo lote) que tenían al soltar la puerta.
    """
    run = scheduler_repetition
    rng = random.Random(repetition)
    run.configure(max_parallel_jobs=CLAIMED_SLOTS, start_interval_ms=0)
    seeded = _seed(run, users=1, tracks=I15_TRACKS)
    (user_id,) = seeded.users

    holder: dict[str, uuid.UUID] = {}

    async def create(api: RotationApi) -> None:
        holder["bulk"] = await api.create_bulk(user_id, BulkSourceKind.LIKED, LIKED_SOURCE_REF)

    _in_parallel_with(run, create, I15_QUOTA)
    bulk_id = holder["bulk"]

    states = query_rows(
        run.settings,
        "SELECT state, deferred_reason FROM bulk_download_item WHERE bulk_id = :bulk_id "
        "ORDER BY position",
        {"bulk_id": bulk_id},
    )
    assert [row["state"] for row in states] == ["active"] * I15_QUOTA + ["deferred"] * (
        I15_TRACKS - I15_QUOTA
    )
    assert {row["deferred_reason"] for row in states[I15_QUOTA:]} == {"quota"}

    gate, handles, stop_event = _start_held_selectors(run)
    try:
        run.wait_until(
            "los dos primeros jobs en vuelo",
            lambda: query_rows(
                run.settings,
                "SELECT count(*) = :quota AS full FROM acquisition_job "
                "WHERE state IN ('downloading', 'validating')",
                {"quota": I15_QUOTA},
            )[0]["full"],
            handles,
            STEP_TIMEOUT_SECONDS,
        )
        before = _read_items(run)

        async def rotate(api: RotationApi) -> None:
            async def tap() -> None:
                row = rng.choice(before)
                await _jitter()
                await api.rotate_bulk_item(user_id, bulk_id, row["track_id"])

            await asyncio.gather(*(tap() for _ in range(TAPS_PER_BULK)))

        _in_parallel_with(run, rotate, I15_QUOTA)
        _assert_rotation_invariants(before, _read_items(run))
        expected_order = [
            row["id"]
            for row in _order(
                [row for row in _read_items(run) if row["state"] == "deferred"]
            )
        ]
        assert len(expected_order) == I15_TRACKS - I15_QUOTA

        gate.set()
        _drain_with_polling_only(run, user_id)
    finally:
        run.stop_selectors(handles, stop_event)

    items = query_rows(
        run.settings,
        "SELECT item.id, item.state, item.failure_class, requester.requested_at "
        "FROM bulk_download_item AS item "
        "LEFT JOIN job_requester AS requester ON requester.job_id = item.job_id "
        "  AND requester.user_id = :user_id "
        "WHERE item.bulk_id = :bulk_id",
        {"user_id": user_id, "bulk_id": bulk_id},
    )
    assert [row["state"] for row in items] == ["fulfilled"] * I15_TRACKS, (
        f"I15: el lote no entró entero: {[(r['state'], r['failure_class']) for r in items]}"
    )
    by_id = {row["id"]: row for row in items}
    admitted_at = [by_id[item_id]["requested_at"] for item_id in expected_order]
    assert len(set(admitted_at)) == len(admitted_at), "I15: dos admisiones en el mismo instante"
    assert admitted_at == sorted(admitted_at), (
        "I15: las diferidas no se admitieron en el orden de effective_rank"
    )
    bulk_state = query_rows(
        run.settings,
        "SELECT state FROM bulk_download_request WHERE id = :bulk_id",
        {"bulk_id": bulk_id},
    )[0]["state"]
    assert bulk_state == "finished"


def _drain_with_polling_only(run: SchedulerRepetition, user_id: uuid.UUID) -> None:
    """Turnos de `BulkDrainer.run_turn()` hasta que el lote termina. Nadie llama a `wake()`."""
    async def drain() -> None:
        engine = create_async_engine(
            run.settings.app_database_url,
            poolclass=NullPool,
            connect_args={
                "server_settings": {
                    "lock_timeout": str(PYTEST_LOCK_TIMEOUT_MS),
                    "statement_timeout": str(PYTEST_STATEMENT_TIMEOUT_MS),
                }
            },
        )
        no_provider = _NoProviderCalls()
        try:
            drainer = BulkDrainer(
                engine=engine,
                acquisition=AcquisitionService(
                    engine=engine,
                    settings=AcquisitionSettings(max_active_requests_per_user=I15_QUOTA),
                ),
                permission_store=PermissionStore(engine),
                settings=BulkDrainSettings(batch=DRAIN_BATCH),
                clock=lambda: datetime.now(timezone.utc),
                resolution=no_provider,  # type: ignore[arg-type]
                catalog_provider=no_provider,
                search_result_daily_cap=100,
            )
            deadline = time.monotonic() + DRAIN_DEADLINE_SECONDS
            while time.monotonic() < deadline:
                await drainer.run_turn()
                async with engine.connect() as connection:
                    open_bulks = await connection.scalar(
                        text(
                            "SELECT count(*) FROM bulk_download_request "
                            "WHERE user_id = :user_id AND state = 'active'"
                        ),
                        {"user_id": user_id},
                    )
                if open_bulks == 0:
                    return
                await asyncio.sleep(0.05)
            pytest.fail(f"I15: el lote no terminó en {DRAIN_DEADLINE_SECONDS:.0f} s")
        finally:
            await engine.dispose()

    asyncio.run(drain())
