"""I6-1 (M24d-2): el merge REAL de artistas (0074) deja el mismo estado que `sembrar_forma_post_merge`.

Los cinco ficheros `test_artist_*_s10a[1-5].py` siembran a mano el estado posterior a la fusion. Aqui se
comprueba esa suposicion: se monta el mismo mundo antes de fusionar, se ejecuta `catalog_merge_artists` y se
compara, columna por columna, con la forma sembrada en las cinco tablas de §4.4 (`artist`, `track`,
`track_artist`, `artist_provider_ref`, `followed_artist`).

Control positivo: `sembrar_forma_52` deja a proposito dos columnas sin reescribir; el comparador tiene que
detectar exactamente esas dos.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.config import Settings
from tests.integration.seed_merged_artist import (
    insertar_artista,
    insertar_pista_de,
    insertar_referencia,
    sembrar,
    sembrar_forma_52,
    sembrar_forma_post_merge,
)
from tests.integration.test_catalog_merge_tracks_skeleton import _owner, actor  # noqa: F401  (actor es fixture)
from tests.integration.test_catalog_undo_merge_artists_gate import _fusionar

_TITULO_DE_A = "Pista de A reescrita"
_TITULO_52_DE_A = "Pista colgada de A"
_TITULO_52_DE_B = "Pista propia de B"

# Columnas volatiles: marcas de tiempo (`*_at`) y la clave de variante, que el sembrador genera al azar.
_VOLATILES = {"variant_key"}


@dataclass
class _Mundo:
    absorbido: uuid.UUID
    superviviente: uuid.UUID
    titulos: dict[uuid.UUID, str]  # id de pista -> etiqueta estable
    canal: str | None = None
    pistas: tuple[uuid.UUID, ...] = ()


def _etiquetar(valor, etiquetas: dict[str, str]):
    return etiquetas.get(valor, valor) if isinstance(valor, str) else valor


async def _instantanea(connection: AsyncConnection, mundo: _Mundo) -> dict[tuple, dict]:
    """Todas las columnas de las filas del mundo en las cinco tablas, con ids sustituidos por etiquetas."""
    etiquetas = {str(mundo.absorbido): "A", str(mundo.superviviente): "B"}
    etiquetas.update({str(pista): f"T[{titulo}]" for pista, titulo in mundo.titulos.items()})
    if mundo.canal:
        etiquetas[mundo.canal] = "CANAL"
    artistas = [mundo.absorbido, mundo.superviviente]
    pistas = list(mundo.titulos)

    async def filas(sql: str, **params) -> list[dict]:
        resultado = await connection.execute(text(sql), params)
        return [dict(fila) for fila in resultado.scalars().all()]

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
        for fila in await filas(sql, **params):
            normalizada = {
                columna: _etiquetar(valor, etiquetas)
                for columna, valor in fila.items()
                if not columna.endswith("_at") and columna not in _VOLATILES
            }
            clave = _clave(tabla, normalizada)
            assert (tabla, *clave) not in resultado, f"clave duplicada {tabla} {clave}"
            resultado[(tabla, *clave)] = normalizada
    return resultado


def _clave(tabla: str, fila: dict) -> tuple:
    if tabla == "artist":
        return (fila["id"],)
    if tabla == "track":
        return (fila["id"],)
    if tabla == "track_artist":
        return (fila["track_id"], fila["role"], fila["position"])
    if tabla == "artist_provider_ref":
        return (fila["provider"], fila["external_id"])
    return (str(fila["user_id"]), "seguimiento")  # followed_artist: un seguimiento por usuario en cada mundo


def _diferencias(sembrado: dict, real: dict) -> set[tuple[str, str, str, object, object]]:
    """Conjunto de (tabla, clave, columna, valor_sembrado, valor_real) que no coinciden."""
    diferencias: set = set()
    for clave in sembrado.keys() | real.keys():
        a, b = sembrado.get(clave), real.get(clave)
        if a is None or b is None:
            diferencias.add((clave[0], str(clave[1:]), "<fila>", a is not None, b is not None))
            continue
        for columna in a.keys() | b.keys():
            if a.get(columna) != b.get(columna):
                diferencias.add((clave[0], str(clave[1:]), columna, a.get(columna), b.get(columna)))
    return diferencias


async def _leer(settings: Settings, mundo: _Mundo) -> dict[tuple, dict]:
    resultado: dict = {}

    async def leer(connection: AsyncConnection) -> None:
        resultado.update(await _instantanea(connection, mundo))

    await sembrar(settings, leer)
    return resultado


async def _limpiar(settings: Settings, mundos: list[_Mundo]) -> None:
    for mundo in mundos:
        artistas = {"a": mundo.absorbido, "b": mundo.superviviente}
        for pista in mundo.titulos:
            await _owner(
                settings,
                "WITH ligados AS (DELETE FROM track_asset WHERE track_id = :p RETURNING asset_id) "
                "DELETE FROM audio_asset WHERE id IN (SELECT asset_id FROM ligados)",
                {"p": pista},
            )
        await _owner(settings, "DELETE FROM catalog_merge", {})
        await _owner(settings, "DELETE FROM followed_artist WHERE artist_id IN (:a, :b)", artistas)
        await _owner(settings, "DELETE FROM artist_provider_ref WHERE artist_id IN (:a, :b)", artistas)
        for pista in mundo.titulos:
            await _owner(settings, "DELETE FROM track_artist WHERE track_id = :p", {"p": pista})
            await _owner(settings, "DELETE FROM track WHERE id = :p", {"p": pista})
        await _owner(settings, "DELETE FROM artist WHERE id IN (:a, :b)", artistas)


async def _mundo_sembrado(settings: Settings, user_id: uuid.UUID, canal: str) -> _Mundo:
    capturado: dict = {}

    async def fill(connection: AsyncConnection) -> None:
        capturado["m"] = await sembrar_forma_post_merge(connection, canal=canal, seguido_por=user_id)

    await sembrar(settings, fill)
    m = capturado["m"]
    return _Mundo(m.absorbido, m.superviviente, {m.pista: _TITULO_DE_A}, canal)


async def _mundo_real(settings: Settings, actor_ids, canal: str) -> _Mundo:
    capturado: dict = {}

    async def fill(connection: AsyncConnection) -> None:
        a = await insertar_artista(connection, "Artista A")
        b = await insertar_artista(connection, "Artista B")
        pista = await insertar_pista_de(connection, a, _TITULO_DE_A)
        await insertar_referencia(connection, a, canal)
        await connection.execute(
            text("INSERT INTO followed_artist (user_id, artist_id, followed_at) VALUES (:u, :a, now())"),
            {"u": actor_ids[0], "a": a},
        )
        capturado.update(a=a, b=b, pista=pista)

    await sembrar(settings, fill)
    mundo = _Mundo(capturado["a"], capturado["b"], {capturado["pista"]: _TITULO_DE_A}, canal)
    await _fusionar(settings, actor_ids, mundo.absorbido, mundo.superviviente)
    return mundo


@pytest.fixture
async def mundos_a_limpiar(test_db_env: Settings):
    lista: list[_Mundo] = []
    yield lista
    await _limpiar(test_db_env, lista)


async def test_el_merge_real_deja_la_forma_que_siembra_el_sembrador(
    test_db_env: Settings, actor, mundos_a_limpiar: list[_Mundo]
) -> None:
    sufijo = uuid.uuid4().hex
    sembrado = await _mundo_sembrado(test_db_env, actor[0], f"canal-sembrado-{sufijo}")
    mundos_a_limpiar.append(sembrado)
    real = await _mundo_real(test_db_env, actor, f"canal-real-{sufijo}")
    mundos_a_limpiar.append(real)

    instantanea_sembrada = await _leer(test_db_env, sembrado)
    instantanea_real = await _leer(test_db_env, real)

    # Las cinco tablas tienen que estar representadas: si no, la igualdad seria vacua.
    assert {clave[0] for clave in instantanea_real} == {
        "artist",
        "track",
        "track_artist",
        "artist_provider_ref",
        "followed_artist",
    }
    assert _diferencias(instantanea_sembrada, instantanea_real) == set()


async def test_el_comparador_detecta_las_dos_columnas_de_la_forma_52(
    test_db_env: Settings, actor, mundos_a_limpiar: list[_Mundo]
) -> None:
    capturado: dict = {}

    async def fill(connection: AsyncConnection) -> None:
        capturado["m"] = await sembrar_forma_52(connection)

    await sembrar(test_db_env, fill)
    m = capturado["m"]

    async def propia_de_b(connection: AsyncConnection) -> None:
        resultado = await connection.execute(
            text("SELECT id FROM track WHERE primary_artist_id = :b AND title = :t"),
            {"b": m.superviviente, "t": _TITULO_52_DE_B},
        )
        capturado["propia"] = resultado.scalar_one()

    await sembrar(test_db_env, propia_de_b)
    sembrado = _Mundo(
        m.absorbido,
        m.superviviente,
        {m.pista: _TITULO_52_DE_A, capturado["propia"]: _TITULO_52_DE_B},
    )
    mundos_a_limpiar.append(sembrado)

    # Mundo real equivalente: las mismas dos pistas, fusionadas de verdad.
    real_ids: dict = {}

    async def fill_real(connection: AsyncConnection) -> None:
        a = await insertar_artista(connection, "Artista A")
        b = await insertar_artista(connection, "Artista B")
        real_ids.update(
            a=a,
            b=b,
            de_a=await insertar_pista_de(connection, a, _TITULO_52_DE_A),
            de_b=await insertar_pista_de(connection, b, _TITULO_52_DE_B),
        )

    await sembrar(test_db_env, fill_real)
    real = _Mundo(
        real_ids["a"],
        real_ids["b"],
        {real_ids["de_a"]: _TITULO_52_DE_A, real_ids["de_b"]: _TITULO_52_DE_B},
    )
    mundos_a_limpiar.append(real)
    await _fusionar(test_db_env, actor, real.absorbido, real.superviviente)

    diferencias = _diferencias(await _leer(test_db_env, sembrado), await _leer(test_db_env, real))

    assert {(tabla, columna) for tabla, _, columna, _, _ in diferencias} == {
        ("track", "primary_artist_id"),
        ("track_artist", "artist_id"),
    }
    assert len(diferencias) == 2
    for _, clave, _, valor_sembrado, valor_real in diferencias:
        assert _TITULO_52_DE_A in clave
        assert (valor_sembrado, valor_real) == ("A", "B")
