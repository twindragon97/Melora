"""¿Cada cuántas pistas de una playlist preguntaría Melora?

La pregunta del owner, y no estaba contestada: *"si le doy a descargar una
playlist esta ventana se abrirá 30-40 veces"*. La respuesta honesta era «no lo
sé», porque los umbrales son hipótesis sin calibrar (D-60) y nadie había
contado.

Esto cuenta. Resuelve una playlist de 30 canciones contra YouTube Music real y
reparte el resultado en las cuatro salidas del contrato: resuelta sola, pregunta,
no encontrada, fallo transitorio.

    MELORA_DB_NAME=melora_ci python scripts/measure_ask_rate.py

No escribe nada: ni en la base, ni en la pool.

**La parte débil de esta medición, dicha por delante.** Los metadatos de abajo
están escritos a mano, y la duración es lo más frágil: el umbral de «coincide
con exactitud» son 3 segundos, así que un error mío de 4 segundos cuenta como
una degradación que una importación de Spotify real no tendría. Eso hace la
medición **pesimista**: la tasa real con metadatos de Spotify debería ser igual
o mejor, nunca peor. Si aun así sale baja, la respuesta es tranquilizadora.

Y es una foto, no una garantía: YouTube Music cambia su catálogo y su orden de
relevancia sin avisar. Por eso vive en `scripts/` y no entre las pruebas.
"""

from __future__ import annotations

import asyncio
import sys
from collections import Counter

sys.path.insert(0, "src")

from melora.matching.models import (  # noqa: E402
    Band,
    MatchTarget,
    Resolution,
    ResolutionState,
)
from melora.matching.resolver import resolve  # noqa: E402
from melora.matching.settings import MatchingSettings  # noqa: E402
from melora.providers.factory import build_catalog_provider  # noqa: E402

#: Treinta canciones conocidas, del tipo que llena una playlist de verdad: rock
#: clásico, pop, metal, algo de hip hop y algo en español. Deliberadamente
#: variadas en dificultad -- hay temas con videoclip famoso, con remasters, con
#: directos célebres y con colaboraciones --, porque una lista de treinta
#: canciones fáciles mediría lo fácil.
_PLAYLIST: tuple[tuple[str, tuple[str, ...], str, int], ...] = (
    ("Bohemian Rhapsody", ("Queen",), "A Night at the Opera", 354),
    ("Thunderstruck", ("AC/DC",), "The Razors Edge", 292),
    ("Smells Like Teen Spirit", ("Nirvana",), "Nevermind", 301),
    ("Enter Sandman", ("Metallica",), "Metallica", 331),
    ("Back in Black", ("AC/DC",), "Back in Black", 255),
    ("Stairway to Heaven", ("Led Zeppelin",), "Led Zeppelin IV", 482),
    ("Hotel California", ("Eagles",), "Hotel California", 391),
    ("Sweet Child O' Mine", ("Guns N' Roses",), "Appetite for Destruction", 356),
    ("Billie Jean", ("Michael Jackson",), "Thriller", 294),
    ("Like a Rolling Stone", ("Bob Dylan",), "Highway 61 Revisited", 369),
    ("Imagine", ("John Lennon",), "Imagine", 183),
    ("Wonderwall", ("Oasis",), "(What's the Story) Morning Glory?", 258),
    ("Creep", ("Radiohead",), "Pablo Honey", 238),
    ("Losing My Religion", ("R.E.M.",), "Out of Time", 268),
    ("With or Without You", ("U2",), "The Joshua Tree", 236),
    ("Every Breath You Take", ("The Police",), "Synchronicity", 253),
    ("Africa", ("Toto",), "Toto IV", 295),
    ("Take On Me", ("a-ha",), "Hunting High and Low", 225),
    ("Don't Stop Believin'", ("Journey",), "Escape", 251),
    ("Master of Puppets", ("Metallica",), "Master of Puppets", 515),
    ("Paranoid", ("Black Sabbath",), "Paranoid", 170),
    ("Purple Haze", ("The Jimi Hendrix Experience",), "Are You Experienced", 170),
    ("Lose Yourself", ("Eminem",), "8 Mile", 326),
    ("In Da Club", ("50 Cent",), "Get Rich or Die Tryin'", 193),
    ("Rolling in the Deep", ("Adele",), "21", 228),
    ("Somebody That I Used to Know", ("Gotye", "Kimbra"), "Making Mirrors", 244),
    ("Bailando", ("Enrique Iglesias", "Descemer Bueno", "Gente de Zona"), "Sex and Love", 243),
    ("La Camisa Negra", ("Juanes",), "Mi Sangre", 216),
    ("Clandestino", ("Manu Chao",), "Clandestino", 150),
    ("Entre Dos Tierras", ("Héroes del Silencio",), "Senderos de Traición", 325),
)


def _outcome(resolution: Resolution) -> str:
    if resolution.state is ResolutionState.RESOLVED_AUTO:
        return "resuelta sola"
    if resolution.state is ResolutionState.NEEDS_CHOICE:
        return "PREGUNTA"
    if resolution.state is ResolutionState.NO_CANDIDATES:
        return "no encontrada"
    return resolution.state.value


async def main() -> int:
    provider = build_catalog_provider()
    settings = MatchingSettings()
    salidas: Counter[str] = Counter()
    motivos: Counter[str] = Counter()
    cuantas_ofrece: Counter[int] = Counter()

    print(f"Resolviendo {len(_PLAYLIST)} canciones contra YouTube Music real.\n")
    try:
        for title, artists, album, duration_s in _PLAYLIST:
            target = MatchTarget(
                title=title, artists=artists, album=album, duration_s=duration_s
            )
            resolution = await resolve(target, provider, settings)
            salida = _outcome(resolution)
            salidas[salida] += 1

            detalle = ""
            if resolution.state is ResolutionState.NEEDS_CHOICE:
                cuantas_ofrece[len(resolution.alternatives)] += 1
                mejor = resolution.alternatives[0]
                for razon in mejor.degradations:
                    motivos[razon] += 1
                detalle = (
                    f"  [{mejor.score:3}/{mejor.band.value}] "
                    f"{len(resolution.alternatives)} candidata(s) · "
                    f"{'; '.join(mejor.degradations) or 'sin degradaciones'}"
                )
            elif resolution.state is ResolutionState.RESOLVED_AUTO:
                elegida = resolution.chosen
                assert elegida is not None
                detalle = f"  [{elegida.score:3}/{elegida.band.value}]"

            print(f"{salida:>14} · {title[:38]:38}{detalle}")
    finally:
        await provider.aclose()

    total = len(_PLAYLIST)
    preguntas = salidas["PREGUNTA"]
    print(f"\n{'=' * 70}")
    print(f"De {total} canciones:")
    for salida, cuantas in salidas.most_common():
        print(f"  {cuantas:3} ({cuantas * 100 // total:3}%)  {salida}")
    print(f"\nLa ventana se abriria {preguntas} de {total} veces "
          f"({preguntas * 100 // total}%).")

    if motivos:
        print("\nPor que pregunta (degradacion de la mejor candidata):")
        for razon, cuantas in motivos.most_common():
            print(f"  {cuantas:3}  {razon}")
    if cuantas_ofrece:
        print("\nCuantas candidatas ofreceria cada vez:")
        for cuantas, veces in sorted(cuantas_ofrece.items()):
            print(f"  {veces:3} veces con {cuantas} candidata(s)")

    altas = sum(
        1
        for _ in ()
    )
    del altas  # placeholder retirado: el reparto de arriba ya lo dice todo
    print(f"\n{'=' * 70}")
    print("Medicion pesimista a proposito: las duraciones estan escritas a mano")
    print("y el umbral de exactitud son 3 s, asi que un error mio cuenta como")
    print("degradacion que una importacion de Spotify real no tendria.")
    print("Nada de esto se ha escrito: el script solo consulta.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
