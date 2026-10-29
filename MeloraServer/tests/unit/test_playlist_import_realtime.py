"""M20 S6: `melora_imports` -> `playlist_import.changed`, y picks de importación en Descargas.

Cubre el listener (parseo estricto y relectura), el hub (sólo el dueño), la cola del stream y la
forma de las filas y de los `removed` de un pick sin pista.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from melora.interfaces.http.download_rows import DownloadRowState, merge_download_rows, row_key
from melora.interfaces.http.routes.downloads import _download_list_row_body
from melora.matching.store import OpenPick
from melora.realtime.downloads_delta import compute_delta
from melora.realtime.hub import PLAYLIST_IMPORT_CHANGED, HubEvent, HubRegistry
from melora.realtime.listener import (
    ImportChange,
    RealtimeListener,
    parse_import_payload,
)
from melora.realtime.stream_queue import STREAM_QUEUE_CAPACITY, StreamQueue

TIMEOUT = 2.0
ALICE = uuid.UUID("00000000-0000-0000-0000-00000000000a")
BOB = uuid.UUID("00000000-0000-0000-0000-00000000000b")
IMPORT_A = uuid.UUID("11111111-1111-1111-1111-111111111111")
IMPORT_B = uuid.UUID("22222222-2222-2222-2222-222222222222")
RES_1 = uuid.UUID("aaaaaaaa-0000-0000-0000-000000000001")
RES_2 = uuid.UUID("aaaaaaaa-0000-0000-0000-000000000002")
TRACK = uuid.UUID("33333333-3333-3333-3333-333333333333")


def _payload(user: uuid.UUID = ALICE, import_id: uuid.UUID = IMPORT_A) -> str:
    return json.dumps({"user_id": str(user), "import_id": str(import_id)})


# --- parseo del aviso -----------------------------------------------------------------


def test_el_aviso_valido_da_el_par() -> None:
    assert parse_import_payload(_payload()) == (ALICE, IMPORT_A)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not json",
        "[]",
        json.dumps({"user_id": str(ALICE)}),
        json.dumps({"user_id": str(ALICE), "import_id": str(IMPORT_A), "name": "x"}),
        json.dumps({"user_id": str(ALICE).upper(), "import_id": str(IMPORT_A)}),
        json.dumps({"user_id": "{" + str(ALICE) + "}", "import_id": str(IMPORT_A)}),
        json.dumps({"user_id": 1, "import_id": str(IMPORT_A)}),
        '{"user_id": "%s", "user_id": "%s", "import_id": "%s"}' % (ALICE, BOB, IMPORT_A),
        json.dumps({"user_id": str(ALICE), "import_id": str(IMPORT_A)}) + " " * 200,
    ],
)
def test_el_aviso_invalido_se_descarta(raw: str) -> None:
    assert parse_import_payload(raw) is None


# --- listener: relee, no confía en el aviso ---------------------------------------------


class FakeConnection:
    def __init__(self) -> None:
        self.listeners: dict[str, object] = {}

    def add_termination_listener(self, callback: object) -> None:
        pass

    async def add_listener(self, channel: str, callback: object) -> None:
        self.listeners[channel] = callback

    async def execute(self, query: str, timeout: float | None = None) -> str:
        return "SELECT 1"

    async def close(self, timeout: float | None = None) -> None:
        pass

    def deliver(self, channel: str, payload: str) -> None:
        self.listeners[channel](self, 1, channel, payload)  # type: ignore[operator]


class ImportHarness:
    def __init__(self) -> None:
        self.connection = FakeConnection()
        self.reads: list[list[tuple[uuid.UUID, uuid.UUID]]] = []
        self.sink: list[list[ImportChange]] = []
        self.windows: list[float] = []
        self.known = {
            (ALICE, IMPORT_A): ImportChange(ALICE, IMPORT_A, None, "reading"),
            (BOB, IMPORT_B): ImportChange(BOB, IMPORT_B, uuid.uuid4(), "resolving"),
        }

    async def connect(self) -> FakeConnection:
        return self.connection

    async def read_imports(self, pairs: list[tuple[uuid.UUID, uuid.UUID]]) -> list[ImportChange]:
        self.reads.append(list(pairs))
        # Como la consulta real: sólo los pares que existen con ese dueño.
        return [self.known[pair] for pair in pairs if pair in self.known]

    async def window(self, seconds: float) -> None:
        self.windows.append(seconds)
        await asyncio.sleep(0)

    def listener(self) -> RealtimeListener:
        return RealtimeListener(
            connect=self.connect,
            on_downloads_changed=lambda: None,
            on_progress=lambda _notice: None,
            on_reconnect=lambda: None,
            read_imports=self.read_imports,
            on_import_changes=self.sink.append,
            import_sleep=self.window,
        )

    async def wait_for_sink(self, batches: int) -> None:
        async def poll() -> None:
            while len(self.sink) < batches:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)

    async def wait_listening(self) -> None:
        async def poll() -> None:
            while "melora_imports" not in self.connection.listeners:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, TIMEOUT)


async def test_una_rafaga_de_avisos_se_agrupa_en_una_relectura() -> None:
    harness = ImportHarness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    for _ in range(50):
        harness.connection.deliver("melora_imports", _payload())
    harness.connection.deliver("melora_imports", _payload(BOB, IMPORT_B))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert harness.reads == [[(ALICE, IMPORT_A), (BOB, IMPORT_B)]]
    assert harness.windows[0] == 2.0


async def test_lo_entregado_sale_de_la_relectura_y_no_del_aviso() -> None:
    harness = ImportHarness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    # Alice no es la dueña de IMPORT_B: el par no existe en la base y no se entrega.
    harness.connection.deliver("melora_imports", _payload(ALICE, IMPORT_B))
    harness.connection.deliver("melora_imports", _payload(ALICE, IMPORT_A))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert harness.sink == [[ImportChange(ALICE, IMPORT_A, None, "reading")]]


async def test_un_aviso_invalido_no_provoca_ninguna_relectura() -> None:
    harness = ImportHarness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver("melora_imports", "basura")
    for _ in range(20):
        await asyncio.sleep(0)
    await _stop(task)

    assert harness.reads == []
    assert harness.sink == []


# --- hub: sólo al dueño -----------------------------------------------------------------


class Reader:
    async def read_user(self, user_id, *, previous_rows, previous_bulk_ids):  # pragma: no cover
        raise AssertionError("no debe releer descargas")

    async def read_versions(self, user_ids):  # pragma: no cover
        raise AssertionError("no debe leer versiones")


class Subscriber:
    def __init__(self) -> None:
        self.events: list[HubEvent] = []

    def deliver(self, event: HubEvent) -> None:
        self.events.append(event)


async def _registry_with(*users: uuid.UUID) -> tuple[HubRegistry, dict[uuid.UUID, Subscriber]]:
    registry = HubRegistry(reader=Reader())
    subscribers = {}
    for user in users:
        subscriber = Subscriber()
        subscribers[user] = subscriber
        # Se da de alta sin foto: el hub sólo necesita el suscriptor para entregar.
        hub = registry._hubs.setdefault(user, _hub_for(registry, user))
        hub._subscribers.append(subscriber)
    return registry, subscribers


def _hub_for(registry: HubRegistry, user: uuid.UUID):
    from melora.realtime.hub import UserHub

    return UserHub(user, registry.reader)


async def test_el_evento_llega_solo_al_dueño() -> None:
    registry, subscribers = await _registry_with(ALICE, BOB)
    playlist = uuid.uuid4()
    try:
        registry.notify_import_changes([ImportChange(ALICE, IMPORT_A, playlist, "resolving")])
    finally:
        await registry.shutdown()

    assert subscribers[ALICE].events == [
        HubEvent(
            PLAYLIST_IMPORT_CHANGED,
            {"import_id": str(IMPORT_A), "playlist_id": str(playlist), "state": "resolving"},
        )
    ]
    assert subscribers[BOB].events == []


async def test_cada_evento_va_a_su_dueño_y_playlist_nula_viaja_como_null() -> None:
    registry, subscribers = await _registry_with(ALICE, BOB)
    try:
        registry.notify_import_changes(
            [
                ImportChange(ALICE, IMPORT_A, None, "reading"),
                ImportChange(BOB, IMPORT_B, None, "failed"),
            ]
        )
    finally:
        await registry.shutdown()

    assert [e.data for e in subscribers[ALICE].events] == [
        {"import_id": str(IMPORT_A), "playlist_id": None, "state": "reading"}
    ]
    assert [e.data for e in subscribers[BOB].events] == [
        {"import_id": str(IMPORT_B), "playlist_id": None, "state": "failed"}
    ]


async def test_un_dueño_sin_stream_abierto_no_hace_nada() -> None:
    registry, subscribers = await _registry_with(BOB)
    try:
        registry.notify_import_changes([ImportChange(ALICE, IMPORT_A, None, "reading")])
    finally:
        await registry.shutdown()

    assert subscribers[BOB].events == []


# --- cola del stream ---------------------------------------------------------------------


async def test_con_la_cola_llena_el_evento_se_descarta_sin_pedir_foto() -> None:
    queue = StreamQueue()
    filler = HubEvent("downloads.changed", {})
    for _ in range(STREAM_QUEUE_CAPACITY):
        queue.deliver(filler)
    queue.deliver(HubEvent(PLAYLIST_IMPORT_CHANGED, {"import_id": "x"}))

    assert queue.snapshot_wanted is False
    assert len(queue) == STREAM_QUEUE_CAPACITY


# --- picks de importación ----------------------------------------------------------------


def _merge(**sources):
    return merge_download_rows(
        **{"live_jobs": [], "batch_items": [], "open_picks": [], "failed_jobs": [], **sources}
    )


def _import_pick(resolution_id: uuid.UUID, title: str) -> OpenPick:
    return OpenPick(
        track_id=None,
        variant_key=None,
        resolution_id=resolution_id,
        display_snapshot={"title": title, "artists": ["A"], "duration": 200000, "thumbnail": None},
    )


def test_dos_picks_de_importacion_son_dos_filas_con_su_resolution_id() -> None:
    rows = _merge(open_picks=[_import_pick(RES_1, "Uno"), _import_pick(RES_2, "Dos")])

    assert [row.resolution_id for row in rows] == [RES_1, RES_2]
    assert {row_key(row) for row in rows} == {("resolution", RES_1), ("resolution", RES_2)}
    assert all(row.row_state is DownloadRowState.NEEDS_PICK for row in rows)


def test_el_cuerpo_de_un_pick_de_importacion() -> None:
    (row,) = _merge(open_picks=[_import_pick(RES_1, "Uno")])
    body = _download_list_row_body(row, {})

    assert body["track_id"] is None
    assert body["external_video_id"] is None
    assert body["variant_key"] is None
    assert body["resolution_id"] == str(RES_1)
    assert body["row_state"] == "needs_pick"
    assert body["display_snapshot"]["title"] == "Uno"
    assert body["display_snapshot"]["artists"] == ["A"]
    assert body["display_snapshot"]["duration"] == 200000


def test_un_pick_normal_sale_exactamente_igual_que_antes() -> None:
    (row,) = _merge(open_picks=[OpenPick(TRACK, "studio", RES_1)])

    assert row_key(row) == ("track", TRACK, "studio")
    assert row.display_snapshot is None
    body = _download_list_row_body(row, {})
    assert body["track_id"] == str(TRACK)
    assert body["resolution_id"] == str(RES_1)
    assert body["display_snapshot"] is None


def _body(**fields: object) -> dict[str, object]:
    return {"track_id": None, "external_video_id": None, "variant_key": None, **fields}


def test_el_removed_de_un_pick_de_importacion_lleva_resolution_id() -> None:
    key = ("resolution", RES_1)
    delta = compute_delta({key: _body(resolution_id=str(RES_1))}, {}, {})

    assert delta.removed == [
        {
            "track_id": None,
            "external_video_id": None,
            "variant_key": None,
            "row_state": "not_available",
            "resolution_id": str(RES_1),
        }
    ]


def test_el_removed_de_las_demas_filas_conserva_su_forma() -> None:
    track_key = ("track", TRACK, "studio")
    external_key = ("external", "vid1")
    previous = {
        track_key: _body(track_id=str(TRACK), variant_key="studio", resolution_id=str(RES_1)),
        external_key: _body(external_video_id="vid1", resolution_id=str(RES_2)),
    }
    delta = compute_delta(previous, {}, {track_key: "available"})

    assert [set(entry) for entry in delta.removed] == [
        {"track_id", "external_video_id", "variant_key", "row_state"}
    ] * 2


# --- avisos de la elección manual y de la caducidad (SQL cubierto en los smoke) ------------


class _RecordingConnection:
    def __init__(self, expired_ids: list[uuid.UUID]) -> None:
        self.expired_ids = expired_ids
        self.params: list[dict[str, object]] = []

    async def execute(self, statement, params=None):
        self.params.append(dict(params or {}))

        class _Result:
            def __init__(self, ids):
                self._ids = ids

            def all(self):
                return [type("Row", (), {"id": i}) for i in self._ids]

        return _Result(self.expired_ids)


async def test_caducar_avisa_de_los_expedientes_caducados_y_solo_de_ellos() -> None:
    from datetime import UTC, datetime

    from melora.library.playlist_import_store import expire_stale_transient

    connection = _RecordingConnection([RES_1, RES_2])
    assert await expire_stale_transient(connection, datetime.now(UTC)) == 2  # type: ignore[arg-type]
    assert connection.params[1]["resolution_ids"] == [RES_1, RES_2]
    assert connection.params[1]["only_resolving"] is True


async def test_caducar_sin_caducados_no_emite_ningun_aviso() -> None:
    from datetime import UTC, datetime

    from melora.library.playlist_import_store import expire_stale_transient

    connection = _RecordingConnection([])
    assert await expire_stale_transient(connection, datetime.now(UTC)) == 0  # type: ignore[arg-type]
    assert len(connection.params) == 1


async def test_la_eleccion_manual_avisa_aunque_la_importacion_ya_haya_terminado() -> None:
    from melora.library.playlist_import_notify import notify_imports_of_resolutions

    connection = _RecordingConnection([])
    await notify_imports_of_resolutions(connection, [RES_1], only_resolving=False)  # type: ignore[arg-type]
    assert connection.params[0]["only_resolving"] is False
