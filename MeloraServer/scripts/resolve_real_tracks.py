"""Resuelve canciones reales contra YouTube Music y enseña qué decidió y por qué.

Es la única prueba que ejercita M11 **entero**: el adaptador real, la red real,
las cuatro etapas, los filtros, el score y las bandas. Todo lo demás de la
batería corre sin red a propósito (`m11-matching.md` §6), y eso es lo correcto
para fijar reglas -- pero no demuestra que el conjunto funcione contra el
proveedor de verdad.

    MELORA_DB_NAME=melora_ci .venv/Scripts/python.exe scripts/resolve_real_tracks.py

No escribe nada: ni en la base, ni en la pool. Solo consulta y cuenta.

**Los casos están elegidos para que duela.** Una pista fácil no prueba nada; lo
que interesa es si distingue un estudio de un directo, si tolera un remaster, si
rechaza un remix y si una canción con apóstrofo tipográfico sigue encontrándose.
Los resultados **no se afirman**: YouTube Music cambia su catálogo y su
relevancia, así que esto es una herramienta de inspección, no una prueba
automática. Por eso vive en `scripts/` y no en `tests/`.
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass

sys.path.insert(0, "src")

from melora.matching.models import MatchTarget, Resolution, ResolutionState  # noqa: E402
from melora.matching.resolver import resolve  # noqa: E402
from melora.matching.settings import MatchingSettings  # noqa: E402
from melora.providers.factory import build_catalog_provider  # noqa: E402


@dataclass(frozen=True, slots=True)
class Caso:
    """Un objetivo y qué se espera aprender de él."""

    objetivo: MatchTarget
    porque: str


_CASOS = (
    Caso(
        MatchTarget(
            title="Bohemian Rhapsody",
            artists=("Queen",),
            album="A Night at the Opera",
            duration_s=354,
        ),
        "el caso fácil: tiene que resolver solo y en banda Alta",
    ),
    Caso(
        MatchTarget(
            title="Don't Stop Me Now",
            artists=("Queen",),
            album="Jazz",
            duration_s=209,
        ),
        "apóstrofo: el baseline falla aquí si la grafía no coincide (FN-2)",
    ),
    Caso(
        MatchTarget(
            title="Bohemian Rhapsody (Live Aid)",
            artists=("Queen",),
            duration_s=360,
        ),
        "un directo: no puede devolver la toma de estudio",
    ),
    Caso(
        MatchTarget(
            title="Smells Like Teen Spirit",
            artists=("Nirvana",),
            album="Nevermind",
            duration_s=301,
        ),
        "una canción con muchísimas versiones y covers en el catálogo",
    ),
    Caso(
        MatchTarget(
            title="Esta Canción No Existe En Ninguna Parte 12345",
            artists=("Artista Que No Existe 98765",),
            duration_s=200,
        ),
        "no existe: tiene que decir que no, no inventarse algo",
    ),
)


def _describe(resolution: Resolution) -> str:
    if resolution.state is ResolutionState.RESOLVED_AUTO:
        elegido = resolution.chosen
        assert elegido is not None
        artistas = ", ".join(a.name for a in elegido.candidate.artists) or "(sin artista)"
        return (
            f"RESUELTO  {elegido.candidate.title!r} — {artistas}\n"
            f"            banda {elegido.band.value}, score {elegido.score}, "
            f"etapa {elegido.stage.value}\n"
            f"            {elegido.breakdown.as_dict()}"
        )
    if resolution.state is ResolutionState.NEEDS_CHOICE:
        lineas = [f"PREGUNTA  {len(resolution.alternatives)} candidatos:"]
        for scored in resolution.alternatives[:3]:
            artistas = ", ".join(a.name for a in scored.candidate.artists) or "(sin artista)"
            lineas.append(
                f"            [{scored.score:3}] {scored.candidate.title!r} — {artistas}"
            )
            if scored.degradations:
                lineas.append(f"                  porque: {'; '.join(scored.degradations)}")
        return "\n".join(lineas)
    if resolution.state is ResolutionState.TRANSIENT_FAILURE:
        return f"FALLO     transitorio ({resolution.failure_kind}) — reintentable"
    return f"{resolution.state.value.upper()}"


async def main() -> int:
    provider = build_catalog_provider()
    settings = MatchingSettings()
    print(f"Resolviendo {len(_CASOS)} casos contra YouTube Music real.\n")

    try:
        for caso in _CASOS:
            objetivo = caso.objetivo
            artistas = ", ".join(objetivo.artists) or "(sin artista)"
            print(f"· {objetivo.title!r} — {artistas}")
            print(f"  ({caso.porque})")
            resolution = await resolve(objetivo, provider, settings)
            print(f"  {_describe(resolution)}")
            if resolution.discarded:
                motivos: dict[str, int] = {}
                for discarded in resolution.discarded:
                    motivos[discarded.reason.value] = motivos.get(discarded.reason.value, 0) + 1
                resumen = ", ".join(f"{k}×{v}" for k, v in sorted(motivos.items()))
                print(f"            descartados: {resumen}")
            print()
    finally:
        await provider.aclose()

    print("Nada de esto se ha escrito: el script solo consulta.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
