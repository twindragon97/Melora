from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from melora.catalog.normalization import normalize_name, normalize_title
from melora.listenbrainz.graph_writer import (
    _CLAIM_SQL,
    _CLAIM_TAG_SQL,
    _UPDATE_STATUS,
    _UPDATE_TAG_STATUS,
    PostgresListenBrainzGraphStore,
    replaces_rows,
    similar_rows,
    tag_rows,
    top_track_rows,
)
from melora.providers.listenbrainz import ArtistTag, SimilarArtist, TopRecording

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
        self.statements.append((str(statement), params))
        if str(statement).startswith("SELECT") and "_status" in str(statement):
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


def _writes(connection: _Connection) -> list[str]:
    return [sql for sql, _ in connection.statements if not sql.startswith("SELECT")]


def test_similares_normalizan_clave_y_guardan_mbid_y_match() -> None:
    similar = similar_rows("led zeppelin", [SimilarArtist(MBID_A, "Deep Purple", 1.0)])

    assert similar == [
        {
            "artist_key": "led zeppelin",
            "similar_key": normalize_name("Deep Purple"),
            "similar_name": "Deep Purple",
            "match": 1.0,
            "similar_external_id": MBID_A,
        }
    ]


def test_similares_salen_ordenados_por_clave_del_vecino() -> None:
    similar = similar_rows(
        "queen", [SimilarArtist(MBID_A, "Zeta", 0.1), SimilarArtist(MBID_B, "Alfa", 0.9)]
    )

    assert [row["similar_key"] for row in similar] == ["alfa", "zeta"]


def test_similares_descartan_mbid_invalido_y_al_propio_artista() -> None:
    similar = similar_rows(
        "queen",
        [
            SimilarArtist("no-es-uuid", "Roto", 0.9),
            SimilarArtist(MBID_A, "Queen", 0.8),
            SimilarArtist(MBID_B, "Genesis", 0.7),
        ],
    )

    assert [row["similar_name"] for row in similar] == ["Genesis"]


def test_similares_con_clave_repetida_se_queda_el_de_mayor_match() -> None:
    similar = similar_rows(
        "queen",
        [SimilarArtist(MBID_A, "Genesis", 0.3), SimilarArtist(MBID_B, "GENESIS", 0.9)],
    )

    assert len(similar) == 1
    assert similar[0]["match"] == 0.9
    assert similar[0]["similar_external_id"] == MBID_B


def test_etiquetas_usan_el_recuento_como_peso_y_la_clave_normalizada() -> None:
    rows = tag_rows("queen", [ArtistTag("Hard Rock", 12), ArtistTag("hard rock", 30)])

    assert rows == [
        {"artist_key": "queen", "tag_key": normalize_name("Hard Rock"), "tag_name": "hard rock", "weight": 30}
    ]


def test_top_tracks_guardan_mbid_y_duracion_redondeada_solo_si_hay_longitud() -> None:
    tracks, durations = top_track_rows(
        "queen",
        [
            TopRecording(MBID_A, "Bohemian Rhapsody", 354_600, 1),
            TopRecording(MBID_B, "Radio Ga Ga", None, 2),
        ],
    )

    assert [(row["rank"], row["external_id"]) for row in tracks] == [(1, MBID_A), (2, MBID_B)]
    assert tracks[0]["title_key"] == normalize_title("Bohemian Rhapsody")
    assert len(durations) == 1
    assert durations[0]["duration_s"] == 355
    assert durations[0]["source"] == "top_recordings"


def test_top_tracks_con_titulo_repetido_se_queda_el_mejor_puesto() -> None:
    tracks, _ = top_track_rows(
        "queen", [TopRecording(MBID_A, "Song", None, 3), TopRecording(MBID_B, "SONG", None, 1)]
    )

    assert [row["rank"] for row in tracks] == [1]


def test_un_vacio_sobre_datos_conserva_y_el_segundo_vacio_borra() -> None:
    assert replaces_rows("ok", "ok") is True
    assert replaces_rows("empty", "ok") is False
    assert replaces_rows("empty", "empty") is True
    assert replaces_rows("empty", None) is True


async def test_similares_ok_borran_inserten_y_no_dejan_pendientes_a_los_vecinos() -> None:
    store, connection = _store(None)

    written = await store.record_similar("queen", "ok", [SimilarArtist(MBID_A, "Genesis", 1.0)], mbid=MBID_A, **_due())

    assert written is True
    writes = _writes(connection)
    assert any(sql.startswith("DELETE FROM graph_similar_artist") for sql in writes)
    assert any(sql.startswith("INSERT INTO graph_similar_artist") for sql in writes)
    assert not any(sql.startswith("INSERT INTO graph_artist ") for sql in writes)


async def test_todo_lo_que_se_escribe_es_del_proveedor_listenbrainz() -> None:
    store, connection = _store(None)
    due = {"mbid": MBID_A, **_due()}

    await store.record_similar("queen", "ok", [SimilarArtist(MBID_A, "Genesis", 1.0)], **due)
    await store.record_tags("queen", "ok", [ArtistTag("rock", 5)], **due)
    await store.record_top_tracks("queen", "ok", [TopRecording(MBID_A, "Song", 200_000, 1)], **due)

    statements = [sql for sql, _ in connection.statements]
    assert len(statements) >= 12
    assert all("'listenbrainz'" in sql for sql in statements)
    assert not any("'lastfm'" in sql for sql in statements)


async def test_un_vacio_sobre_datos_ok_no_toca_las_filas_hijas_y_usa_el_plazo_corto() -> None:
    store, connection = _store("ok")
    due = _due()

    await store.record_tags("queen", "empty", [], mbid=MBID_A, **due)

    assert not any(sql.startswith(("DELETE", "INSERT")) for sql in _writes(connection))
    update_params = next(params for sql, params in connection.statements if sql.startswith("UPDATE"))
    assert update_params["next_due_at"] == due["retry_due_at"]
    assert update_params["status"] == "empty"


def test_el_sql_del_reclamo_solo_escribe_el_arriendo_y_el_guardado_lo_limpia() -> None:
    claims = [str(sql) for sql in _CLAIM_SQL.values()] + [str(_CLAIM_TAG_SQL)]
    assert len(claims) == 4
    for sql in claims:
        set_clause = sql.split(" SET ", 1)[1].split(" FROM ", 1)[0]
        assert "claimed_until = now()" in set_clause
        assert "next_due_at" not in set_clause
        assert "claimed_until IS NULL OR" in sql
    for sql in [str(sql) for sql in _UPDATE_STATUS.values()] + [str(_UPDATE_TAG_STATUS)]:
        assert "claimed_until = NULL" in sql


async def test_sin_fila_no_se_escribe_nada() -> None:
    store, connection = _store(None, has_row=False)

    written = await store.record_top_tracks(
        "queen", "ok", [TopRecording(MBID_A, "Song", None, 1)], mbid=MBID_A, **_due()
    )

    assert written is False
    assert _writes(connection) == []
