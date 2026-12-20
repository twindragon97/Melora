"""Bucle del worker que lee ListenBrainz y MusicBrainz para el grafo compartido.

Cada turno calcula el acceso a proveedores como el resto del worker (puerta de Last.fm + entradas del grafo)
y, sólo si a ListenBrainz se le puede pedir alguna capacidad, llama al lector por artista y al de etiquetas.
El token de instancia llega a cada turno como parámetro; no se guarda ni se escribe en ningún log.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.listenbrainz.graph_writer import PostgresListenBrainzGraphStore
from melora.listenbrainz.state_store import PostgresListenBrainzStateStore
from melora.personalization.graph_inputs_reader import read_graph_inputs
from melora.personalization.graph_provider_access import (
    LISTENBRAINZ,
    GraphProviderAccess,
    graph_provider_access,
)
from melora.platform.config import load_lastfm_credentials, load_listenbrainz_token
from melora.platform.service_pacer import ServicePacer
from melora.providers.listenbrainz import ListenBrainzAdapter
from melora.worker.listenbrainz_reader import ListenBrainzArtistReader, ListenBrainzTagReader, ReaderTurn

logger = logging.getLogger(__name__)

#: Espera cuando el turno no escribió nada (o no había nada pedible).
IDLE_SECONDS = 60.0
#: Espera tras un turno que escribió filas: hay más trabajo probable y los limitadores ya espacian las peticiones.
BUSY_SECONDS = 5.0
#: Espera tras el primer límite del servicio; se duplica con cada turno limitado seguido sin avance.
RATE_LIMITED_BASE_SECONDS = 5.0
#: Tope de esa espera creciente.
RATE_LIMITED_SECONDS = 5 * 60.0
#: Plazo de la petición HTTP del cliente; el adaptador pone además su propio plazo total por petición.
HTTP_TIMEOUT = httpx.Timeout(60.0, connect=5.0)


@dataclass(frozen=True, slots=True)
class ListenBrainzTurn:
    artist_reader: ListenBrainzArtistReader
    tag_reader: ListenBrainzTagReader
    read_access: Callable[[], Awaitable[GraphProviderAccess]]
    read_token: Callable[[], str | None]

    async def run(self) -> ReaderTurn:
        access = await self.read_access()
        if not any(LISTENBRAINZ in providers for providers in access.fetchable.values()):
            return ReaderTurn(0)
        artists = await self.artist_reader.run_turn(access, token=self.read_token())
        if artists.rate_limited_capability is not None:
            return artists
        tags = await self.tag_reader.run_turn(access)
        return ReaderTurn(artists.rows_written + tags.rows_written, tags.rate_limited_capability)


def build_listenbrainz_http_client() -> httpx.AsyncClient:
    """Sin variables de entorno de proxy y sin redirecciones: la cabecera con el token no sale a otro destino."""
    return httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=HTTP_TIMEOUT)


def build_listenbrainz_turn(
    engine: AsyncEngine, client: httpx.AsyncClient, *, musicbrainz_pacer: ServicePacer, version: str
) -> ListenBrainzTurn:
    provider = ListenBrainzAdapter(
        client=client, pacer=ServicePacer(), version=version, musicbrainz_pacer=musicbrainz_pacer
    )
    graph_store = PostgresListenBrainzGraphStore(engine)
    health = PostgresListenBrainzStateStore(engine)

    async def read_access() -> GraphProviderAccess:
        async with engine.connect() as connection:
            inputs = await read_graph_inputs(
                connection,
                lastfm_key_configured=load_lastfm_credentials() is not None,
                skip_failing_listenbrainz=False,
            )
        return graph_provider_access(inputs)

    def read_token() -> str | None:
        token = load_listenbrainz_token()
        return None if token is None else token.value

    return ListenBrainzTurn(
        artist_reader=ListenBrainzArtistReader(provider=provider, store=graph_store, health=health),
        tag_reader=ListenBrainzTagReader(provider=provider, store=graph_store, health=health),
        read_access=read_access,
        read_token=read_token,
    )


def consecutive_limited_turns(turn: ReaderTurn, previous: int) -> int:
    """Turnos limitados seguidos sin avance; un turno con filas escritas o sin límite reinicia la cuenta."""
    if turn.rate_limited_capability is None or turn.rows_written > 0:
        return 0
    return previous + 1


def seconds_before_next_turn(turn: ReaderTurn, consecutive_limited: int = 0) -> float:
    """`consecutive_limited` ya incluye este turno (ver `consecutive_limited_turns`).

    Los límites sueltos de MusicBrainz no deben costar minutos: sólo una racha sin avance escala hasta el tope.
    """
    if turn.rate_limited_capability is not None:
        doublings = min(max(consecutive_limited - 1, 0), 20)
        return min(RATE_LIMITED_BASE_SECONDS * 2**doublings, RATE_LIMITED_SECONDS)
    return BUSY_SECONDS if turn.rows_written > 0 else IDLE_SECONDS


async def run_listenbrainz_loop(
    stop_event: asyncio.Event, *, run_turn: Callable[[], Awaitable[ReaderTurn]]
) -> None:
    """Un turno tras otro hasta `stop_event`; un turno roto se registra por su tipo y se reintenta tras la espera."""
    limited_in_a_row = 0
    while not stop_event.is_set():
        try:
            turn = await run_turn()
            limited_in_a_row = consecutive_limited_turns(turn, limited_in_a_row)
            delay = seconds_before_next_turn(turn, limited_in_a_row)
        except Exception as error:  # noqa: BLE001 - un turno roto no tumba el bucle
            logger.error("listenbrainz: el turno ha fallado (%s)", type(error).__name__)
            delay = IDLE_SECONDS
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
