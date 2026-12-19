from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from melora.catalog.normalization import NORMALIZER_VERSION, normalize_name, normalize_title
from melora.listenbrainz.graph_writer import (
    DEMANDED_TAGS_PER_ARTIST,
    PostgresListenBrainzGraphStore,
    demanded_tag_rows,
    tag_rows,
    tag_track_rows,
)
from melora.providers.listenbrainz import ArtistTag, RecordingMetadata

MBID_A = "11111111-1111-1111-1111-111111111111"
MBID_B = "22222222-2222-2222-2222-222222222222"
NOW = datetime(2026, 1, 1, tzinfo=UTC)


class _Result:
    def __init__(self, row: tuple | None) -> None:
        self._row = row

    def first(self) -> tuple | None:
        return self._row


class _Connection:
    def __init__(self, previous_status: str | None, has_row: bool = True) -> None:
        self.statements: list[tuple[str, object]] = []
        self._previous_status = previous_status
        self._has_row = has_row

    async def execute(self, statement, params=None) -> _Result:
        sql = str(statement)
        self.statements.append((sql, params))
        if sql.startswith("SELECT"):
            return _Result((self._previous_status,) if self._has_row else None)
        return _Result(None)


class _Engine:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection

    @asynccontextmanager
    async def begin(self):
        yield self.connection


def _store(previous_status: str | None, has_row: bool = True) -> tuple[PostgresListenBrainzGraphStore, _Connection]:
    connection = _Connection(previous_status, has_row)
    return PostgresListenBrainzGraphStore(_Engine(connection)), connection  # type: ignore[arg-type]


def _due() -> dict[str, datetime]:
    return {"next_due_at": NOW + timedelta(days=30), "retry_due_at": NOW + timedelta(hours=24)}


def test_la_demanda_de_etiquetas_toma_las_de_mas_peso() -> None:
    tags = [ArtistTag(f"tag{index}", index) for index in range(1, 9)]

    demanded = demanded_tag_rows(tag_rows("queen", tags))

    assert len(demanded) == DEMANDED_TAGS_PER_ARTIST
    assert [row["tag_name"] for row in demanded] == ["tag8", "tag7", "tag6", "tag5", "tag4"]


def test_las_grabaciones_de_etiqueta_normalizan_claves_y_guardan_mbid_y_orden() -> None:
    recordings = [
        RecordingMetadata(MBID_A, "Song", "Queen", 200_000),
        RecordingMetadata(MBID_B, "Other", "Genesis", None),
    ]

    tracks, durations = tag_track_rows(recordings)

    assert [(row["artist_key"], row["title_key"], row["rank"], row["external_id"]) for row in tracks] == [
        (normalize_name("Queen"), normalize_title("Song"), 1, MBID_A),
        (normalize_name("Genesis"), normalize_title("Other"), 2, MBID_B),
    ]
    assert [(row["duration_s"], row["source"]) for row in durations] == [(200, "recording_metadata")]


def test_una_grabacion_sin_artista_no_se_guarda() -> None:
    tracks, durations = tag_track_rows([RecordingMetadata(MBID_A, "Song", None, 1000)])

    assert tracks == []
    assert durations == []


async def test_al_leer_artista_con_etiquetas_ok_quedan_pendientes_las_de_mas_peso() -> None:
    store, connection = _store(None)

    await store.record_tags("queen", "ok", [ArtistTag("rock", 5)], mbid=MBID_A, **_due())

    pending = [(sql, params) for sql, params in connection.statements if sql.startswith("INSERT INTO graph_tag ")]
    assert len(pending) == 1
    assert "ON CONFLICT (provider, tag_key) DO NOTHING" in pending[0][0]
    assert "'listenbrainz'" in pending[0][0]
    assert pending[0][1] == [{"tag_key": normalize_name("rock"), "tag_name": "rock", "version": NORMALIZER_VERSION}]


async def test_un_vacio_de_etiquetas_no_deja_demanda() -> None:
    store, connection = _store("ok")

    await store.record_tags("queen", "empty", [], mbid=MBID_A, **_due())

    assert not any(sql.startswith("INSERT INTO graph_tag ") for sql, _ in connection.statements)


async def test_las_grabaciones_de_etiqueta_se_guardan_con_sus_duraciones_y_proveedor_fijo() -> None:
    store, connection = _store(None)
    extra = [
        {
            "artist_key": "genesis",
            "title_key": "other",
            "version": 1,
            "duration_s": 99,
            "source": "musicbrainz_recording",
            "ttl_seconds": 1.0,
        }
    ]

    written = await store.record_tag_tracks(
        "rock", "ok", [RecordingMetadata(MBID_A, "Song", "Queen", 200_000)], extra, **_due()
    )

    assert written is True
    statements = [sql for sql, _ in connection.statements]
    assert any(sql.startswith("INSERT INTO graph_tag_track") for sql in statements)
    assert any(sql.startswith("INSERT INTO graph_track_duration") for sql in statements)
    assert all("'listenbrainz'" in sql for sql in statements)
    assert not any("'lastfm'" in sql for sql in statements)
    durations = next(params for sql, params in connection.statements if sql.startswith("INSERT INTO graph_track_duration"))
    assert {row["source"] for row in durations} == {"recording_metadata", "musicbrainz_recording"}


async def test_un_vacio_sobre_etiqueta_ok_conserva_las_filas_pero_si_escribe_duraciones() -> None:
    store, connection = _store("ok")
    due = _due()

    await store.record_tag_tracks("rock", "empty", [], [], **due)

    assert not any(sql.startswith(("DELETE", "INSERT")) for sql, _ in connection.statements)
    update_params = next(params for sql, params in connection.statements if sql.startswith("UPDATE"))
    assert update_params["next_due_at"] == due["retry_due_at"]


async def test_etiqueta_sin_fila_no_escribe_nada() -> None:
    store, connection = _store(None, has_row=False)

    written = await store.record_tag_tracks("rock", "ok", [], [], **_due())

    assert written is False
    assert [sql for sql, _ in connection.statements if not sql.startswith("SELECT")] == []


async def test_el_reclamo_de_etiqueta_es_del_proveedor_listenbrainz() -> None:
    store, connection = _store(None)

    claimed = await store.claim_tag(lease=timedelta(hours=1))

    assert claimed is None
    claim_sql = connection.statements[0][0]
    assert "provider = 'listenbrainz'" in claim_sql
    assert "FOR UPDATE SKIP LOCKED" in claim_sql
