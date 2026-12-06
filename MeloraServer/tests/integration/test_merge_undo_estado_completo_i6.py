"""Fusionar y deshacer deja el estado del catalogo y de los usuarios IDENTICO, foto completa.

Hay ida y vuelta tabla por tabla (`test_catalog_undo_merge_artists_*`), pero ninguna foto del estado entero.
Aqui: un mundo rico, tres fotos de las mismas filas.

1. antes de fusionar;
2. despues de fusionar: tiene que DIFERIR de la primera (control: demuestra que la foto no esta ciega);
3. despues de deshacer: tiene que ser IDENTICA a la primera.

A diferencia de la comparacion entre dos mundos distintos, aqui se comparan las MISMAS filas, asi que las
columnas `*_at` y `variant_key` SI se miden: que `followed_at` vuelva exactamente es la regla `LEAST`.

Queda fuera de la foto a proposito: `catalog_merge` (conserva `undone_at` puesto), sus filas de diario y
`audit_event`. Tiene que volver el estado de catalogo y de usuario; el rastro de que ocurrio, no.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.config import Settings
from tests.integration.seed_merged_artist import (
    insertar_artista,
    insertar_pista_de,
    insertar_referencia,
    sembrar,
)
from tests.integration.test_catalog_merge_tracks_skeleton import _owner, actor  # noqa: F401  (actor es fixture)
from tests.integration.test_catalog_undo_merge_artists_gate import _deshacer, _fusionar
from tests.integration.test_merge_real_vs_sembrador_i6 import (
    _clave,
    _diferencias,
    _etiquetar,
    _limpiar,
    _Mundo,
)
from tests.integration.test_user_deletion import _insert_user

import pytest


async def _foto(connection: AsyncConnection, mundo: _Mundo, usuarios: tuple[uuid.UUID, ...]) -> dict[tuple, dict]:
    """Como `_instantanea` de `test_merge_real_vs_sembrador_i6` pero CON las columnas `*_at` y `variant_key`.

    `followed_artist` se clava por (usuario, artista): con dos usuarios y uno siguiendo a los dos artistas, la
    clave de esa otra foto (una fila por usuario) colisionaria.
    """
    etiquetas = {str(mundo.absorbido): "A", str(mundo.superviviente): "B"}
    etiquetas.update({str(pista): f"T[{titulo}]" for pista, titulo in mundo.titulos.items()})
    etiquetas.update({str(usuario): f"U{i}" for i, usuario in enumerate(usuarios)})
    if mundo.canal:
        etiquetas[mundo.canal] = "CANAL"
    artistas = [mundo.absorbido, mundo.superviviente]
    pistas = list(mundo.titulos)
    consultas = {
        "artist": ("SELECT to_jsonb(t) FROM artist t WHERE t.id = ANY(:a)", {"a": artistas}),
        "track": ("SELECT to_jsonb(t) FROM track t WHERE t.id = ANY(:p)", {"p": pistas}),
        "track_artist": (
            "SELECT to_jsonb(t) FROM track_artist t WHERE t.track_id = ANY(:p) OR t.artist_id = ANY(:a)",
            {"p": pistas, "a": artistas},
        ),
        "artist_provider_ref": (
            "SELECT to_jsonb(t) FROM artist_provider_ref t WHERE t.artist_id = ANY(:a)",
            {"a": artistas},
        ),
        "followed_artist": (
            "SELECT to_jsonb(t) FROM followed_artist t WHERE t.artist_id = ANY(:a)",
            {"a": artistas},
        ),
    }
    resultado: dict[tuple, dict] = {}
    for tabla, (sql, params) in consultas.items():
        filas = (await connection.execute(text(sql), params)).scalars().all()
        for fila in filas:
            normalizada = {columna: _etiquetar(valor, etiquetas) for columna, valor in dict(fila).items()}
            if tabla == "followed_artist":
                clave = (normalizada["user_id"], normalizada["artist_id"])
            else:
                clave = _clave(tabla, normalizada)
            assert (tabla, *clave) not in resultado, f"clave duplicada {tabla} {clave}"
            resultado[(tabla, *clave)] = normalizada
    return resultado


async def _tomar(settings: Settings, mundo: _Mundo, usuarios: tuple[uuid.UUID, ...]) -> dict[tuple, dict]:
    resultado: dict = {}

    async def leer(connection: AsyncConnection) -> None:
        resultado.update(await _foto(connection, mundo, usuarios))

    await sembrar(settings, leer)
    return resultado


@pytest.fixture
async def mundos_a_limpiar(test_db_env: Settings, actor):  # noqa: F811
    lista: list[_Mundo] = []
    extras: dict[str, list] = {"caratulas": [], "usuarios": []}
    yield lista, extras
    await _limpiar(test_db_env, lista)
    for caratula in extras["caratulas"]:
        await _owner(test_db_env, "DELETE FROM artwork WHERE id = :i", {"i": caratula})
    for usuario in extras["usuarios"]:
        await _owner(test_db_env, "DELETE FROM app_user WHERE id = :i", {"i": usuario})


async def test_fusionar_y_deshacer_devuelve_el_estado_completo(
    test_db_env: Settings, actor, mundos_a_limpiar
) -> None:
    lista, extras = mundos_a_limpiar
    usuario_1 = actor[0]
    usuario_2, _ = await _insert_user(test_db_env)
    extras["usuarios"].append(usuario_2)
    usuarios = (usuario_1, usuario_2)
    ahora = datetime.now(timezone.utc)
    canal = f"canal-i62-{uuid.uuid4().hex}"
    caratula = uuid.uuid4()
    extras["caratulas"].append(caratula)
    capturado: dict = {}

    async def fill(connection: AsyncConnection) -> None:
        a = await insertar_artista(connection, "Artista A")
        b = await insertar_artista(connection, "Artista B")
        choca = await insertar_pista_de(connection, a, "I62 de A con credito que choca")
        sin_choque = await insertar_pista_de(connection, a, "I62 de A sin choque")
        de_b = await insertar_pista_de(connection, b, "I62 propia de B")
        # Mismo (pista, artista=B, role) que el de A en `choca`: el merge borra el de A.
        await connection.execute(
            text("INSERT INTO track_artist (track_id, artist_id, role, position) VALUES (:t, :b, 'primary', 1)"),
            {"t": choca, "b": b},
        )
        await insertar_referencia(connection, a, canal)
        # A con caratula y B sin ella: entra el paso 9.
        await connection.execute(
            text("INSERT INTO artwork (id, kind, state, content_hash) VALUES (:id, 'cover', 'available', :h)"),
            {"id": caratula, "h": uuid.uuid4().hex * 2},
        )
        await connection.execute(text("UPDATE artist SET artwork_id = :w WHERE id = :a"), {"w": caratula, "a": a})
        seguimientos = [
            (usuario_1, a, ahora - timedelta(days=10)),
            (usuario_2, a, ahora - timedelta(days=30)),  # el mas antiguo: lo que debe sobrevivir en B (LEAST)
            (usuario_2, b, ahora - timedelta(days=5)),
        ]
        for usuario, artista, cuando in seguimientos:
            await connection.execute(
                text("INSERT INTO followed_artist (user_id, artist_id, followed_at) VALUES (:u, :a, :f)"),
                {"u": usuario, "a": artista, "f": cuando},
            )
        capturado.update(
            a=a,
            b=b,
            titulos={
                choca: "I62 de A con credito que choca",
                sin_choque: "I62 de A sin choque",
                de_b: "I62 propia de B",
            },
        )

    await sembrar(test_db_env, fill)
    mundo = _Mundo(capturado["a"], capturado["b"], capturado["titulos"], canal)
    lista.append(mundo)

    antes = await _tomar(test_db_env, mundo, usuarios)
    # Foto no vacua: las cinco tablas, y el seguimiento doble de usuario_2 (tres filas de seguimiento).
    assert {clave[0] for clave in antes} == {
        "artist",
        "track",
        "track_artist",
        "artist_provider_ref",
        "followed_artist",
    }
    assert sum(1 for clave in antes if clave[0] == "followed_artist") == 3

    merge_id = await _fusionar(test_db_env, actor, mundo.absorbido, mundo.superviviente)
    fusionado = await _tomar(test_db_env, mundo, usuarios)

    # Control: la foto intermedia tiene que diferir de la primera, o la foto estaria ciega.
    diferencias_del_merge = _diferencias(antes, fusionado)
    assert diferencias_del_merge
    columnas = {(tabla, columna) for tabla, _, columna, _, _ in diferencias_del_merge}
    assert ("artist", "merged_into_id") in columnas
    assert ("artist", "artwork_id") in columnas
    assert ("artist_provider_ref", "artist_id") in columnas
    assert ("track", "primary_artist_id") in columnas
    assert any(tabla == "followed_artist" for tabla, _ in columnas)
    # El credito que choca desaparece en el merge (fila de A borrada).
    assert any(tabla == "track_artist" and columna == "<fila>" for tabla, _, columna, _, _ in diferencias_del_merge)
    # LEAST: el seguimiento de usuario_2 en B pasa a la fecha mas antigua (la de A).
    seguimiento_b = fusionado[("followed_artist", "U1", "B")]
    assert seguimiento_b["followed_at"] == antes[("followed_artist", "U1", "A")]["followed_at"]
    assert seguimiento_b["followed_at"] != antes[("followed_artist", "U1", "B")]["followed_at"]

    await _deshacer(test_db_env, actor, merge_id)
    despues = await _tomar(test_db_env, mundo, usuarios)

    assert _diferencias(antes, despues) == set()
