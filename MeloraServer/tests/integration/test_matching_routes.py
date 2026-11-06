"""Las tres rutas de M12 contra PostgreSQL real, con un proveedor falso.

Mismo patrón que `test_catalog_routes.py`: cuentas reales, login por HTTP, y la
ruta bajo prueba con el token recibido. El proveedor se inyecta por
`create_app(catalog_provider_factory=...)` porque `ytmusicapi` vive en la imagen
y no en el host donde corre esta batería, y porque una prueba que dependa del
catálogo real de YouTube Music no es determinista.

**Lo que más importa aquí es el aislamiento por usuario.** `store.read_dossier`
lo exige en la firma (hallazgo M11-7), pero las rutas son nuevas, y M11-7 nació
exactamente de suponer que alguien se acordaría. Cada caso negativo lleva su
control positivo al lado: sin él, una ruta que respondiera `404` a todo pasaría
la prueba de aislamiento sin aislar nada.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Permission, Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.matching.target_source import MatchTargetSource, UnknownTrackError
from melora.platform.config import Settings
from melora.providers.catalog import AlbumDetail, AlbumRef, ArtistRef, CandidateTrack, SearchKind
from tests.support.subject_digest import TEST_KEYRING

_LOGIN_PATH = "/api/v1/auth/login"
_PASSWORD = "correcaminos-azul-42"
_OFFICIAL = "MUSIC_VIDEO_TYPE_ATV"

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)


# --- El proveedor falso -----------------------------------------------------


class _FakeProvider:
    """Devuelve lo que la prueba le diga, y cuenta las llamadas.

    Cuenta porque una de las pruebas afirma algo sobre **coste**: pulsar
    descargar dos veces no puede volver a buscar.
    """

    def __init__(self, tracks: tuple[CandidateTrack, ...]) -> None:
        self._tracks = tracks
        self.searches = 0
        self.duration_lookups: list[str] = []

    async def search_tracks(
        self, query: str, *, limit: int, kind: SearchKind = SearchKind.SONGS
    ) -> tuple[CandidateTrack, ...]:
        self.searches += 1
        return self._tracks[:limit] if kind is SearchKind.SONGS else ()

    async def duration_of(self, video_id: str) -> int | None:
        """D-112: aqui nunca se sabe, que es el caso que importa probar."""
        self.duration_lookups.append(video_id)
        return None

    async def search_albums(self, query: str, *, limit: int) -> tuple[AlbumRef, ...]:
        return ()

    async def get_album(self, browse_id: str) -> AlbumDetail | None:
        return None

    async def aclose(self) -> None:
        return None


def _ambiguous_candidates() -> tuple[CandidateTrack, ...]:
    """Dos candidatos que fuerzan la pregunta, y por un motivo real.

    Los dos coinciden en título y artista; a los dos les falta el audio oficial,
    que es una degradación obligatoria de §13.2. Así el expediente queda en
    `needs_choice` con dos candidatos entre los que elegir, que es el caso que
    M12 existe para resolver.
    """
    return (
        CandidateTrack(
            video_id="aaaaaaaaaaa",
            title="Halcyon Drift",
            artists=(ArtistRef("Nebula Choir"),),
            album_title="Glass Orbit",
            duration_s=150,
            video_type="MUSIC_VIDEO_TYPE_OMV",
        ),
        CandidateTrack(
            video_id="bbbbbbbbbbb",
            title="Halcyon Drift",
            artists=(ArtistRef("Nebula Choir"),),
            album_title="Glass Orbit",
            duration_s=151,
            video_type="MUSIC_VIDEO_TYPE_OMV",
        ),
    )


# --- Fixtures ---------------------------------------------------------------


async def _owner_execute(settings: Settings, sql: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _owner_rows(settings: Settings, sql: str, params: dict | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(sql), params or {})
            return [dict(row) for row in result.mappings()]
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    # `TRUNCATE` y no `DELETE`: la auditoría es append-only y su disparador de
    # fila rechaza el borrado -- «la marca de inicio del diario no se borra».
    # `TRUNCATE` no dispara disparadores de fila, que es cómo la vacía el
    # propietario (`test_audit_schema.py`).
    #
    # Lo destapó la verificación por mutación: con `DELETE`, la primera
    # ejecución pasaba porque la tabla aún estaba vacía, y a partir de la
    # segunda -- con la marca de inicio ya escrita -- las once pruebas
    # erroraban en la fixture. Pasaban por suerte, y el arnés de mutación
    # pareció detectar nueve mutaciones que en realidad no había probado.
    await _owner_execute(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


async def _cuenta(settings: Settings, role: Role = Role.LISTENER) -> NewUser:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    nueva = NewUser(
        username=nombre,
        email=f"{nombre}@example.test",
        password=_PASSWORD,
        role=role,
    )
    await create_user(settings, nueva, TEST_KEYRING)
    return nueva


async def _entrar(client: httpx.AsyncClient, cuenta: NewUser) -> dict[str, str]:
    respuesta = await client.post(
        _LOGIN_PATH,
        json={
            "username": cuenta.username,
            "password": _PASSWORD,
            "remember_device": False,
        },
    )
    assert respuesta.status_code == 200, respuesta.json().get("code")
    return {"Authorization": f"Bearer {respuesta.json()['access_token']}"}


async def _sembrar_pista(
    settings: Settings, *, duration_ms: int = 150_000
) -> uuid.UUID:
    """Una pista real en el catálogo, con su artista y su álbum."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            return await _insertar_pista(connection, duration_ms=duration_ms)
    finally:
        await engine.dispose()


async def _insertar_pista(
    connection: AsyncConnection, *, duration_ms: int = 150_000
) -> uuid.UUID:
    ahora = datetime.now(timezone.utc)
    artist_id, album_id, track_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, 'Nebula Choir', 'nebula choir', NULL, 1, :now)"
        ),
        {"id": artist_id, "now": ahora},
    )
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
            "release_date, release_type, edition, total_tracks, normalizer_version, "
            "created_at) "
            "VALUES (:id, 'Glass Orbit', 'glass orbit', :artist_id, :fecha, "
            "'album', 'standard', NULL, 1, :now)"
        ),
        {"id": album_id, "artist_id": artist_id, "fecha": date(2021, 6, 1), "now": ahora},
    )
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, 'Halcyon Drift', 'halcyon drift', :artist_id, :duration_ms, NULL, "
            "'original', 'clean', '', NULL, true, :variant, 1, NULL, :now)"
        ),
        {
            "duration_ms": duration_ms,
            "id": track_id,
            "artist_id": artist_id,
            "variant": f"halcyon-drift-{track_id}",
            "now": ahora,
        },
    )
    await connection.execute(
        text(
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "VALUES (:track_id, :artist_id, 'primary', 0)"
        ),
        {"track_id": track_id, "artist_id": artist_id},
    )
    await connection.execute(
        text(
            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
            "VALUES (:album_id, :track_id, 1, 1)"
        ),
        {"album_id": album_id, "track_id": track_id},
    )
    return track_id


async def _retirar_permiso_de_descarga(settings: Settings, cuenta: NewUser) -> None:
    """Le quita `downloads.request`, que el paquete de oyente **sí** incluye.

    Se retira en vez de concederse porque el rol ya lo trae
    (`_LISTENER_PACKAGE`), y porque lo que hay que comprobar es que la ruta
    respeta la retirada: ADR-0006 §1 dice que ese permiso es concedible y
    retirable por usuario, y un oyente al que se le retiró no puede meter
    grabaciones en la pool compartida.
    """
    await _owner_execute(
        settings,
        "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
        "SELECT id, :permission, false, now() FROM app_user WHERE username = :username",
        {"permission": Permission.DOWNLOADS_REQUEST.value, "username": cuenta.username},
    )


# --- Pedir una identificación ----------------------------------------------


async def test_pedir_identificacion_de_una_pista_que_no_existe_da_404(
    test_db_env: Settings,
) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(()))
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))

        respuesta = await client.post(
            f"/api/v1/tracks/{uuid.uuid4()}/resolution", headers=cabeceras
        )

    assert respuesta.status_code == 404
    assert respuesta.json()["code"] == "not_found"


async def test_una_pista_facil_se_resuelve_sola_y_queda_la_identidad(
    test_db_env: Settings,
) -> None:
    """El camino bueno: banda Alta, sin preguntar, y la identidad escrita.

    Es también el control positivo de todo lo demás: si esto no pasara, las
    pruebas de abajo podrían estar aprobando sobre un servicio que no funciona.
    """
    track_id = await _sembrar_pista(test_db_env)
    exacta = CandidateTrack(
        video_id="ccccccccccc",
        title="Halcyon Drift",
        artists=(ArtistRef("Nebula Choir"),),
        album_title="Glass Orbit",
        duration_s=150,
        explicit=False,
        video_type=_OFFICIAL,
    )
    app = create_app(catalog_provider_factory=lambda: _FakeProvider((exacta,)))

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        respuesta = await client.post(
            f"/api/v1/tracks/{track_id}/resolution", headers=cabeceras
        )

    assert respuesta.status_code == 201, respuesta.json()
    cuerpo = respuesta.json()
    assert cuerpo["state"] == "resolved_auto"
    assert cuerpo["needs_your_pick"] is False

    grabaciones = await _owner_rows(
        test_db_env,
        "SELECT video_id, confidence FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert grabaciones == [{"video_id": "ccccccccccc", "confidence": "matched_auto"}]


async def test_pedirla_dos_veces_no_vuelve_a_buscar(test_db_env: Settings) -> None:
    """Pulsar descargar dos veces no puede costar seis llamadas más.

    Y no puede abrir dos preguntas idénticas: el índice único parcial de la
    migración `0014` lo impide en la base, y esta consulta evita llegar hasta
    ahí en el caso normal. Se afirma sobre el **coste** -- las llamadas al
    proveedor -- porque es lo que de verdad se quería evitar.
    """
    track_id = await _sembrar_pista(test_db_env)
    proveedor = _FakeProvider(_ambiguous_candidates())
    app = create_app(catalog_provider_factory=lambda: proveedor)

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        primera = await client.post(
            f"/api/v1/tracks/{track_id}/resolution", headers=cabeceras
        )
        busquedas_tras_la_primera = proveedor.searches
        segunda = await client.post(
            f"/api/v1/tracks/{track_id}/resolution", headers=cabeceras
        )

    assert primera.status_code == 201
    assert primera.json()["needs_your_pick"] is True
    # `200`, no `201`: no se ha creado nada, ya la había.
    assert segunda.status_code == 200
    assert segunda.json()["id"] == primera.json()["id"]
    assert proveedor.searches == busquedas_tras_la_primera, (
        "la segunda petición volvió a buscar en el proveedor"
    )


async def test_sin_el_permiso_de_descarga_no_se_puede_pedir(
    test_db_env: Settings,
) -> None:
    """`downloads.request` retirado, y la ruta lo respeta.

    No es un permiso decorativo: pedir identificar es el primer paso de meter
    una grabación en la pool **compartida** (D-03).
    """
    track_id = await _sembrar_pista(test_db_env)
    cuenta = await _cuenta(test_db_env)
    await _retirar_permiso_de_descarga(test_db_env, cuenta)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(()))

    async with _client(app) as client:
        cabeceras = await _entrar(client, cuenta)
        respuesta = await client.post(
            f"/api/v1/tracks/{track_id}/resolution", headers=cabeceras
        )

    assert respuesta.status_code == 403, respuesta.json()
    # El código, no solo el número (`CR-14`): sin esto, cualquier `403` por
    # cualquier motivo aprobaría la prueba del permiso.
    assert respuesta.json()["code"] == "auth.permission_denied", respuesta.json()


# --- El aislamiento por usuario, que es lo que más importa -------------------


async def _abrir_pregunta(
    client: httpx.AsyncClient, cabeceras: dict[str, str], track_id: uuid.UUID
) -> str:
    respuesta = await client.post(
        f"/api/v1/tracks/{track_id}/resolution", headers=cabeceras
    )
    assert respuesta.status_code == 201, respuesta.json()
    assert respuesta.json()["needs_your_pick"] is True
    return respuesta.json()["id"]


async def test_el_expediente_de_otro_usuario_no_se_puede_leer(
    test_db_env: Settings,
) -> None:
    """D-34, y con su control positivo al lado.

    Sin la segunda mitad, una ruta que respondiera `404` a todo pasaría esta
    prueba sin aislar nada -- que es exactamente el modo de fallo que dejó
    ciegas doce comprobaciones en este proyecto.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates()))

    async with _client(app) as client:
        mias = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, mias, track_id)

        ajenas = await _entrar(client, await _cuenta(test_db_env))
        de_otro = await client.get(f"/api/v1/resolutions/{resolution_id}", headers=ajenas)
        propia = await client.get(f"/api/v1/resolutions/{resolution_id}", headers=mias)

    assert de_otro.status_code == 404
    # Y el mismo cuerpo que una que no existe: ADR-0011 §2 prohíbe distinguir
    # «no existe» de «no es tuya», porque la diferencia le diría a quien prueba
    # identificadores que ha acertado con uno.
    assert de_otro.json()["code"] == "not_found"
    assert propia.status_code == 200, "el dueño tampoco puede leerlo: no se aísla, se rompe"


async def test_no_se_puede_elegir_en_el_expediente_de_otro(
    test_db_env: Settings,
) -> None:
    """La mitad que de verdad importa: leer de otro es una fuga, **escribir** en
    el de otro es afirmar una identidad en la pool compartida en su nombre.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates()))

    async with _client(app) as client:
        mias = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, mias, track_id)

        ajenas = await _entrar(client, await _cuenta(test_db_env))
        intento = await client.post(
            f"/api/v1/resolutions/{resolution_id}/choice",
            headers=ajenas,
            json={"video_id": "aaaaaaaaaaa"},
        )

    assert intento.status_code == 404
    assert intento.json()["code"] == "not_found"
    grabaciones = await _owner_rows(
        test_db_env, "SELECT 1 FROM track_recording WHERE track_id = :id", {"id": track_id}
    )
    assert grabaciones == [], "se escribió una identidad desde el expediente de otro"
    # Y el expediente sigue esperando (`CR-14`): que no se escribiera identidad
    # no demuestra que el intento ajeno no lo tocara de otra forma.
    estado = await _owner_rows(
        test_db_env,
        "SELECT state FROM match_resolution WHERE id = :id",
        {"id": uuid.UUID(resolution_id)},
    )
    assert estado == [{"state": "needs_choice"}]


# --- Elegir ------------------------------------------------------------------


async def test_elegir_confirma_la_identidad_y_deja_rastro(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates()))

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)

        elegida = await client.post(
            f"/api/v1/resolutions/{resolution_id}/choice",
            headers=cabeceras,
            json={"video_id": "bbbbbbbbbbb"},
        )

    assert elegida.status_code == 200, elegida.json()
    assert elegida.json()["state"] == "resolved_manual"
    assert elegida.json()["identity_confirmed"] is True

    grabaciones = await _owner_rows(
        test_db_env,
        "SELECT video_id, confidence FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert grabaciones == [{"video_id": "bbbbbbbbbbb", "confidence": "matched_manual"}]

    entradas = await _owner_rows(
        test_db_env,
        "SELECT action, outcome, resource_type, resource_id, change_summary "
        "FROM audit_event WHERE action = 'matching.resolution.chosen'",
    )
    assert len(entradas) == 1
    assert entradas[0]["outcome"] == "succeeded"
    assert entradas[0]["resource_type"] == "match_resolution"
    assert entradas[0]["resource_id"] == resolution_id
    assert entradas[0]["change_summary"] == {"choice": "confirmed"}
    # Sin el `video_id`: `_check_summary_fact` no admite cadenas libres, que es
    # la guarda de M5b contra colar datos personales en un resumen. El vídeo
    # elegido está en el expediente al que la entrada apunta.
    assert "video_id" not in entradas[0]["change_summary"]


async def test_ninguna_de_estas_no_afirma_ninguna_identidad(
    test_db_env: Settings,
) -> None:
    """§13.3 punto 4, y lo que **no** hace es la mitad del caso.

    Descartar no escribe en `track_recording`: el usuario está diciendo justo
    que ninguna de esas grabaciones es la canción.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates()))

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)

        descartada = await client.post(
            f"/api/v1/resolutions/{resolution_id}/choice", headers=cabeceras, json={}
        )

    assert descartada.status_code == 200, descartada.json()
    assert descartada.json()["state"] == "dismissed"
    assert descartada.json()["identity_confirmed"] is False

    grabaciones = await _owner_rows(
        test_db_env, "SELECT 1 FROM track_recording WHERE track_id = :id", {"id": track_id}
    )
    assert grabaciones == [], "«ninguna de éstas» afirmó una identidad"


async def test_un_video_que_no_esta_entre_los_candidatos_se_rechaza(
    test_db_env: Settings,
) -> None:
    """La guarda que impide que `/choice` escriba cualquier cosa en la pool.

    Sin ella la ruta sería un primitivo para afirmar una identidad arbitraria, y
    la pool es compartida: eso no estropea una biblioteca, estropea la de todos.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates()))

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)

        intento = await client.post(
            f"/api/v1/resolutions/{resolution_id}/choice",
            headers=cabeceras,
            json={"video_id": "zzzzzzzzzzz"},
        )

    assert intento.status_code == 422, intento.json()
    assert intento.json()["code"] == "candidate_not_offered"
    grabaciones = await _owner_rows(
        test_db_env, "SELECT 1 FROM track_recording WHERE track_id = :id", {"id": track_id}
    )
    assert grabaciones == []


async def test_elegir_dos_veces_devuelve_el_estado_real(test_db_env: Settings) -> None:
    """Dos dispositivos con la misma hoja abierta.

    El segundo tiene que poder enseñar lo que de verdad pasó, no un error
    genérico: su pantalla está mirando algo que ya no es verdad. Mientras no
    exista el canal de eventos (D-107, M19), esto es lo único que se lo cuenta.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates()))

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        ruta = f"/api/v1/resolutions/{resolution_id}/choice"

        primera = await client.post(ruta, headers=cabeceras, json={"video_id": "aaaaaaaaaaa"})
        segunda = await client.post(ruta, headers=cabeceras, json={"video_id": "bbbbbbbbbbb"})

    assert primera.status_code == 200
    assert segunda.status_code == 409, segunda.json()
    assert segunda.json()["code"] == "not_pending"
    assert segunda.json()["state"] == "resolved_manual"

    grabaciones = await _owner_rows(
        test_db_env,
        "SELECT video_id FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert grabaciones == [{"video_id": "aaaaaaaaaaa"}], (
        "la segunda elección pisó la identidad que afirmó la primera"
    )


# --- Lo que el expediente enseña -------------------------------------------


async def test_el_expediente_trae_banda_y_degradaciones_y_los_descartados_aparte(
    test_db_env: Settings,
) -> None:
    """D-110 puntos 1 y 4, y la invariante 4.

    La banda y las degradaciones porque son lo que la pantalla enseña en vez de
    un porcentaje (D-33). El desglose porque la decisión tiene que ser
    reproducible desde lo guardado. Y los descartados **en su propia lista**,
    porque la pantalla los pone tras un desplegable y mezclarlos obligaría al
    cliente a filtrar para pintar.
    """
    track_id = await _sembrar_pista(test_db_env)
    rechazable = CandidateTrack(
        video_id="ddddddddddd",
        title="Otra Canción Que No Es",
        artists=(ArtistRef("Nebula Choir"),),
        duration_s=150,
        video_type=_OFFICIAL,
    )
    candidatos = _ambiguous_candidates() + (rechazable,)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(candidatos))

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        expediente = (
            await client.get(f"/api/v1/resolutions/{resolution_id}", headers=cabeceras)
        ).json()

    assert expediente["state"] == "needs_choice"
    assert expediente["track_id"] == str(track_id)
    assert expediente["target"]["title"] == "Halcyon Drift"

    assert len(expediente["candidates"]) == 2
    primero = expediente["candidates"][0]
    assert primero["band"] in {"medium", "low"}
    assert primero["degradations"], "sin degradaciones no habría por qué preguntar"
    assert primero["breakdown"]["title_core"] == 30
    assert primero["is_official_audio"] is False
    assert primero["discard_reason"] is None

    assert len(expediente["discarded"]) == 1
    assert expediente["discarded"][0]["discard_reason"] == "title_mismatch"

    # Y ninguna de las dos listas trae un porcentaje presentable (D-33).
    for candidato in expediente["candidates"] + expediente["discarded"]:
        assert "confidence_percent" not in candidato
        assert "percent" not in candidato


# --- F1 y F3 de la auditoría de seguridad -----------------------------------


def _exact_candidate(video_id: str) -> CandidateTrack:
    """Una coincidencia perfecta: resuelve sola, en banda Alta."""
    return CandidateTrack(
        video_id=video_id,
        title="Halcyon Drift",
        artists=(ArtistRef("Nebula Choir"),),
        album_title="Glass Orbit",
        duration_s=150,
        explicit=False,
        video_type=_OFFICIAL,
    )


async def test_una_eleccion_manual_sobrevive_a_una_resolucion_automatica(
    test_db_env: Settings,
) -> None:
    """**F1**, y es el caso que más importa de toda la delta.

    `record_confirmed_match` hacía `ON CONFLICT DO UPDATE` sin condición, y
    `request` solo cortaba si había un expediente **pendiente**. Como 28 de cada
    30 pistas se resuelven solas, casi nunca hay pendiente: cada nuevo
    `POST /resolution` volvía a resolver y sobreescribía la identidad.

    Resultado medido antes del arreglo: un `matched_manual` que una persona
    revisó quedaba degradado a `matched_auto` apuntando a lo que YouTube Music
    devolviera ese día. Cualquier usuario deshacía la revisión de otro pulsando
    descargar otra vez, en la pool **compartida** (D-03) y sin dejar rastro.
    """
    track_id = await _sembrar_pista(test_db_env)
    proveedor = _FakeProvider(_ambiguous_candidates())
    app = create_app(catalog_provider_factory=lambda: proveedor)

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        elegida = await client.post(
            f"/api/v1/resolutions/{resolution_id}/choice",
            headers=cabeceras,
            json={"video_id": "bbbbbbbbbbb"},
        )
        assert elegida.status_code == 200, elegida.json()

        # Y ahora alguien vuelve a pulsar descargar. El proveedor devolvería
        # otra grabación perfecta, que antes del arreglo habría ganado.
        proveedor_nuevo = _FakeProvider((_exact_candidate("ccccccccccc"),))
        app2 = create_app(catalog_provider_factory=lambda: proveedor_nuevo)
        async with _client(app2) as client2:
            cabeceras2 = await _entrar(client2, await _cuenta(test_db_env))
            segunda = await client2.post(
                f"/api/v1/tracks/{track_id}/resolution", headers=cabeceras2
            )

    assert segunda.status_code == 200, segunda.json()
    grabaciones = await _owner_rows(
        test_db_env,
        "SELECT video_id, confidence FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert grabaciones == [
        {"video_id": "bbbbbbbbbbb", "confidence": "matched_manual"}
    ], "una conjetura automática pisó la decisión de una persona"
    assert proveedor_nuevo.searches == 0, (
        "volvió a buscar en el proveedor una pista ya identificada"
    )


async def test_la_afirmacion_automatica_deja_rastro(test_db_env: Settings) -> None:
    """**F1**, la otra mitad.

    El camino automático escribía en la pool global **sin ninguna entrada de
    auditoría**, y es el más frecuente. El razonamiento de `choose` --«afirmar
    una identidad sobre la pool global es una acción cuya evidencia es el
    punto»-- valía igual aquí y no se había aplicado.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider((_exact_candidate("ddddddddddd"),))
    )

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        respuesta = await client.post(
            f"/api/v1/tracks/{track_id}/resolution", headers=cabeceras
        )

    assert respuesta.status_code == 201, respuesta.json()
    entradas = await _owner_rows(
        test_db_env,
        "SELECT action, outcome, change_summary FROM audit_event "
        "WHERE action = 'matching.identity.asserted'",
    )
    assert len(entradas) == 1, "la afirmación automática no dejó rastro"
    assert entradas[0]["outcome"] == "succeeded"
    assert entradas[0]["change_summary"] == {"choice": "automatic"}


async def test_una_afirmacion_rechazada_por_precedencia_no_deja_rastro(
    test_db_env: Settings,
) -> None:
    """El control negativo de la anterior, y no es formalismo.

    Si se auditara siempre que se intenta afirmar, el rastro diría que se
    escribió en la pool algo que la precedencia rechazó. Un rastro de lo que no
    pasó es peor que no tener rastro: hace perder el tiempo a quien investigue.
    """
    track_id = await _sembrar_pista(test_db_env)
    # Identidad humana puesta a mano, como si M24a o una elección anterior.
    await _owner_execute(
        test_db_env,
        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
        "VALUES (gen_random_uuid(), :track_id, 'eeeeeeeeeee', 'matched_manual')",
        {"track_id": track_id},
    )
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider((_exact_candidate("fffffffffff"),))
    )

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        await client.post(f"/api/v1/tracks/{track_id}/resolution", headers=cabeceras)

    entradas = await _owner_rows(
        test_db_env,
        "SELECT 1 FROM audit_event WHERE action = 'matching.identity.asserted'",
    )
    assert entradas == [], "auditó una afirmación que la precedencia rechazó"
    grabaciones = await _owner_rows(
        test_db_env,
        "SELECT video_id FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert grabaciones == [{"video_id": "eeeeeeeeeee"}]


async def test_queda_registrado_cual_de_los_candidatos_se_eligio(
    test_db_env: Settings,
) -> None:
    """**F3**: la invariante 4 estaba rota justo en el camino humano.

    El expediente guarda **todos** los candidatos, y el elegido
    automáticamente se reconoce por `rank = 0`; pero en una elección manual el
    `rank` lo puso el resolvedor, no la persona. Así que el único sitio donde
    vivía el vídeo elegido a mano era `track_recording.video_id`, una fila
    mutable: con tres candidatos y una entrada que dice `confirmed`, no se podía
    reconstruir cuál eligió el usuario si la pool se había sobreescrito.

    Se afirma leyendo **solo** `match_resolution`, sin mirar la pool, porque es
    justo eso lo que tenía que pasar a ser posible.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        await client.post(
            f"/api/v1/resolutions/{resolution_id}/choice",
            headers=cabeceras,
            json={"video_id": "bbbbbbbbbbb"},
        )

    filas = await _owner_rows(
        test_db_env,
        "SELECT state, chosen_video_id FROM match_resolution WHERE id = :id",
        {"id": resolution_id},
    )
    assert filas == [
        {"state": "resolved_manual", "chosen_video_id": "bbbbbbbbbbb"}
    ]


async def test_un_descarte_no_registra_ningun_elegido(
    test_db_env: Settings,
) -> None:
    """El complemento de la anterior. «Ninguna de éstas» deja `NULL`, que es lo
    correcto: no se eligió ninguno, y poner el primero «por rellenar» sería
    inventar una decisión que nadie tomó.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        await client.post(
            f"/api/v1/resolutions/{resolution_id}/choice", headers=cabeceras, json={}
        )

    filas = await _owner_rows(
        test_db_env,
        "SELECT state, chosen_video_id FROM match_resolution WHERE id = :id",
        {"id": resolution_id},
    )
    assert filas == [{"state": "dismissed", "chosen_video_id": None}]


# --- CR-14: el permiso también en las otras dos rutas ----------------------


@pytest.mark.parametrize("ruta", ["leer", "elegir"])
async def test_sin_permiso_tampoco_se_lee_ni_se_elige(
    test_db_env: Settings, ruta: str
) -> None:
    """El módulo afirma que **las tres** rutas exigen `downloads.request`, y
    solo una lo tenía probado: borrar el `requires_permission` de las otras dos
    no rompía nada (`CR-14`).
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )

    async with _client(app) as client:
        duenno = await _cuenta(test_db_env)
        cabeceras = await _entrar(client, duenno)
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)

        # El mismo usuario, pero ya sin el permiso: así se comprueba el permiso
        # y no el aislamiento, que es otra prueba.
        await _retirar_permiso_de_descarga(test_db_env, duenno)
        sin_permiso = await _entrar(client, duenno)

        respuesta = (
            await client.get(
                f"/api/v1/resolutions/{resolution_id}", headers=sin_permiso
            )
            if ruta == "leer"
            else await client.post(
                f"/api/v1/resolutions/{resolution_id}/choice",
                headers=sin_permiso,
                json={"video_id": "aaaaaaaaaaa"},
            )
        )

    assert respuesta.status_code == 403, respuesta.json()
    assert respuesta.json()["code"] == "auth.permission_denied"


# --- CR-13: el objetivo se construye bien desde el catálogo ----------------


async def test_la_duracion_se_redondea_no_se_trunca(test_db_env: Settings) -> None:
    """**CR-13.** El margen de «coincide con exactitud» son 3 segundos (§13.1),
    así que truncar en vez de redondear se come un tercio de él y provoca
    degradaciones que el motor no merece.

    Es el mismo tipo de fallo que §14.2 de `m11-matching.md` acaba de costar:
    allí los segundos mal escritos a mano hicieron creer que el motor fallaba.
    """
    track_id = await _sembrar_pista(test_db_env, duration_ms=150_600)
    source = MatchTargetSource(
        create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    )

    target = await source.target_for(track_id)

    assert target.duration_s == 151, "se truncó en vez de redondear"


async def test_una_pista_fusionada_no_se_puede_resolver(
    test_db_env: Settings,
) -> None:
    """**CR-13.** `merged_into_id` convierte la pista en inexistente para esto, y
    nada lo comprobaba.

    Una pista fusionada ya no es una identidad que se pueda resolver (ADR-0001
    §9): resolverla escribiría una grabación para una identidad que el catálogo
    ya declaró duplicada.
    """
    superviviente = await _sembrar_pista(test_db_env)
    fusionada = await _sembrar_pista(test_db_env)
    await _owner_execute(
        test_db_env,
        "UPDATE track SET merged_into_id = :otra WHERE id = :id",
        {"otra": superviviente, "id": fusionada},
    )
    source = MatchTargetSource(
        create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    )

    with pytest.raises(UnknownTrackError):
        await source.target_for(fusionada)


async def test_explicitness_desconocida_llega_como_none(
    test_db_env: Settings,
) -> None:
    """**CR-13.** `unknown` tiene que ser `None`, no `False`.

    §13.2 degrada el **desacuerdo** explicit/clean. Un `False` inventado
    convertiría «no se sabe» en un desacuerdo con cualquier candidato explícito,
    y la pista se quedaría preguntando para siempre por un dato que nadie tiene.
    El comentario del SQL lo dice; esto lo comprueba.
    """
    track_id = await _sembrar_pista(test_db_env)
    await _owner_execute(
        test_db_env,
        "UPDATE track SET explicitness = 'unknown' WHERE id = :id",
        {"id": track_id},
    )
    source = MatchTargetSource(
        create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    )

    target = await source.target_for(track_id)

    assert target.explicit is None, "«no se sabe» llegó como «no explícito»"


# --- CR-6: la carrera de verdad, que no tenia prueba -----------------------


async def test_dos_elecciones_a_la_vez_solo_dejan_una(
    test_db_env: Settings,
) -> None:
    """La condicion `state = :pending` del UPDATE, ejercitada de verdad.

    `test_elegir_dos_veces_devuelve_el_estado_real` no la toca: la segunda
    llamada se para antes, en la comprobacion de `is_pending`. Asi que la capa
    que de verdad impide que dos elecciones se pisen era **la unica no
    probada**, y un comentario afirmaba lo contrario (`CR-6`).

    Aqui la carrera se fuerza: se cambia el estado **por fuera**, con el rol
    propietario, entre la lectura del expediente y la escritura. Es lo que pasa
    cuando dos dispositivos eligen a la vez, y lo que tiene que ocurrir es que
    la transaccion se deshaga entera -- incluida la identidad que acababa de
    afirmarse -- y el cliente reciba el estado real.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)

        # El otro dispositivo gana la carrera justo ahora.
        await _owner_execute(
            test_db_env,
            "UPDATE match_resolution SET state = 'resolved_manual', "
            "chosen_video_id = 'aaaaaaaaaaa' WHERE id = :id",
            {"id": uuid.UUID(resolution_id)},
        )

        tardia = await client.post(
            f"/api/v1/resolutions/{resolution_id}/choice",
            headers=cabeceras,
            json={"video_id": "bbbbbbbbbbb"},
        )

    assert tardia.status_code == 409, tardia.json()
    assert tardia.json()["code"] == "not_pending"
    assert tardia.json()["state"] == "resolved_manual"

    # Y lo que de verdad importa: la identidad que la transaccion tardia iba a
    # afirmar **no quedo escrita**. Sin el rollback, la pool compartida se
    # habria quedado con la grabacion del que perdio.
    grabaciones = await _owner_rows(
        test_db_env,
        "SELECT video_id FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert grabaciones == [], "la eleccion que perdio la carrera escribio igual"
    filas = await _owner_rows(
        test_db_env,
        "SELECT chosen_video_id FROM match_resolution WHERE id = :id",
        {"id": uuid.UUID(resolution_id)},
    )
    assert filas == [{"chosen_video_id": "aaaaaaaaaaa"}], "piso la eleccion del otro"


# --- Lo que la verificacion por mutacion destapo sin probar ------------------


async def test_una_descartada_se_puede_elegir_a_mano(test_db_env: Settings) -> None:
    """**CR-2**, y es el requisito, no una concesion.

    §5.2 lo dice con todas las letras: «un candidato bloqueado por palabra
    negativa sigue siendo elegible a mano». El desplegable de descartadas existe
    **para el caso en que el filtro se equivoco**, y si el servidor las rechaza
    con un 422 ese caso no tiene salida.
    """
    track_id = await _sembrar_pista(test_db_env)
    rechazable = CandidateTrack(
        video_id="ddddddddddd",
        title="Otra Cancion Que No Es",
        artists=(ArtistRef("Nebula Choir"),),
        duration_s=150,
        video_type=_OFFICIAL,
    )
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(
            _ambiguous_candidates() + (rechazable,)
        )
    )

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        expediente = (
            await client.get(f"/api/v1/resolutions/{resolution_id}", headers=cabeceras)
        ).json()
        assert [c["video_id"] for c in expediente["discarded"]] == ["ddddddddddd"]

        elegida = await client.post(
            f"/api/v1/resolutions/{resolution_id}/choice",
            headers=cabeceras,
            json={"video_id": "ddddddddddd"},
        )

    assert elegida.status_code == 200, elegida.json()
    grabaciones = await _owner_rows(
        test_db_env,
        "SELECT video_id, confidence FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert grabaciones == [
        {"video_id": "ddddddddddd", "confidence": "matched_manual"}
    ]


async def test_un_video_de_otro_expediente_sigue_rechazandose(
    test_db_env: Settings,
) -> None:
    """El control negativo de la anterior, y sin el «aceptar todo» pasaria.

    Lo que la guarda protege no es que el filtro duro tenga razon: es que nadie
    afirme un `video_id` **ajeno a su propio expediente**. Eso no cambia.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        intento = await client.post(
            f"/api/v1/resolutions/{resolution_id}/choice",
            headers=cabeceras,
            json={"video_id": "zzzzzzzzzzz"},
        )

    assert intento.status_code == 422
    assert intento.json()["code"] == "candidate_not_offered"


async def test_un_tipo_de_video_desconocido_no_se_dice_que_es_un_video(
    test_db_env: Settings,
) -> None:
    """**CR-3**: `null` tiene que llegar como `null`.

    El contrato del proveedor declara `video_type` opcional. Colapsarlo con un
    `==` hacia que «el proveedor no lo dijo» llegara como «no es audio oficial»,
    y la pantalla pintaba «Video» para una grabacion de tipo desconocido. Es el
    patron de S5: la capa de arriba prometiendo lo que la de abajo destruyo.
    """
    track_id = await _sembrar_pista(test_db_env)
    sin_tipo = CandidateTrack(
        video_id="eeeeeeeeeee",
        title="Halcyon Drift",
        artists=(ArtistRef("Nebula Choir"),),
        album_title="Glass Orbit",
        # Desviada lo justo para que degrade por duracion y haya que
        # preguntar: sin ninguna degradacion resolveria sola y no habria
        # expediente que leer. Lo que se mide es el tipo, no la duracion.
        duration_s=158,
        video_type=None,
    )
    app = create_app(catalog_provider_factory=lambda: _FakeProvider((sin_tipo,)))

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        expediente = (
            await client.get(f"/api/v1/resolutions/{resolution_id}", headers=cabeceras)
        ).json()

    assert expediente["candidates"][0]["is_official_audio"] is None


async def test_el_limite_por_usuario_corta_antes_de_agotar_el_proveedor(
    test_db_env: Settings,
) -> None:
    """**F2**: la ruta mas cara del servidor no tenia limite.

    Un usuario autenticado en bucle encolaba peticiones sin tope en el semaforo
    del proveedor -- cuatro hilos por proceso --, asi que la descarga de
    cualquier otro usuario esperaba detras, y ademas escribia un expediente por
    intento en una tabla que la aplicacion no puede purgar.

    Se afirma el `429`, el `Retry-After` y que el proveedor **deja de recibir
    llamadas**, que es lo que de verdad se protege.
    """
    track_id = await _sembrar_pista(test_db_env)
    proveedor = _FakeProvider(())
    app = create_app(catalog_provider_factory=lambda: proveedor)

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        respuestas = []
        llamadas_al_cortar = None
        for _ in range(12):
            respuesta = await client.post(
                f"/api/v1/tracks/{track_id}/resolution", headers=cabeceras
            )
            respuestas.append(respuesta)
            if respuesta.status_code == 429 and llamadas_al_cortar is None:
                llamadas_al_cortar = proveedor.searches

    cortadas = [r for r in respuestas if r.status_code == 429]
    assert cortadas, "nada corto: 12 identificaciones seguidas pasaron enteras"
    assert cortadas[0].json()["code"] == "rate_limited"
    assert int(cortadas[0].headers["Retry-After"]) >= 1
    # Lo que de verdad se protege: desde el primer corte, el proveedor no
    # vuelve a recibir ni una llamada. Se compara contra el contador del momento
    # del corte y no contra un numero escrito a mano, que seria una cuenta que
    # cambia con cada estante que se añada.
    assert proveedor.searches == llamadas_al_cortar, (
        "el proveedor recibio llamadas de peticiones ya cortadas"
    )


# --- M7 S4 (1/2): los video_id ocupados por otra pista ----------------------


async def _ocupar(settings: Settings, video_id: str) -> uuid.UUID:
    """Hace que otra pista del catálogo tenga identidad confirmada con `video_id`."""
    otra = await _sembrar_pista(settings)
    await _owner_execute(
        settings,
        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
        "VALUES (:id, :track_id, :video_id, 'matched_auto')",
        {"id": uuid.uuid4(), "track_id": otra, "video_id": video_id},
    )
    return otra


async def _pedir(
    client: httpx.AsyncClient, cabeceras: dict[str, str], track_id: uuid.UUID
) -> httpx.Response:
    return await client.post(
        f"/api/v1/tracks/{track_id}/resolution", headers=cabeceras
    )


async def test_un_candidato_ocupado_por_otra_pista_no_se_elige_y_queda_registrado(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    await _ocupar(test_db_env, "aaaaaaaaaaa")
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        respuesta = await _pedir(client, cabeceras, track_id)

    assert respuesta.status_code == 201, respuesta.json()
    assert respuesta.json()["state"] == "needs_choice"
    filas = await _owner_rows(
        test_db_env,
        "SELECT video_id, discard_reason, score IS NOT NULL AS has_score "
        "FROM match_candidate WHERE resolution_id = :id ORDER BY video_id",
        {"id": uuid.UUID(respuesta.json()["id"])},
    )
    assert filas == [
        {"video_id": "aaaaaaaaaaa", "discard_reason": "taken_by_other_track", "has_score": True},
        {"video_id": "bbbbbbbbbbb", "discard_reason": None, "has_score": True},
    ]


async def test_todos_los_candidatos_ocupados_da_no_candidates(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    await _ocupar(test_db_env, "aaaaaaaaaaa")
    await _ocupar(test_db_env, "bbbbbbbbbbb")
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        respuesta = await _pedir(client, cabeceras, track_id)

    assert respuesta.status_code == 201, respuesta.json()
    assert respuesta.json()["state"] == "no_candidates"
    assert await _owner_rows(
        test_db_env, "SELECT 1 FROM track_recording WHERE track_id = :id", {"id": track_id}
    ) == []


async def test_un_pendiente_cuyos_candidatos_se_ocuparon_caduca_y_se_resuelve_de_nuevo(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        antigua = await _abrir_pregunta(client, cabeceras, track_id)
        await _ocupar(test_db_env, "aaaaaaaaaaa")
        await _ocupar(test_db_env, "bbbbbbbbbbb")
        nueva = await _pedir(client, cabeceras, track_id)

    assert nueva.status_code == 201, nueva.json()
    assert nueva.json()["id"] != antigua
    assert nueva.json()["state"] == "no_candidates"
    estados = await _owner_rows(
        test_db_env,
        "SELECT id::text AS id, state FROM match_resolution WHERE track_id = :id",
        {"id": track_id},
    )
    assert {fila["id"]: fila["state"] for fila in estados} == {
        antigua: "expired",
        nueva.json()["id"]: "no_candidates",
    }
    registrados = await _owner_rows(
        test_db_env,
        "SELECT video_id, discard_reason FROM match_candidate "
        "WHERE resolution_id = :id ORDER BY video_id",
        {"id": uuid.UUID(nueva.json()["id"])},
    )
    assert registrados == [
        {"video_id": "aaaaaaaaaaa", "discard_reason": "taken_by_other_track"},
        {"video_id": "bbbbbbbbbbb", "discard_reason": "taken_by_other_track"},
    ]


async def test_un_pendiente_con_algun_elegible_se_devuelve_como_siempre(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    proveedor = _FakeProvider(_ambiguous_candidates())
    app = create_app(catalog_provider_factory=lambda: proveedor)

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        antigua = await _abrir_pregunta(client, cabeceras, track_id)
        await _ocupar(test_db_env, "aaaaaaaaaaa")
        busquedas = proveedor.searches
        otra_vez = await _pedir(client, cabeceras, track_id)

    assert otra_vez.status_code == 200, otra_vez.json()
    assert otra_vez.json()["id"] == antigua
    assert proveedor.searches == busquedas
    estado = await _owner_rows(
        test_db_env, "SELECT state FROM match_resolution WHERE id = :id",
        {"id": uuid.UUID(antigua)},
    )
    assert estado == [{"state": "needs_choice"}]


async def test_caducar_no_toca_un_expediente_que_ya_no_esta_pendiente(
    test_db_env: Settings,
) -> None:
    """La guarda `state = 'needs_choice'` del UPDATE, sin carrera que forzar."""
    from melora.matching import store

    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = uuid.UUID(await _abrir_pregunta(client, cabeceras, track_id))
    await _owner_execute(
        test_db_env,
        "UPDATE match_resolution SET state = 'dismissed' WHERE id = :id",
        {"id": resolution_id},
    )

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            caducado = await store.expire_pending(connection, resolution_id)
    finally:
        await engine.dispose()

    assert caducado is False
    assert await _owner_rows(
        test_db_env, "SELECT state FROM match_resolution WHERE id = :id",
        {"id": resolution_id},
    ) == [{"state": "dismissed"}]


# --- M7 S4 (2/2): la carrera del indice unico (ADR-0020 §4.1.3) -------------


class _RacingProvider(_FakeProvider):
    """Al ser llamado por primera vez, otra pista ocupa estos `video_id`.

    La lectura previa de `request` ya ocurrio (fase 1) y la escritura aun no
    (fase 3): la ventana de la carrera es exactamente la fase 2.
    """

    def __init__(
        self, tracks: tuple[CandidateTrack, ...], settings: Settings, occupy: tuple[str, ...]
    ) -> None:
        super().__init__(tracks)
        self._settings = settings
        self._occupy = occupy

    async def search_tracks(
        self, query: str, *, limit: int, kind: SearchKind = SearchKind.SONGS
    ) -> tuple[CandidateTrack, ...]:
        if self.searches == 0:
            for video_id in self._occupy:
                await _ocupar(self._settings, video_id)
        return await super().search_tracks(query, limit=limit, kind=kind)


def _trio() -> tuple[CandidateTrack, ...]:
    """Tres grabaciones perfectas e identicas: todas Alta, todas pasan la guarda."""
    return tuple(_exact_candidate(video_id) for video_id in ("vvvvvvvvvvv", "wwwwwwwwwww", "xxxxxxxxxxx"))


async def _audit_asserted(settings: Settings) -> list[dict]:
    return await _owner_rows(
        settings,
        "SELECT 1 FROM audit_event WHERE action = 'matching.identity.asserted'",
    )


async def _expedientes(settings: Settings, track_id: uuid.UUID) -> list[dict]:
    return await _owner_rows(
        settings,
        "SELECT state, chosen_video_id FROM match_resolution WHERE track_id = :id",
        {"id": track_id},
    )


async def _descartes(settings: Settings, resolution_id: str) -> dict[str, str | None]:
    filas = await _owner_rows(
        settings,
        "SELECT video_id, discard_reason FROM match_candidate WHERE resolution_id = :id",
        {"id": uuid.UUID(resolution_id)},
    )
    return {fila["video_id"]: fila["discard_reason"] for fila in filas}


async def test_choque_de_v_confirma_w_en_el_segundo_intento_sin_volver_al_proveedor(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    proveedor = _RacingProvider(_trio(), test_db_env, ("vvvvvvvvvvv",))
    app = create_app(catalog_provider_factory=lambda: proveedor)
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        respuesta = await _pedir(client, cabeceras, track_id)
        busquedas_tras_pedir = proveedor.searches

    assert respuesta.status_code == 201, respuesta.json()
    assert respuesta.json()["state"] == "resolved_auto"
    # Dos estantes (top y songs) = una identificacion; un segundo intento no suma.
    assert busquedas_tras_pedir == 2
    assert await _expedientes(test_db_env, track_id) == [
        {"state": "resolved_auto", "chosen_video_id": "wwwwwwwwwww"}
    ], "el expediente del primer intento (con v) no desaparecio"
    grabaciones = await _owner_rows(
        test_db_env,
        "SELECT video_id FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert grabaciones == [{"video_id": "wwwwwwwwwww"}]
    descartes = await _descartes(test_db_env, respuesta.json()["id"])
    assert descartes["vvvvvvvvvvv"] == "taken_by_other_track"
    assert descartes["wwwwwwwwwww"] is None
    assert len(await _audit_asserted(test_db_env)) == 1


async def test_choque_de_v_y_de_w_deja_una_pregunta_forzada_sin_5xx(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    proveedor = _RacingProvider(
        _trio(), test_db_env, ("vvvvvvvvvvv", "wwwwwwwwwww")
    )
    app = create_app(catalog_provider_factory=lambda: proveedor)
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        respuesta = await _pedir(client, cabeceras, track_id)

    assert respuesta.status_code == 201, respuesta.json()
    # x esta en Alta y pasaria la guarda: la salida es forzada a no automatica.
    assert respuesta.json()["state"] == "needs_choice"
    assert await _expedientes(test_db_env, track_id) == [
        {"state": "needs_choice", "chosen_video_id": None}
    ]
    descartes = await _descartes(test_db_env, respuesta.json()["id"])
    assert descartes == {
        "vvvvvvvvvvv": "taken_by_other_track",
        "wwwwwwwwwww": "taken_by_other_track",
        "xxxxxxxxxxx": None,
    }
    assert await _owner_rows(
        test_db_env, "SELECT 1 FROM track_recording WHERE track_id = :id", {"id": track_id}
    ) == []
    assert await _audit_asserted(test_db_env) == [], "audito una afirmacion no hecha"


async def test_choque_de_v_y_de_w_sin_mas_elegibles_da_no_candidates(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    dos = _trio()[:2]
    proveedor = _RacingProvider(dos, test_db_env, ("vvvvvvvvvvv", "wwwwwwwwwww"))
    app = create_app(catalog_provider_factory=lambda: proveedor)
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        respuesta = await _pedir(client, cabeceras, track_id)

    assert respuesta.status_code == 201, respuesta.json()
    assert respuesta.json()["state"] == "no_candidates"
    assert [e["state"] for e in await _expedientes(test_db_env, track_id)] == [
        "no_candidates"
    ]
    descartes = await _descartes(test_db_env, respuesta.json()["id"])
    assert descartes == {
        "vvvvvvvvvvv": "taken_by_other_track",
        "wwwwwwwwwww": "taken_by_other_track",
    }
    assert await _audit_asserted(test_db_env) == []


async def test_choque_de_v_con_recalculo_no_automatico_se_escribe_directo(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    degradada = _ambiguous_candidates()[1]  # bbbbbbbbbbb, sin audio oficial
    proveedor = _RacingProvider(
        (_exact_candidate("vvvvvvvvvvv"), degradada), test_db_env, ("vvvvvvvvvvv",)
    )
    app = create_app(catalog_provider_factory=lambda: proveedor)
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        respuesta = await _pedir(client, cabeceras, track_id)

    assert respuesta.status_code == 201, respuesta.json()
    assert respuesta.json()["state"] == "needs_choice"
    assert await _expedientes(test_db_env, track_id) == [
        {"state": "needs_choice", "chosen_video_id": None}
    ]
    descartes = await _descartes(test_db_env, respuesta.json()["id"])
    assert descartes == {"vvvvvvvvvvv": "taken_by_other_track", "bbbbbbbbbbb": None}
    assert await _audit_asserted(test_db_env) == []


# --- M7 S5 (1/2): elegir una version ocupada (ADR-0020 §4.1.4) ---------------

_CODIGO_VERSION_OCUPADA = "version_taken_by_other_track"


async def _elegir(
    client: httpx.AsyncClient,
    cabeceras: dict[str, str],
    resolution_id: str,
    video_id: str,
) -> httpx.Response:
    return await client.post(
        f"/api/v1/resolutions/{resolution_id}/choice",
        headers=cabeceras,
        json={"video_id": video_id},
    )


async def _sin_rastro_de_eleccion(settings: Settings, track_id: uuid.UUID) -> None:
    assert await _owner_rows(
        settings, "SELECT 1 FROM track_recording WHERE track_id = :id", {"id": track_id}
    ) == [], "se escribio una identidad para una version ocupada"
    assert await _owner_rows(
        settings, "SELECT 1 FROM audit_event WHERE action = 'matching.resolution.chosen'"
    ) == [], "se audito una eleccion que no se confirmo"


async def _estado_de(settings: Settings, resolution_id: str) -> str:
    filas = await _owner_rows(
        settings,
        "SELECT state FROM match_resolution WHERE id = :id",
        {"id": uuid.UUID(resolution_id)},
    )
    return filas[0]["state"]


async def test_elegir_una_version_guardada_como_ocupada_da_el_error_nuevo(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    await _ocupar(test_db_env, "aaaaaaaaaaa")
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        respuesta = await _elegir(client, cabeceras, resolution_id, "aaaaaaaaaaa")

    assert respuesta.status_code == 409, respuesta.json()
    assert respuesta.json()["code"] == _CODIGO_VERSION_OCUPADA
    assert respuesta.json()["state"] == "needs_choice"
    assert await _estado_de(test_db_env, resolution_id) == "needs_choice"
    await _sin_rastro_de_eleccion(test_db_env, track_id)


async def test_elegir_una_version_ocupada_despues_de_guardarse_da_el_error_nuevo(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        await _ocupar(test_db_env, "aaaaaaaaaaa")
        respuesta = await _elegir(client, cabeceras, resolution_id, "aaaaaaaaaaa")

    assert respuesta.status_code == 409, respuesta.json()
    assert respuesta.json()["code"] == _CODIGO_VERSION_OCUPADA
    assert respuesta.json()["state"] == "needs_choice"
    assert await _estado_de(test_db_env, resolution_id) == "needs_choice"
    await _sin_rastro_de_eleccion(test_db_env, track_id)


async def test_la_carrera_al_confirmar_da_el_error_nuevo_y_no_un_5xx(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La fila ajena aparece tras la lectura de ocupados y antes de confirmar."""
    from melora.matching import store

    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    real = store.occupied_video_ids
    llamadas = 0

    async def lectura_y_carrera(connection, **resto):
        nonlocal llamadas
        ocupados = await real(connection, **resto)
        llamadas += 1
        if llamadas == 1:
            await _ocupar(test_db_env, "bbbbbbbbbbb")
        return ocupados

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        monkeypatch.setattr(store, "occupied_video_ids", lectura_y_carrera)
        respuesta = await _elegir(client, cabeceras, resolution_id, "bbbbbbbbbbb")

    assert respuesta.status_code == 409, respuesta.json()
    assert respuesta.json()["code"] == _CODIGO_VERSION_OCUPADA
    # Queda aaaaaaaaaaa por elegir.
    assert respuesta.json()["state"] == "needs_choice"
    assert await _estado_de(test_db_env, resolution_id) == "needs_choice"
    await _sin_rastro_de_eleccion(test_db_env, track_id)


async def test_si_era_el_ultimo_elegible_el_expediente_caduca_y_el_error_lo_dice(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.matching import store

    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    real = store.occupied_video_ids
    llamadas = 0

    async def lectura_y_carrera(connection, **resto):
        nonlocal llamadas
        ocupados = await real(connection, **resto)
        llamadas += 1
        if llamadas == 1:
            await _ocupar(test_db_env, "bbbbbbbbbbb")
        return ocupados

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        await _ocupar(test_db_env, "aaaaaaaaaaa")
        monkeypatch.setattr(store, "occupied_video_ids", lectura_y_carrera)
        respuesta = await _elegir(client, cabeceras, resolution_id, "bbbbbbbbbbb")

    assert respuesta.status_code == 409, respuesta.json()
    assert respuesta.json()["code"] == _CODIGO_VERSION_OCUPADA
    assert respuesta.json()["state"] == "expired"
    assert await _estado_de(test_db_env, resolution_id) == "expired"
    await _sin_rastro_de_eleccion(test_db_env, track_id)


async def test_una_fila_guardada_como_ocupada_nunca_es_elegible_aunque_ya_no_lo_este(
    test_db_env: Settings,
) -> None:
    """Excepcion a CR-2: `taken_by_other_track` no se elige a mano.

    El `video_id` no tiene `track_recording` de nadie hoy, asi que ni la lectura
    de ocupados ni el indice unico lo frenan: solo lo frena el motivo guardado.
    """
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        await _owner_execute(
            test_db_env,
            "UPDATE match_candidate SET discard_reason = 'taken_by_other_track' "
            "WHERE resolution_id = :id AND video_id = 'aaaaaaaaaaa'",
            {"id": uuid.UUID(resolution_id)},
        )
        respuesta = await _elegir(client, cabeceras, resolution_id, "aaaaaaaaaaa")

    assert respuesta.status_code == 409, respuesta.json()
    assert respuesta.json()["code"] == _CODIGO_VERSION_OCUPADA
    assert respuesta.json()["state"] == "needs_choice"
    assert await _estado_de(test_db_env, resolution_id) == "needs_choice"
    await _sin_rastro_de_eleccion(test_db_env, track_id)


async def test_una_version_ya_ocupada_se_frena_antes_de_intentar_escribir(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La lectura previa frena la eleccion; el indice unico es solo la red.

    El resultado visible es el mismo con o sin la lectura, asi que se observa
    que `record_confirmed_match` no llega a llamarse.
    """
    from melora.matching import store

    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    real = store.record_confirmed_match
    intentos = 0

    async def espia(*args, **kwargs):
        nonlocal intentos
        intentos += 1
        return await real(*args, **kwargs)

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        await _ocupar(test_db_env, "aaaaaaaaaaa")
        monkeypatch.setattr(store, "record_confirmed_match", espia)
        respuesta = await _elegir(client, cabeceras, resolution_id, "aaaaaaaaaaa")

    assert respuesta.status_code == 409, respuesta.json()
    assert respuesta.json()["code"] == _CODIGO_VERSION_OCUPADA
    assert intentos == 0, "se llego a escribir: la lectura previa no frena"
    await _sin_rastro_de_eleccion(test_db_env, track_id)


async def _leer(
    client: httpx.AsyncClient, cabeceras: dict[str, str], resolution_id: str
) -> dict:
    respuesta = await client.get(
        f"/api/v1/resolutions/{resolution_id}", headers=cabeceras
    )
    assert respuesta.status_code == 200, respuesta.json()
    return respuesta.json()


async def _motivos_guardados(
    settings: Settings, resolution_id: str
) -> dict[str, str | None]:
    filas = await _owner_rows(
        settings,
        "SELECT video_id, discard_reason FROM match_candidate WHERE resolution_id = :id",
        {"id": uuid.UUID(resolution_id)},
    )
    return {fila["video_id"]: fila["discard_reason"] for fila in filas}


async def test_la_lectura_mueve_a_descartadas_la_fila_ocupada_despues_sin_escribir(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        antes = await _leer(client, cabeceras, resolution_id)
        await _ocupar(test_db_env, "aaaaaaaaaaa")
        despues = await _leer(client, cabeceras, resolution_id)

    original = next(c for c in antes["candidates"] if c["video_id"] == "aaaaaaaaaaa")
    assert [c["video_id"] for c in despues["candidates"]] == ["bbbbbbbbbbb"]
    assert [c["video_id"] for c in despues["discarded"]] == ["aaaaaaaaaaa"]
    movida = despues["discarded"][0]
    assert movida["discard_reason"] == "taken_by_other_track"
    assert movida["score"] is not None
    assert movida["score"] == original["score"]
    assert movida["band"] == original["band"]
    assert movida["breakdown"] == original["breakdown"]
    # La fila guardada sigue diciendo lo que se decidio entonces.
    assert await _motivos_guardados(test_db_env, resolution_id) == {
        "aaaaaaaaaaa": None,
        "bbbbbbbbbbb": None,
    }


async def test_la_lectura_de_una_fila_guardada_como_ocupada_la_deja_en_descartadas(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    await _ocupar(test_db_env, "aaaaaaaaaaa")
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        cuerpo = await _leer(client, cabeceras, resolution_id)

    assert [c["video_id"] for c in cuerpo["candidates"]] == ["bbbbbbbbbbb"]
    assert [c["video_id"] for c in cuerpo["discarded"]] == ["aaaaaaaaaaa"]
    assert cuerpo["discarded"][0]["discard_reason"] == "taken_by_other_track"
    assert cuerpo["discarded"][0]["score"] is not None


async def test_con_todas_ocupadas_el_expediente_no_ofrece_nada_ni_pide_elegir(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        await _ocupar(test_db_env, "aaaaaaaaaaa")
        await _ocupar(test_db_env, "bbbbbbbbbbb")
        cuerpo = await _leer(client, cabeceras, resolution_id)
        repetida = await _pedir(client, cabeceras, track_id)

    assert cuerpo["state"] == "needs_choice"
    assert cuerpo["candidates"] == []
    assert {c["discard_reason"] for c in cuerpo["discarded"]} == {"taken_by_other_track"}
    # La unica fuente de «Needs your pick» hoy es esta respuesta: sin elegibles
    # no debe decirlo.
    assert repetida.json()["needs_your_pick"] is False
    assert await _motivos_guardados(test_db_env, resolution_id) == {
        "aaaaaaaaaaa": None,
        "bbbbbbbbbbb": None,
    }


# --- M7 T3: la guarda en los dos lados, reproducible desde lo guardado ------------


async def test_con_un_ocupado_encima_lo_guardado_basta_para_recalcular_la_decision(
    test_db_env: Settings,
) -> None:
    """ADR-0020 §4.1.3 / §4.1.5: la guarda mira hacia arriba, y `match_candidate`
    guarda lo que hace falta para verlo.

    **Limite honesto.** Por `request` no se puede llegar a un ocupado pegado por
    encima *con otras etiquetas sustantivas*: el filtro duro de titulo (§5.3)
    lo descarta antes de puntuarlo (ver
    `test_la_guarda_del_segundo_candidato_es_una_segunda_linea_de_defensa`). Lo
    que si se puede probar por el camino real es la mitad que importa aqui:
    (1) el ocupado queda guardado ENCIMA del elegido con score, banda y rank, y
    (2) con esas filas, y solo con ellas, `decide` reproduce el mismo estado; y
    si el titulo guardado del ocupado llevara otra etiqueta, el mismo calculo
    daria `needs_choice` -- es decir, la guarda de arriba funciona sobre lo que
    se guarda. No hay funcion que reconstruya candidatos desde filas, asi que
    se arma `Ranking` a mano a partir de las columnas.
    """
    import dataclasses

    from melora.matching.models import Band, ResolutionState, ScoreBreakdown, ScoredCandidate, Stage
    from melora.matching.resolver import Ranking, decide
    from melora.matching.settings import MatchingSettings

    track_id = await _sembrar_pista(test_db_env)
    await _ocupar(test_db_env, "ooooooooooo")
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(
            (
                _exact_candidate("ooooooooooo"),
                dataclasses.replace(_exact_candidate("bbbbbbbbbbb"), duration_s=151),
            )
        )
    )
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        respuesta = await _pedir(client, cabeceras, track_id)

    assert respuesta.status_code == 201, respuesta.json()
    assert respuesta.json()["state"] == "resolved_auto"
    filas = await _owner_rows(
        test_db_env,
        "SELECT video_id, title, score, breakdown, band, stage, rank, discard_reason "
        "FROM match_candidate WHERE resolution_id = :id ORDER BY rank",
        {"id": uuid.UUID(respuesta.json()["id"])},
    )
    assert [(f["video_id"], f["rank"], f["discard_reason"]) for f in filas] == [
        ("ooooooooooo", 0, "taken_by_other_track"),
        ("bbbbbbbbbbb", 1, None),
    ], "el ocupado va encima del elegido y conserva su rank"
    ocupado, elegido = filas
    assert ocupado["score"] is not None and ocupado["band"] is not None
    margen = MatchingSettings().runner_up_margin
    assert abs(ocupado["score"] - elegido["score"]) <= margen, (
        "el caso solo ejerce la guarda si el vecino de arriba esta dentro del margen"
    )

    def _reconstruir(fila: dict, titulo: str | None = None) -> ScoredCandidate:
        desglose = {k: v for k, v in fila["breakdown"].items() if k != "total"}
        return ScoredCandidate(
            candidate=CandidateTrack(
                video_id=fila["video_id"],
                title=titulo or fila["title"],
                artists=(ArtistRef("Nebula Choir"),),
            ),
            breakdown=ScoreBreakdown(**desglose),
            band=Band(fila["band"]),
            stage=Stage(fila["stage"]),
            rank=fila["rank"],
        )

    ajustes = MatchingSettings()
    ocupados = frozenset({"ooooooooooo"})
    recalculada = decide(
        Ranking(ranked=tuple(_reconstruir(f) for f in filas), filtered=()), ajustes, ocupados
    )
    assert recalculada.state is ResolutionState.RESOLVED_AUTO
    assert recalculada.chosen is not None
    assert recalculada.chosen.candidate.video_id == "bbbbbbbbbbb"

    con_otra_etiqueta = decide(
        Ranking(
            ranked=(
                _reconstruir(ocupado, "Halcyon Drift (Live)"),
                _reconstruir(elegido),
            ),
            filtered=(),
        ),
        ajustes,
        ocupados,
    )
    assert con_otra_etiqueta.state is ResolutionState.NEEDS_CHOICE


# --- M7 revision (e): toda fila ocupada sale al leer con el motivo sintetico -----


async def test_una_descartada_por_filtro_cuyo_video_se_ocupa_sale_como_ocupada(
    test_db_env: Settings,
) -> None:
    track_id = await _sembrar_pista(test_db_env)
    rechazable = CandidateTrack(
        video_id="ddddddddddd",
        title="Otra Cancion Que No Es",
        artists=(ArtistRef("Nebula Choir"),),
        duration_s=150,
        video_type=_OFFICIAL,
    )
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(
            _ambiguous_candidates() + (rechazable,)
        )
    )
    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        antes = await _leer(client, cabeceras, resolution_id)
        guardado_antes = await _owner_rows(
            test_db_env,
            "SELECT video_id, discard_reason, discard_detail, score FROM match_candidate "
            "WHERE resolution_id = :id ORDER BY video_id",
            {"id": uuid.UUID(resolution_id)},
        )
        await _ocupar(test_db_env, "ddddddddddd")
        despues = await _leer(client, cabeceras, resolution_id)
        guardado_despues = await _owner_rows(
            test_db_env,
            "SELECT video_id, discard_reason, discard_detail, score FROM match_candidate "
            "WHERE resolution_id = :id ORDER BY video_id",
            {"id": uuid.UUID(resolution_id)},
        )
        elegida = await _elegir(client, cabeceras, resolution_id, "ddddddddddd")

    original = antes["discarded"][0]
    assert original["video_id"] == "ddddddddddd"
    assert original["discard_reason"] not in (None, "taken_by_other_track")
    assert original["score"] is None

    movida = next(c for c in despues["discarded"] if c["video_id"] == "ddddddddddd")
    assert movida["discard_reason"] == "taken_by_other_track"
    assert movida["score"] is None, "no se inventa una puntuacion"
    assert movida["discard_detail"] is None, "el detalle del filtro ya no aplica"
    # La base no cambia.
    assert guardado_despues == guardado_antes
    # Elegirla da el 409 en vez de ofrecerla en bucle.
    assert elegida.status_code == 409, elegida.json()
    assert elegida.json()["code"] == _CODIGO_VERSION_OCUPADA
    await _sin_rastro_de_eleccion(test_db_env, track_id)


async def test_la_lectura_solo_pregunta_por_los_videos_del_expediente(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.matching import store

    track_id = await _sembrar_pista(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(_ambiguous_candidates())
    )
    real = store.occupied_video_ids
    pedidos: list[frozenset[str] | None] = []

    async def espia(connection, **resto):
        pedidos.append(resto.get("among"))
        return await real(connection, **resto)

    async with _client(app) as client:
        cabeceras = await _entrar(client, await _cuenta(test_db_env))
        resolution_id = await _abrir_pregunta(client, cabeceras, track_id)
        await _ocupar(test_db_env, "zzzzzzzzzzz")  # ajeno al expediente
        monkeypatch.setattr(store, "occupied_video_ids", espia)
        cuerpo = await _leer(client, cabeceras, resolution_id)

    assert pedidos == [frozenset({"aaaaaaaaaaa", "bbbbbbbbbbb"})]
    assert [c["video_id"] for c in cuerpo["candidates"]] == [
        "aaaaaaaaaaa",
        "bbbbbbbbbbb",
    ]


@pytest.mark.parametrize(
    ("error", "rate_limited"),
    [("rate", True), ("upstream", False)],
)
async def test_el_servicio_senala_el_429_del_proveedor_sin_lanzarlo(
    test_db_env: Settings, error: str, rate_limited: bool
) -> None:
    """R1'a-N1: el drenador de lotes necesita saber que el fallo transitorio fue
    un 429 (frenar al proveedor, no contar intento). La ruta HTTP no lo expone.
    """
    from melora.matching.models import ResolutionState
    from melora.matching.service import ResolutionService
    from melora.platform.config import load_matching_settings
    from melora.providers.errors import RateLimited, UpstreamUnavailable

    class _Fails(_FakeProvider):
        async def search_tracks(self, query, *, limit, kind=SearchKind.SONGS):
            raise RateLimited("429") if error == "rate" else UpstreamUnavailable("caido")

    track_id = await _sembrar_pista(test_db_env)
    cuenta = await _cuenta(test_db_env)
    (fila,) = await _owner_rows(
        test_db_env, "SELECT id FROM app_user WHERE username = :u", {"u": cuenta.username}
    )
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        service = ResolutionService(
            engine=engine,
            provider_factory=lambda: _Fails(()),
            target_source=MatchTargetSource(engine),
            settings=load_matching_settings(),
        )
        outcome = await service.request(
            track_id=track_id, user_id=fila["id"], session_id=None
        )
    finally:
        await engine.dispose()

    assert outcome.state is ResolutionState.TRANSIENT_FAILURE
    assert outcome.rate_limited is rate_limited
