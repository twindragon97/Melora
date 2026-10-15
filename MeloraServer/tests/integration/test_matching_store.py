"""El expediente y el mapeo confirmado, contra PostgreSQL real (migración `0011`).

Lo que se comprueba aquí no es que un `INSERT` funcione: es que **el esquema
impide filas que no significan nada**. Un candidato con puntuación y motivo de
descarte a la vez, un fallo transitorio con etapa que lo resolvió, dos
grabaciones para la misma pista. Esas invariantes viven en la base porque el
código que las respeta hoy no es el único que escribirá mañana.
"""

from __future__ import annotations

import dataclasses
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.matching import store
from melora.matching.models import (
    Band,
    DiscardedCandidate,
    DiscardReason,
    MatchTarget,
    Resolution,
    ResolutionState,
    ScoreBreakdown,
    ScoredCandidate,
    Stage,
)
from melora.platform.config import Settings
from melora.providers.catalog import ArtistRef, CandidateTrack

pytestmark = pytest.mark.asyncio

_CHECK_VIOLATION = "23514"
_UNIQUE_VIOLATION = "23505"
_INSUFFICIENT_PRIVILEGE = "42501"


@pytest.fixture(autouse=True)
async def _clean(test_db_env: Settings):
    await apply_migrations()
    await _execute(test_db_env.owner_database_url, "DELETE FROM match_resolution")
    await _execute(test_db_env.owner_database_url, "DELETE FROM track_recording")
    yield
    await _execute(test_db_env.owner_database_url, "DELETE FROM match_resolution")
    await _execute(test_db_env.owner_database_url, "DELETE FROM track_recording")


async def _execute(url: str, sql: str, params: dict[str, object] | None = None) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _rows(settings: Settings, sql: str, params: dict[str, object] | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(sql), params or {})
            return [dict(row) for row in result.mappings()]
    finally:
        await engine.dispose()


def _target() -> MatchTarget:
    return MatchTarget(
        title="Walk On Water",
        artists=("Eminem", "Beyoncé"),
        album="Revival",
        duration_s=303,
        explicit=True,
    )


def _candidate(video_id: str = "aaaaaaaaaaa", **overrides: object) -> CandidateTrack:
    base: dict[str, object] = {
        "video_id": video_id,
        "title": "Walk On Water",
        "artists": (ArtistRef("Eminem"),),
        "album_title": "Revival",
        "duration_s": 303,
        "video_type": "MUSIC_VIDEO_TYPE_ATV",
    }
    base.update(overrides)
    return CandidateTrack(**base)  # type: ignore[arg-type]


def _scored(
    video_id: str = "aaaaaaaaaaa",
    band: Band = Band.HIGH,
    stage: Stage = Stage.SEARCH,
) -> ScoredCandidate:
    """La etapa es un parámetro desde que resultó que el esquema rechazaba una
    de las tres (migración `0013`): fijada aquí, ninguna prueba podía pedir la
    que fallaba.
    """
    return ScoredCandidate(
        candidate=_candidate(video_id),
        breakdown=ScoreBreakdown(title_core=30, artists=25, duration=25, album=10),
        band=band,
        stage=stage,
    )


async def _save(settings: Settings, resolution: Resolution) -> uuid.UUID:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            return await store.save(connection, _target(), resolution)
    finally:
        await engine.dispose()


# --- Se guarda el razonamiento, no solo el resultado -------------------------


async def test_el_desglose_se_guarda_entero_y_la_decision_se_puede_reproducir(
    test_db_env: Settings,
) -> None:
    """Invariante 4. Con el total solo se puede ordenar; con las partes se puede
    decir **qué señal** falló, que es lo que permite arreglar el algoritmo y no
    solo esa fila.
    """
    resolution = Resolution(
        state=ResolutionState.RESOLVED_AUTO,
        chosen=_scored(),
        resolved_by_stage=Stage.SEARCH,
    )

    resolution_id = await _save(test_db_env, resolution)

    (fila,) = await _rows(
        test_db_env,
        "SELECT score, breakdown, band, rank FROM match_candidate WHERE resolution_id = :id",
        {"id": resolution_id},
    )
    assert fila["score"] == 90
    assert fila["breakdown"]["title_core"] == 30
    assert fila["breakdown"]["total"] == 90
    assert fila["rank"] == 0, "el elegido es el de rank 0"


async def test_los_descartados_se_guardan_con_su_motivo(test_db_env: Settings) -> None:
    """§13.3.3 y §5.2: «Needs your pick» tiene que poder enseñarlos, y un
    candidato bloqueado por palabra negativa debe seguir siendo elegible a mano.
    Si no estuvieran en la tabla, el usuario perdería la última palabra.
    """
    resolution = Resolution(
        state=ResolutionState.NEEDS_CHOICE,
        alternatives=(_scored("aaaaaaaaaaa", Band.MEDIUM),),
        discarded=(
            DiscardedCandidate(
                candidate=_candidate("bbbbbbbbbbb", title="Walk On Water (Karaoke)"),
                reason=DiscardReason.NEGATIVE_KEYWORD,
                stage=Stage.SEARCH,
                detail="karaoke",
            ),
        ),
    )

    resolution_id = await _save(test_db_env, resolution)

    filas = await _rows(
        test_db_env,
        "SELECT video_id, discard_reason, discard_detail, score FROM match_candidate "
        "WHERE resolution_id = :id ORDER BY discard_reason NULLS FIRST",
        {"id": resolution_id},
    )
    descartado = next(f for f in filas if f["discard_reason"] is not None)
    assert descartado["discard_reason"] == "negative_keyword"
    assert descartado["discard_detail"] == "karaoke"
    assert descartado["score"] is None


async def test_un_fallo_del_proveedor_tambien_deja_expediente(
    test_db_env: Settings,
) -> None:
    """Distinguir «nadie lo ha intentado» de «se intentó y no contestó» es lo que
    hace que un reintento sea una decisión y no una casualidad.
    """
    resolution = Resolution(
        state=ResolutionState.TRANSIENT_FAILURE, failure_kind="UpstreamUnavailable"
    )

    resolution_id = await _save(test_db_env, resolution)

    (fila,) = await _rows(
        test_db_env,
        "SELECT state, failure_kind FROM match_resolution WHERE id = :id",
        {"id": resolution_id},
    )
    assert fila["state"] == "transient_failure"
    assert fila["failure_kind"] == "UpstreamUnavailable"


async def test_el_objetivo_se_guarda_tal_y_como_se_busco(test_db_env: Settings) -> None:
    """Aunque sea redundante con el catálogo: los datos del catálogo pueden
    cambiar, y entonces la decisión dejaría de poder explicarse.
    """
    resolution_id = await _save(
        test_db_env, Resolution(state=ResolutionState.NO_CANDIDATES)
    )

    (fila,) = await _rows(
        test_db_env,
        "SELECT target_title, target_artists, target_duration_s FROM match_resolution "
        "WHERE id = :id",
        {"id": resolution_id},
    )
    assert fila["target_title"] == "Walk On Water"
    assert fila["target_artists"] == ["Eminem", "Beyoncé"]
    assert fila["target_duration_s"] == 303


async def test_sin_ocupados_el_elegido_queda_en_0_y_las_alternativas_van_detras(
    test_db_env: Settings,
) -> None:
    """Con un solo candidato esto se cumple hiciera lo que hiciera el bucle.

    Mi primera versión tenía exactamente ese problema: afirmaba `rank == 0`
    sobre un expediente de un único candidato, así que invertir el orden de
    escritura la dejaba pasar igual. Lo encontró la prueba de mutación.

    Al elegido lo identifica `match_resolution.chosen_video_id`, no el `rank`:
    con ocupados por encima, el elegido puede no ser el 0. Sin ocupados, queda
    en 0 y las alternativas detrás.
    """
    resolution = Resolution(
        state=ResolutionState.RESOLVED_AUTO,
        chosen=_scored("eeeeeeeeeee"),
        alternatives=(
            _scored("aaaaaaaaaaa", Band.MEDIUM),
            _scored("bbbbbbbbbbb", Band.LOW),
        ),
        resolved_by_stage=Stage.SEARCH,
    )

    resolution_id = await _save(test_db_env, resolution)

    filas = await _rows(
        test_db_env,
        "SELECT video_id, rank FROM match_candidate WHERE resolution_id = :id "
        "AND rank IS NOT NULL ORDER BY rank",
        {"id": resolution_id},
    )
    assert [f["video_id"] for f in filas] == [
        "eeeeeeeeeee",
        "aaaaaaaaaaa",
        "bbbbbbbbbbb",
    ], "el elegido va primero y las alternativas detras, en su orden"
    assert [f["rank"] for f in filas] == [0, 1, 2]


async def test_el_mismo_video_entre_los_puntuados_se_escribe_una_vez(
    test_db_env: Settings,
) -> None:
    """El deduplicado del lado puntuado, que la otra prueba no tocaba.

    `test_el_mismo_video_no_se_duplica_dentro_de_un_expediente` pone el
    repetido entre los **descartados**, así que recorre el otro bucle. Quitar
    el deduplicado de los puntuados la dejaba pasar igual.

    Un expediente con el elegido repetido entre sus alternativas no debería
    construirse, pero si se construye, la escritura no puede reventar contra el
    índice único a mitad de transacción y dejar el expediente a medias.
    """
    repetido = _scored("eeeeeeeeeee")
    resolution = Resolution(
        state=ResolutionState.RESOLVED_AUTO,
        chosen=repetido,
        alternatives=(repetido, _scored("aaaaaaaaaaa", Band.MEDIUM)),
        resolved_by_stage=Stage.SEARCH,
    )

    resolution_id = await _save(test_db_env, resolution)

    filas = await _rows(
        test_db_env,
        "SELECT video_id, rank FROM match_candidate WHERE resolution_id = :id "
        "ORDER BY rank",
        {"id": resolution_id},
    )
    assert [f["video_id"] for f in filas] == ["eeeeeeeeeee", "aaaaaaaaaaa"]


# --- El esquema impide filas sin sentido -------------------------------------


async def test_un_candidato_no_puede_estar_puntuado_y_descartado_a_la_vez(
    test_db_env: Settings,
) -> None:
    """Una fila con score **y** motivo de descarte no significa nada, y una sin
    ninguno de los dos tampoco. Lo impide la base, no el código que hoy la
    escribe bien.
    """
    resolution_id = await _save(
        test_db_env, Resolution(state=ResolutionState.NO_CANDIDATES)
    )

    with pytest.raises(IntegrityError) as excinfo:
        await _execute(
            test_db_env.owner_database_url,
            "INSERT INTO match_candidate "
            "(id, resolution_id, video_id, title, artists, stage, score, discard_reason) "
            "VALUES (:id, :rid, 'x', 't', '[]'::jsonb, 'search', 90, 'unavailable')",
            {"id": uuid.uuid4(), "rid": resolution_id},
        )

    assert excinfo.value.orig.sqlstate == _CHECK_VIOLATION


async def test_solo_un_fallo_transitorio_puede_llevar_tipo_de_fallo(
    test_db_env: Settings,
) -> None:
    """Dejarlo al código permitiría filas que se contradicen a sí mismas."""
    with pytest.raises(IntegrityError) as excinfo:
        await _execute(
            test_db_env.owner_database_url,
            "INSERT INTO match_resolution "
            "(id, target_title, target_artists, request_kind, state, failure_kind) "
            "VALUES (:id, 't', '[]'::jsonb, 'user_play', 'resolved_auto', 'Boom')",
            {"id": uuid.uuid4()},
        )

    assert excinfo.value.orig.sqlstate == _CHECK_VIOLATION


async def test_una_pista_canonica_tiene_una_sola_grabacion(test_db_env: Settings) -> None:
    """Una segunda fila dejaría la identidad ambigua. Cambiarla es una corrección
    administrativa explícita (M24a), no una fila nueva que conviva con la vieja.
    """
    track_id = await _a_track(test_db_env)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await store.record_confirmed_match(
                connection, track_id=track_id, video_id="aaaaaaaaaaa",
                confidence="matched_auto",
            )
            await store.record_confirmed_match(
                connection, track_id=track_id, video_id="bbbbbbbbbbb",
                confidence="matched_manual",
            )
    finally:
        await engine.dispose()

    filas = await _rows(
        test_db_env,
        "SELECT video_id, confidence FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert len(filas) == 1, "no se acumulan grabaciones para la misma pista"
    assert filas[0]["video_id"] == "bbbbbbbbbbb", "la corrección sustituye"
    assert filas[0]["confidence"] == "matched_manual"


async def test_la_aplicacion_no_puede_borrar_un_mapeo_confirmado(
    test_db_env: Settings,
) -> None:
    """Misma lección que M5b: un mapeo confirmado es una afirmación sobre la pool
    **global y compartida**, y deshacerlo en silencio contamina a todos los
    usuarios. Corregirlo es una operación administrativa, no algo que ocurra de
    paso.
    """
    track_id = await _a_track(test_db_env)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await store.record_confirmed_match(
                connection, track_id=track_id, video_id="aaaaaaaaaaa",
                confidence="matched_auto",
            )
    finally:
        await engine.dispose()

    with pytest.raises(DBAPIError) as excinfo:
        await _execute(test_db_env.app_database_url, "DELETE FROM track_recording")

    assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    # Y sí puede escribirlo: la regla quita el borrado, no el trabajo.
    assert await _rows(test_db_env, "SELECT 1 FROM track_recording")


async def test_el_mismo_video_no_se_duplica_dentro_de_un_expediente(
    test_db_env: Settings,
) -> None:
    """Un vídeo puede llegar por dos etapas. El expediente lo refleja una vez."""
    resolution = Resolution(
        state=ResolutionState.NEEDS_CHOICE,
        alternatives=(_scored("aaaaaaaaaaa", Band.MEDIUM),),
        discarded=(
            DiscardedCandidate(
                candidate=_candidate("aaaaaaaaaaa"),
                reason=DiscardReason.UNAVAILABLE,
                stage=Stage.ALBUM_RESCUE,
            ),
        ),
    )

    resolution_id = await _save(test_db_env, resolution)

    filas = await _rows(
        test_db_env,
        "SELECT video_id, score FROM match_candidate WHERE resolution_id = :id",
        {"id": resolution_id},
    )
    assert len(filas) == 1
    assert filas[0]["score"] is not None, "se queda la version puntuada"


async def test_el_indice_unico_lo_impone_la_base_y_no_solo_el_codigo(
    test_db_env: Settings,
) -> None:
    """La contraprueba de lo anterior: si el deduplicado del código fallara, la
    base lo para.
    """
    resolution_id = await _save(
        test_db_env, Resolution(state=ResolutionState.NO_CANDIDATES)
    )
    sql = (
        "INSERT INTO match_candidate "
        "(id, resolution_id, video_id, title, artists, stage, score) "
        "VALUES (:id, :rid, 'repetido', 't', '[]'::jsonb, 'search', 50)"
    )
    await _execute(
        test_db_env.owner_database_url, sql, {"id": uuid.uuid4(), "rid": resolution_id}
    )

    with pytest.raises(IntegrityError) as excinfo:
        await _execute(
            test_db_env.owner_database_url, sql, {"id": uuid.uuid4(), "rid": resolution_id}
        )

    assert excinfo.value.orig.sqlstate == _UNIQUE_VIOLATION


async def test_el_expediente_entero_se_escribe_con_el_rol_de_la_aplicacion(
    test_db_env: Settings,
) -> None:
    """**CR-11**: todas las escrituras de estas pruebas iban como propietario.

    Las pruebas de privilegios comprobaban bien los **negativos** -- que la
    aplicación no puede borrar ni reatribuir --, pero ninguna escritura real
    pasaba por `melora_app`, que es el rol que resuelve en producción. Si le
    faltara `INSERT` sobre `match_candidate`, o el `ON CONFLICT DO UPDATE` de
    `track_recording` perdiera su `UPDATE`, la batería seguiría verde y el fallo
    aparecería al desplegar.

    Es un doble que no ejercita el camino real, al nivel del rol.
    """
    track_id = await _a_track(test_db_env)
    resolution = Resolution(
        state=ResolutionState.RESOLVED_AUTO,
        chosen=_scored("eeeeeeeeeee"),
        alternatives=(_scored("aaaaaaaaaaa", Band.MEDIUM),),
        discarded=(
            DiscardedCandidate(
                candidate=_candidate("bbbbbbbbbbb", title="Walk On Water (Karaoke)"),
                reason=DiscardReason.NEGATIVE_KEYWORD,
                stage=Stage.SEARCH,
                detail="karaoke",
            ),
        ),
        resolved_by_stage=Stage.SEARCH,
    )

    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            resolution_id = await store.save(connection, _target(), resolution)
            await store.record_confirmed_match(
                connection,
                track_id=track_id,
                video_id="eeeeeeeeeee",
                confidence="matched_auto",
                resolution_id=resolution_id,
            )
            # Y la corrección, que es la que necesita el `UPDATE` del
            # `ON CONFLICT`: sin él, esto fallaría por privilegio.
            await store.record_confirmed_match(
                connection,
                track_id=track_id,
                video_id="aaaaaaaaaaa",
                confidence="matched_manual",
                resolution_id=resolution_id,
            )
    finally:
        await engine.dispose()

    assert len(await _rows(test_db_env, "SELECT 1 FROM match_candidate")) == 3
    (mapeo,) = await _rows(
        test_db_env, "SELECT video_id, confidence FROM track_recording"
    )
    assert mapeo == {"video_id": "aaaaaaaaaaa", "confidence": "matched_manual"}


# --- Privilegios (auditoría de seguridad de M11) -----------------------------


@pytest.mark.parametrize("tabla", ["match_resolution", "match_candidate"])
async def test_la_aplicacion_no_puede_borrar_un_expediente(
    test_db_env: Settings, tabla: str
) -> None:
    """**M11-6**: eran privilegios sin consumidor, y sobre la evidencia.

    El expediente es el soporte de la invariante 4 -- la decisión debe ser
    reproducible a partir de lo guardado -- y de la corrección administrativa de
    M24a. Es el mismo razonamiento que llevó a M5b a quitarle `UPDATE` sobre
    `audit_event`: la evidencia de una decisión no la destruye quien la tomó.

    `store.py` no ejecuta ningún `DELETE` sobre estas tablas, así que esto no
    quita capacidad: quita una capacidad que nadie usaba.
    """
    await _save(test_db_env, Resolution(state=ResolutionState.NO_CANDIDATES))

    with pytest.raises(DBAPIError) as excinfo:
        await _execute(test_db_env.app_database_url, f"DELETE FROM {tabla}")

    assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE


async def test_la_aplicacion_no_puede_reatribuir_un_expediente_a_otro_usuario(
    test_db_env: Settings,
) -> None:
    """Peor que borrarlo: borrar se nota, reatribuir no.

    `UPDATE` sin restricción de columnas permitía cambiar
    `requested_by_user_id` -- o dejarlo en `NULL` -- y con ello falsificar quién
    pidió qué. `target_*` queda fuera por lo mismo: una vez escrito es el
    registro de lo que se buscó, y cambiarlo es falsificar la evidencia, no
    corregirla.
    """
    await _save(test_db_env, Resolution(state=ResolutionState.NO_CANDIDATES))

    for columna, valor in (
        ("requested_by_user_id", "NULL"),
        ("target_title", "'otra cosa'"),
    ):
        with pytest.raises(DBAPIError) as excinfo:
            await _execute(
                test_db_env.app_database_url,
                f"UPDATE match_resolution SET {columna} = {valor}",
            )
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE, columna


async def test_la_aplicacion_si_puede_marcar_un_expediente_como_resuelto(
    test_db_env: Settings,
) -> None:
    """La contraprueba: la regla acota el `UPDATE`, no lo quita.

    Sin ella, lo de arriba se cumpliría habiéndole quitado a M12 lo que va a
    necesitar para marcar una tarea como resuelta o descartada.
    """
    # Con una alternativa: un `needs_choice` sin nada que elegir ya no se puede
    # construir (CR-12), y esta prueba lo construia asi.
    await _save(
        test_db_env,
        Resolution(
            state=ResolutionState.NEEDS_CHOICE,
            alternatives=(_scored("aaaaaaaaaaa", Band.MEDIUM),),
        ),
    )

    await _execute(
        test_db_env.app_database_url,
        "UPDATE match_resolution SET state = 'resolved_manual', updated_at = now()",
    )

    (fila,) = await _rows(test_db_env, "SELECT state FROM match_resolution")
    assert fila["state"] == "resolved_manual"


async def test_un_candidato_no_se_puede_reescribir_nunca(test_db_env: Settings) -> None:
    """Un candidato es lo que el proveedor devolvió y lo que el resolvedor
    puntuó. Si cambia, es que se está reescribiendo la historia.
    """
    await _save(
        test_db_env,
        Resolution(
            state=ResolutionState.NEEDS_CHOICE,
            alternatives=(_scored("aaaaaaaaaaa", Band.MEDIUM),),
        ),
    )

    with pytest.raises(DBAPIError) as excinfo:
        await _execute(test_db_env.app_database_url, "UPDATE match_candidate SET score = 100")

    assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE


# --- Aislamiento por usuario (M11-7) ----------------------------------------


async def test_leer_un_expediente_exige_decir_de_quien_es(
    test_db_env: Settings,
) -> None:
    """**M11-7**: `read_state` sin dueño era un primitivo de IDOR.

    En cuanto M12 exponga un `GET /resolutions/{id}`, el aislamiento de D-34
    dependería de que quien escriba la ruta se acuerde del filtro. Pedirlo en la
    firma hace que olvidarlo sea un error de tipos.
    """
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            resolution_id = await store.save(
                connection,
                _target(),
                Resolution(
                    state=ResolutionState.NEEDS_CHOICE,
                    alternatives=(_scored("aaaaaaaaaaa", Band.MEDIUM),),
                ),
                requested_by_user_id=None,
            )
        async with engine.connect() as connection:
            propio = await store.read_state(
                connection, resolution_id, requested_by_user_id=None
            )
            ajeno = await store.read_state(
                connection, resolution_id, requested_by_user_id=uuid.uuid4()
            )
    finally:
        await engine.dispose()

    assert propio == "needs_choice"
    assert ajeno is None, "el expediente de otro no se encuentra"


async def _a_track(settings: Settings) -> uuid.UUID:
    """Una pista mínima del catálogo de M6, para poder apuntar a ella.

    `track.primary_artist_id` es obligatorio, así que hace falta un artista
    antes. Las columnas salen de leer el esquema (`\\d track`), no de recordarlo:
    la primera versión de este ayudante inventó un `updated_at` que no existe.
    """
    artist_id = uuid.uuid4()
    await _execute(
        settings.owner_database_url,
        "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
        "VALUES (:id, 'A', 'a', 1, now())",
        {"id": artist_id},
    )
    track_id = uuid.uuid4()
    await _execute(
        settings.owner_database_url,
        "INSERT INTO track "
        "(id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
        " version_type, explicitness, version_label, is_official_audio, "
        " variant_key, normalizer_version, created_at) "
        "VALUES (:id, 'T', 't', :artist_id, 1000, 'original', 'unknown', '', true, "
        " :vk, 1, now())",
        {"id": track_id, "artist_id": artist_id, "vk": uuid.uuid4().hex},
    )
    return track_id


# --- La etapa C, que el esquema rechazaba (defecto de M11, migración `0013`) --


async def test_un_candidato_del_estante_de_videos_se_puede_guardar(
    test_db_env: Settings,
) -> None:
    """Defecto de M11 encontrado al empezar M12, y por ninguno de sus tres gates.

    CR-3 añadió la etapa C -- el estante de vídeos -- y con ella
    `Stage.VIDEO_SEARCH`. La migración `0011` ya estaba escrita y su `_STAGES`
    seguía siendo `("search", "album_rescue")`, así que esto fallaba con una
    violación de `ck_match_candidate_stage`. Y como `store.save` va a propósito
    en la misma transacción que la operación que lo motivó, lo que se caía no
    era el expediente: era la operación entera.

    No era un caso raro aplazable: la etapa C solo corre cuando el estante de
    canciones no devuelve **nada**, o sea exactamente en las pistas difíciles,
    que son las que acaban en «Needs your pick».

    Ninguna prueba lo vio porque la del resolvedor afirma la etapa **sin base de
    datos** y las de integración escriben **sin fabricar esa etapa**. El hueco
    estaba justo entre las dos.
    """
    resolution = Resolution(
        state=ResolutionState.NEEDS_CHOICE,
        alternatives=(_scored(stage=Stage.VIDEO_SEARCH, band=Band.MEDIUM),),
    )

    resolution_id = await _save(test_db_env, resolution)

    filas = await _rows(
        test_db_env,
        "SELECT stage FROM match_candidate WHERE resolution_id = :id",
        {"id": resolution_id},
    )
    assert [fila["stage"] for fila in filas] == ["video_search"]


async def test_la_etapa_que_resolvio_tambien_admite_el_estante_de_videos(
    test_db_env: Settings,
) -> None:
    """El otro constraint con el mismo hueco.

    `stage` en `match_candidate` dice de dónde salió cada candidato;
    `resolved_by_stage` en `match_resolution` dice qué etapa resolvió. Los dos
    se escribieron contra la misma tupla, así que arreglar uno y no el otro
    habría dejado el defecto a medias -- y el que queda abierto es peor, porque
    solo falla cuando la resolución es automática.
    """
    resolution = Resolution(
        state=ResolutionState.RESOLVED_AUTO,
        chosen=_scored(stage=Stage.VIDEO_SEARCH),
        resolved_by_stage=Stage.VIDEO_SEARCH,
    )

    resolution_id = await _save(test_db_env, resolution)

    filas = await _rows(
        test_db_env,
        "SELECT resolved_by_stage FROM match_resolution WHERE id = :id",
        {"id": resolution_id},
    )
    assert filas[0]["resolved_by_stage"] == "video_search"


async def _violated_constraint(coro) -> str:
    """El **nombre** del constraint que rechazó la escritura.

    Por nombre y no por clase de error, y la diferencia no es cosmética:
    `match_candidate` tiene cinco `CHECK`, así que afirmar «alguna violación de
    CHECK» es una aserción que casi cualquier fila mal formada satisface. La
    primera versión de la contraprueba de abajo hacía justo eso y aprobaba un
    `0013` mutado que **quitaba** el constraint del `stage`: la fila saltaba por
    el XOR de puntuación y motivo, no por la etapa, y la prueba no notaba la
    diferencia. Lo encontró la mutación, no la lectura.
    """
    with pytest.raises((IntegrityError, DBAPIError)) as excinfo:
        await coro

    assert excinfo.value.orig.sqlstate == _CHECK_VIOLATION, (
        f"no fue una violación de CHECK: {excinfo.value.orig.sqlstate}"
    )
    # El nombre estructurado lo trae el error de asyncpg, y `orig` es el
    # envoltorio DBAPI que el dialecto pone encima: el de verdad está en su
    # `__cause__`. Se busca ahí y no en el texto del mensaje porque
    # `constraint_name` es un campo del protocolo de PostgreSQL y el mensaje
    # es prosa traducible.
    asyncpg_error = excinfo.value.orig.__cause__ or excinfo.value.orig
    nombre = getattr(asyncpg_error, "constraint_name", None)
    assert nombre, (
        "el error no trae el nombre del constraint, así que esta prueba no "
        "puede distinguir cuál salió: "
        f"{type(asyncpg_error).__name__}"
    )
    return nombre


async def test_una_etapa_inventada_sigue_rechazandose(
    test_db_env: Settings,
) -> None:
    """La contraprueba, y no es formalismo.

    `0013` podría haber arreglado el defecto **quitando** el constraint, y las
    dos pruebas de arriba pasarían igual de bien. Entonces cualquier cadena
    entraría como etapa y la columna dejaría de significar nada -- que es peor
    que el defecto original, porque ése al menos fallaba a la vista.

    La fila está completa salvo la etapa a propósito: si le faltara algo más,
    saltaría otro de los cinco `CHECK` de la tabla y esto aprobaría sin haber
    mirado el que dice comprobar.
    """
    resolution_id = await _save(
        test_db_env, Resolution(state=ResolutionState.NO_CANDIDATES)
    )

    nombre = await _violated_constraint(
        _execute(
            test_db_env.owner_database_url,
            "INSERT INTO match_candidate "
            "(id, resolution_id, video_id, title, artists, stage, rank, "
            " discard_reason) "
            "VALUES (:id, :resolution_id, 'zzzzzzzzzzz', 'X', '[]', "
            " 'estante_inventado', 0, 'title_mismatch')",
            {"id": uuid.uuid4(), "resolution_id": resolution_id},
        )
    )

    assert nombre == "ck_match_candidate_stage", (
        f"la rechazó {nombre}, no el constraint de la etapa: esta prueba "
        "estaría aprobando por el motivo equivocado"
    )


async def test_una_etapa_inventada_tampoco_vale_como_la_que_resolvio(
    test_db_env: Settings,
) -> None:
    """La contraprueba del **otro** constraint, que faltaba.

    `0013` toca dos: `stage` en `match_candidate` y `resolved_by_stage` en
    `match_resolution`. Medido: con la migración mutada para ampliar solo el
    primero, **ninguna prueba fallaba**. Arreglar uno y dejar el otro es el peor
    de los dos estados, porque el que queda roto solo salta cuando la
    resolución es automática.
    """
    nombre = await _violated_constraint(
        _execute(
            test_db_env.owner_database_url,
            "INSERT INTO match_resolution "
            "(id, target_title, target_artists, request_kind, state, "
            " resolved_by_stage) "
            "VALUES (:id, 'X', '[]', 'user_play', 'resolved_auto', "
            " 'estante_inventado')",
            {"id": uuid.uuid4()},
        )
    )

    assert nombre == "ck_match_resolution_stage", (
        f"la rechazó {nombre}, no el constraint de la etapa que resolvió"
    )


# --- La precedencia de confianza (F1, migracion `0015`) ---------------------


async def _afirmar(settings: Settings, track_id, video_id: str, confidence: str) -> bool:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            return await store.record_confirmed_match(
                connection,
                track_id=track_id,
                video_id=video_id,
                confidence=confidence,
            )
    finally:
        await engine.dispose()


async def test_una_conjetura_no_pisa_una_decision_humana(
    test_db_env: Settings,
) -> None:
    """**F1**, a nivel de store y no de ruta, y es deliberado.

    `ResolutionService.request` ya corta antes de llegar aqui cuando la pista
    tiene identidad, asi que por la ruta esta guarda no se ejercita nunca. Pero
    protege a **cualquier** llamador: M13 al descargar, M24a al corregir, el
    worker. Dejarla sin prueba a su nivel significaria que la invariante depende
    de que cada llamador futuro se acuerde, que es exactamente lo que fallo.

    La precedencia la aplica `confidence_rank` en la base (`0015`):
    `asserted` > `matched_manual` > `matched_auto`.
    """
    track_id = await _a_track(test_db_env)

    assert await _afirmar(test_db_env, track_id, "bbbbbbbbbbb", "matched_manual")
    rechazada = await _afirmar(test_db_env, track_id, "ccccccccccc", "matched_auto")

    assert rechazada is False, "la escritura automatica dijo que habia afirmado"
    filas = await _rows(
        test_db_env,
        "SELECT video_id, confidence FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert filas == [{"video_id": "bbbbbbbbbbb", "confidence": "matched_manual"}]


async def test_una_decision_humana_si_pisa_una_conjetura(
    test_db_env: Settings,
) -> None:
    """El control positivo, y sin el la guarda podria ser «no escribir nunca».

    Es ademas el camino normal de M12: la pista se asocio sola, el usuario la
    corrige a mano, y su correccion tiene que ganar.
    """
    track_id = await _a_track(test_db_env)

    assert await _afirmar(test_db_env, track_id, "ccccccccccc", "matched_auto")
    assert await _afirmar(test_db_env, track_id, "bbbbbbbbbbb", "matched_manual")

    filas = await _rows(
        test_db_env,
        "SELECT video_id, confidence FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert filas == [{"video_id": "bbbbbbbbbbb", "confidence": "matched_manual"}]


async def test_una_conjetura_si_actualiza_otra_conjetura(
    test_db_env: Settings,
) -> None:
    """Igual rango: se permite, y tiene que permitirse.

    Es como se refresca `last_verified_at` y como una re-identificacion
    automatica legitima corrige a otra automatica. Prohibirlo congelaria el
    primer acierto para siempre.
    """
    track_id = await _a_track(test_db_env)

    assert await _afirmar(test_db_env, track_id, "ccccccccccc", "matched_auto")
    assert await _afirmar(test_db_env, track_id, "ddddddddddd", "matched_auto")

    filas = await _rows(
        test_db_env,
        "SELECT video_id FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    assert filas == [{"video_id": "ddddddddddd"}]


# --- taken_by_other_track conserva su puntuacion (ADR-0020 §4.1.2) -----------


async def test_el_ocupado_vuelve_con_su_puntuacion_y_su_rank_y_el_de_filtro_sin_ella(
    test_db_env: Settings,
) -> None:
    taken = DiscardedCandidate(
        candidate=_candidate("ocupado0001"),
        reason=DiscardReason.TAKEN_BY_OTHER_TRACK,
        stage=Stage.SEARCH,
        scored=dataclasses.replace(_scored("ocupado0001", band=Band.MEDIUM), rank=1),
    )
    filtered = DiscardedCandidate(
        candidate=_candidate("filtrado001"),
        reason=DiscardReason.TITLE_MISMATCH,
        stage=Stage.SEARCH,
    )
    resolution_id = await _save(
        test_db_env,
        Resolution(
            state=ResolutionState.NEEDS_CHOICE,
            alternatives=(
                dataclasses.replace(_scored("bueno000001", band=Band.MEDIUM), rank=2),
            ),
            discarded=(filtered, taken),
            resolved_by_stage=None,
        ),
    )

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            dossier = await store.read_dossier(
                connection, resolution_id, requested_by_user_id=None
            )
    finally:
        await engine.dispose()

    assert dossier is not None
    by_video = {row["video_id"]: row for row in dossier["candidates"]}
    busy = by_video["ocupado0001"]
    assert busy["discard_reason"] == "taken_by_other_track"
    assert busy["score"] == 90
    assert busy["breakdown"]["total"] == 90
    assert busy["band"] == "medium"
    assert busy["rank"] == 1
    assert by_video["bueno000001"]["rank"] == 2, "intercalado: el rank es la posicion en ranked"
    plain = by_video["filtrado001"]
    assert plain["discard_reason"] == "title_mismatch"
    assert plain["score"] is None
    assert plain["breakdown"] is None
    assert plain["band"] is None
    assert plain["rank"] is None


# --- el choque con ux_track_recording_video (ADR-0020 §4.1.1) ----------------


async def _confirm(settings: Settings, track_id: uuid.UUID, video_id: str) -> bool:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            return await store.record_confirmed_match(
                connection, track_id=track_id, video_id=video_id,
                confidence="matched_auto",
            )
    finally:
        await engine.dispose()


async def test_confirmar_el_video_de_otra_pista_es_un_error_de_dominio(
    test_db_env: Settings,
) -> None:
    primera = await _a_track(test_db_env)
    segunda = await _a_track(test_db_env)
    await _confirm(test_db_env, primera, "aaaaaaaaaaa")

    with pytest.raises(store.VideoIdTakenByOtherTrackError) as excinfo:
        await _confirm(test_db_env, segunda, "aaaaaaaaaaa")

    assert excinfo.value.video_id == "aaaaaaaaaaa"
    filas = await _rows(test_db_env, "SELECT track_id FROM track_recording")
    assert [fila["track_id"] for fila in filas] == [primera]


async def test_confirmar_el_mismo_video_para_la_misma_pista_no_es_error(
    test_db_env: Settings,
) -> None:
    track_id = await _a_track(test_db_env)
    assert await _confirm(test_db_env, track_id, "aaaaaaaaaaa") is True
    assert await _confirm(test_db_env, track_id, "aaaaaaaaaaa") is True


async def test_otra_violacion_de_integridad_sale_tal_cual(
    test_db_env: Settings,
) -> None:
    """Una pista que no existe viola la FK de `track_id`, no el índice del vídeo."""
    with pytest.raises(IntegrityError) as excinfo:
        await _confirm(test_db_env, uuid.uuid4(), "aaaaaaaaaaa")

    assert not isinstance(excinfo.value, store.VideoIdTakenByOtherTrackError)
    assert store.violated_constraint(excinfo.value) != "ux_track_recording_video"
    assert excinfo.value.orig.sqlstate == "23503"
