"""Pacer real para las integraciones de Last.fm: `PostgresPacerStore` y reloj inyectable (M23a S5i).

Las cubetas del pacer arrancan vacías y se llenan con el reloj. Aquí el reloj es un doble:

- `generous=True` (por defecto) avanza 100 s en cada lectura, así que toda cubeta está llena y las pruebas
  que no tratan del ritmo no dependen del tiempo;
- `generous=False` lo congela: las cubetas siguen vacías y no hay permiso hasta que el test llame a `advance`.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.gate_store import PostgresPacerStore
from melora.lastfm.pacer import LastFmPacer, PacerSettings

_STEP_SECONDS = 100.0


class PacerClock:
    def __init__(self, *, generous: bool = True) -> None:
        self.now = 1000.0
        self.generous = generous

    def __call__(self) -> float:
        if self.generous:
            self.now += _STEP_SECONDS
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_pacer(engine: AsyncEngine, clock: PacerClock | None = None) -> LastFmPacer:
    return LastFmPacer(PostgresPacerStore(engine), PacerSettings(), clock or PacerClock())
