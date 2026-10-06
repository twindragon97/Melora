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
from melora.platform.config import Settings
from melora.providers.catalog import AlbumDetail, AlbumRef, ArtistRef, CandidateTrack, SearchKind

_LOGIN_PATH = "/api/v1/auth/login"
_PASSWORD = "correcaminos-azul-42"
_OFFICIAL = "MUSIC_VIDEO_TYPE_ATV"

_TRUNCATE = (
    "TRUNCATE match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, album_track, track, album, artist"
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

    async def search_tracks(
        self, query: str, *, limit: int, kind: SearchKind = SearchKind.SONGS
    ) -> tuple[CandidateTrack, ...]:
        self.searches += 1
        return self._tracks[:limit] if kind is SearchKind.SONGS else ()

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
    await _owner_execute(test_db_env, "TRUNCATE audit_event, user_tombstone")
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
    await create_user(settings, nueva)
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


async def _sembrar_pista(settings: Settings) -> uuid.UUID:
    """Una pista real en el catálogo, con su artista y su álbum."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            return await _insertar_pista(connection)
    finally:
        await engine.dispose()


async def _insertar_pista(connection: AsyncConnection) -> uuid.UUID:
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
            "VALUES (:id, 'Halcyon Drift', 'halcyon drift', :artist_id, 150000, NULL, "
            "'original', 'clean', '', NULL, true, :variant, 1, NULL, :now)"
        ),
        {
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
    grabaciones = await _owner_rows(
        test_db_env, "SELECT 1 FROM track_recording WHERE track_id = :id", {"id": track_id}
    )
    assert grabaciones == [], "se escribió una identidad desde el expediente de otro"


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
