from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from melora.listenbrainz.graph_writer import ClaimedArtist
from melora.personalization.graph_provider_access import (
    GraphProviderInputs,
    graph_provider_access,
)
from melora.providers.listenbrainz import (
    ArtistTag,
    ArtistTagsResult,
    ListenBrainzStatus,
    SimilarArtist,
    SimilarArtistsResult,
    TopRecording,
    TopRecordingsResult,
)
from melora.worker.listenbrainz_reader import (
    CONSERVED_RETRY,
    LISTENBRAINZ_EMPTY_REFRESH,
    LISTENBRAINZ_REFRESH,
    ListenBrainzArtistReader,
    requested_capabilities,
)

MBID = "11111111-1111-1111-1111-111111111111"
NOW = datetime(2026, 1, 1, tzinfo=UTC)
SECRET_TOKEN = "token-secreto-de-prueba"


class _Provider:
    def __init__(self) -> None:
        self.similar = SimilarArtistsResult(ListenBrainzStatus.OK, (SimilarArtist(MBID, "Genesis", 1.0),))
        self.tags = ArtistTagsResult(ListenBrainzStatus.OK, (ArtistTag("rock", 3),))
        self.top = TopRecordingsResult(ListenBrainzStatus.OK, (TopRecording(MBID, "Song", 1000, 1),))
        self.calls: list[tuple[str, str]] = []
        self.tokens: list[str | None] = []
        self.raise_value_error = False

    async def similar_artists(self, artist_mbid: str) -> SimilarArtistsResult:
        self.calls.append(("similar_artists", artist_mbid))
        if self.raise_value_error:
            raise ValueError("el MBID debe ser un UUID")
        return self.similar

    async def top_recordings(self, artist_mbid: str, *, token: str | None, limit: int) -> TopRecordingsResult:
        self.calls.append(("top_recordings", artist_mbid))
        self.tokens.append(token)
        return self.top

    async def artist_tags(self, artist_mbid: str) -> ArtistTagsResult:
        self.calls.append(("artist_tags", artist_mbid))
        return self.tags


class _Store:
    def __init__(self, pending: dict[str, int]) -> None:
        self.pending = dict(pending)
        self.claims: list[str] = []
        self.records: list[tuple[str, str, str, dict[str, datetime]]] = []
        self.deferred: list[tuple[str, str, timedelta]] = []
        self.mbid = MBID
        #: Simula una fila que cambió de MBID mientras se leía: el almacén no escribe y devuelve `False`.
        self.discard = False

    async def claim(self, kind: str, *, lease: timedelta) -> ClaimedArtist | None:
        self.claims.append(kind)
        if self.pending.get(kind, 0) <= 0:
            return None
        self.pending[kind] -= 1
        return ClaimedArtist(f"artista-{kind}", self.mbid)

    async def defer(self, kind: str, artist_key: str, *, mbid: str, lease: timedelta) -> None:
        self.deferred.append((kind, artist_key, lease))

    async def record_similar(self, artist_key, status, artists, **due) -> bool:
        self.records.append(("similar", artist_key, status, due))
        return not self.discard

    async def record_tags(self, artist_key, status, tags, **due) -> bool:
        self.records.append(("tags", artist_key, status, due))
        return not self.discard

    async def record_top_tracks(self, artist_key, status, recordings, **due) -> bool:
        self.records.append(("top_tracks", artist_key, status, due))
        return not self.discard


class _Health:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, str | None]] = []

    async def record_success(self, capability: str) -> None:
        self.events.append(("success", capability, None))

    async def record_failure(self, capability: str, reason: str) -> None:
        self.events.append(("failure", capability, reason))


def _access(*, failing: frozenset[str] = frozenset(), token: bool = True, enabled: bool = True):
    return graph_provider_access(
        GraphProviderInputs(
            lastfm_key_configured=False,
            lastfm_pro_required=False,
            lastfm_stopped=False,
            listenbrainz_token_configured=token,
            listenbrainz_failing_capabilities=failing,
            listenbrainz_reader_enabled=enabled,
        )
    )


def _reader(provider, store, health) -> ListenBrainzArtistReader:
    return ListenBrainzArtistReader(
        provider=provider, store=store, health=health, clock=lambda: NOW, jitter=lambda: 0.0
    )


class _FailingWriteStore(_Store):
    async def record_similar(self, artist_key, status, artists, **due) -> bool:
        raise RuntimeError("la escritura falla")


async def test_la_salud_no_consta_como_sana_si_la_escritura_falla() -> None:
    provider, store, health = _Provider(), _FailingWriteStore({"similar": 1}), _Health()

    with pytest.raises(RuntimeError, match="la escritura falla"):
        await _reader(provider, store, health).run_turn(_access(token=False), token=None)

    assert ("success", "similar_artists", None) not in health.events
    assert health.events == []


async def test_una_fila_descartada_no_cuenta_ni_anota_salud() -> None:
    provider, store, health = _Provider(), _Store({"similar": 1}), _Health()
    store.discard = True

    turn = await _reader(provider, store, health).run_turn(_access(token=False), token=None)

    assert turn.rows_written == 0
    assert health.events == []


async def test_el_guardado_lleva_el_mbid_reclamado() -> None:
    provider, store, health = _Provider(), _Store({"similar": 1}), _Health()

    await _reader(provider, store, health).run_turn(_access(token=False), token=None)

    assert store.records[0][3]["mbid"] == MBID


def test_solo_se_piden_las_capacidades_fetchable() -> None:
    assert [kind for _, kind in requested_capabilities(_access(), has_token=True)] == [
        "similar",
        "tags",
        "top_tracks",
    ]
    assert [kind for _, kind in requested_capabilities(_access(failing=frozenset({"artist_tags"})), has_token=True)] == [
        "similar",
        "top_tracks",
    ]
    assert requested_capabilities(_access(enabled=False), has_token=True) == ()


def test_sin_token_no_se_piden_las_grabaciones_top() -> None:
    kinds = [kind for _, kind in requested_capabilities(_access(token=False), has_token=False)]

    assert kinds == ["similar", "tags"]
    # Aunque el acceso diga que sí, sin token el lector tampoco las pide.
    assert [k for _, k in requested_capabilities(_access(), has_token=False)] == ["similar", "tags"]


async def test_un_turno_lee_y_escribe_cada_tipo_y_anota_exito() -> None:
    provider, store, health = _Provider(), _Store({"similar": 1, "tags": 1, "top_tracks": 1}), _Health()

    turn = await _reader(provider, store, health).run_turn(_access(), token=SECRET_TOKEN)

    assert turn.rows_written == 3
    assert turn.rate_limited_capability is None
    assert sorted(kind for kind, *_ in store.records) == ["similar", "tags", "top_tracks"]
    assert {(event, capability) for event, capability, _ in health.events} == {
        ("success", "similar_artists"),
        ("success", "artist_tags"),
        ("success", "artist_top_tracks"),
    }
    assert provider.tokens == [SECRET_TOKEN]


async def test_el_plazo_de_una_lectura_ok_es_el_largo_y_el_de_un_vacio_el_corto() -> None:
    provider, store, health = _Provider(), _Store({"similar": 1, "tags": 1}), _Health()
    provider.tags = ArtistTagsResult(ListenBrainzStatus.NOT_FOUND)

    await _reader(provider, store, health).run_turn(_access(token=False), token=None)

    by_kind = {kind: (status, due) for kind, _, status, due in store.records}
    assert by_kind["similar"][0] == "ok"
    assert by_kind["similar"][1]["next_due_at"] == NOW + LISTENBRAINZ_REFRESH
    assert by_kind["tags"][0] == "empty"
    assert by_kind["tags"][1]["next_due_at"] == NOW + LISTENBRAINZ_EMPTY_REFRESH
    assert by_kind["tags"][1]["retry_due_at"] == NOW + CONSERVED_RETRY
    assert ("success", "artist_tags", None) in health.events


async def test_rate_limited_anota_el_fallo_corta_el_turno_y_no_escribe() -> None:
    provider, store, health = _Provider(), _Store({"similar": 3, "tags": 3}), _Health()
    provider.similar = SimilarArtistsResult(ListenBrainzStatus.RATE_LIMITED, retry_after_seconds=5.0)

    turn = await _reader(provider, store, health).run_turn(_access(token=False), token=None)

    assert turn.rate_limited_capability == "similar_artists"
    assert turn.rows_written == 0
    assert store.records == []
    assert health.events == [("failure", "similar_artists", "rate_limited")]
    assert provider.calls == [("similar_artists", MBID)]


async def test_cada_fallo_del_servicio_anota_su_motivo_y_la_capacidad_no_se_repite_en_el_turno() -> None:
    cases = {
        ListenBrainzStatus.UNAVAILABLE: "unavailable",
        ListenBrainzStatus.TOKEN_REJECTED: "token_rejected",
    }
    for status, reason in cases.items():
        provider, store, health = _Provider(), _Store({"similar": 3, "tags": 1}), _Health()
        provider.similar = SimilarArtistsResult(status)

        turn = await _reader(provider, store, health).run_turn(_access(token=False), token=None)

        assert ("failure", "similar_artists", reason) in health.events
        assert [call for call, _ in provider.calls].count("similar_artists") == 1
        # Las demás capacidades siguen.
        assert [kind for kind, *_ in store.records] == ["tags"]
        assert turn.rate_limited_capability is None
        assert store.deferred == []


async def test_un_fallo_de_la_fila_la_aparta_un_dia_y_el_turno_sigue_con_las_demas_filas() -> None:
    cases = {ListenBrainzStatus.MALFORMED: "malformed", ListenBrainzStatus.TOO_LARGE: "too_large"}
    for status, reason in cases.items():
        provider, store, health = _Provider(), _Store({"similar": 3}), _Health()
        provider.similar = SimilarArtistsResult(status)

        turn = await _reader(provider, store, health).run_turn(_access(token=False), token=None)

        assert [call for call, _ in provider.calls].count("similar_artists") == 3
        assert store.deferred == [("similar", "artista-similar", CONSERVED_RETRY)] * 3
        assert ("failure", "similar_artists", reason) in health.events
        assert store.records == []
        assert turn.rows_written == 0


async def test_las_filas_con_fallo_propio_cuentan_para_el_maximo_del_turno() -> None:
    provider, store, health = _Provider(), _Store({"similar": 50}), _Health()
    provider.similar = SimilarArtistsResult(ListenBrainzStatus.MALFORMED)

    await _reader(provider, store, health).run_turn(_access(token=False), token=None, max_rows=4)

    assert len(provider.calls) == 4


async def test_un_mbid_invalido_deja_la_fila_vacia_y_el_turno_sigue() -> None:
    provider, store, health = _Provider(), _Store({"similar": 1, "tags": 1}), _Health()
    store.mbid = "no-es-un-uuid"

    turn = await _reader(provider, store, health).run_turn(_access(token=False), token=None)

    assert [(k, a, s) for k, a, s, _ in store.records] == [
        ("similar", "artista-similar", "empty"),
        ("tags", "artista-tags", "empty"),
    ]
    assert turn.rows_written == 2
    assert provider.calls == []
    assert not any(event == "failure" for event, _, _ in health.events)


async def test_un_value_error_del_analisis_cuenta_como_malformado_y_no_como_vacio() -> None:
    provider, store, health = _Provider(), _Store({"similar": 1}), _Health()
    provider.raise_value_error = True

    turn = await _reader(provider, store, health).run_turn(_access(token=False), token=None)

    assert store.records == []
    assert store.deferred == [("similar", "artista-similar", CONSERVED_RETRY)]
    assert ("failure", "similar_artists", "malformed") in health.events
    assert turn.rows_written == 0


async def test_sin_token_el_adaptador_ni_se_llama_para_las_grabaciones() -> None:
    provider, store, health = _Provider(), _Store({"top_tracks": 2}), _Health()

    turn = await _reader(provider, store, health).run_turn(_access(), token=None)

    assert turn.rows_written == 0
    assert store.claims == ["similar", "tags"]
    assert all(name != "top_recordings" for name, _ in provider.calls)


async def test_no_token_del_adaptador_no_es_un_fallo() -> None:
    provider, store, health = _Provider(), _Store({"top_tracks": 1}), _Health()
    provider.top = TopRecordingsResult(ListenBrainzStatus.NO_TOKEN)

    await _reader(provider, store, health).run_turn(_access(), token=SECRET_TOKEN)

    assert health.events == []
    assert store.records == []


async def test_el_turno_respeta_el_maximo_de_filas() -> None:
    provider, store, health = _Provider(), _Store({"similar": 50}), _Health()

    turn = await _reader(provider, store, health).run_turn(_access(token=False), token=None, max_rows=4)

    assert turn.rows_written == 4
    assert len(provider.calls) == 4


async def test_nada_se_pide_con_el_lector_apagado() -> None:
    provider, store, health = _Provider(), _Store({"similar": 5}), _Health()

    turn = await _reader(provider, store, health).run_turn(_access(enabled=False), token=SECRET_TOKEN)

    assert turn.rows_written == 0
    assert store.claims == []
    assert provider.calls == []
