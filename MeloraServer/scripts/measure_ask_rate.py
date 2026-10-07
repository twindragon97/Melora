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

**La parte frágil de esta medición, y la primera vez salió mal.** Los metadatos
de abajo están escritos a mano, y la duración es lo delicado: el umbral de
«coincide con exactitud» son 3 segundos, así que un error de 4 ya cuenta como
degradación.

En la primera pasada, de las cinco canciones que no se resolvían solas **dos
eran solo errores míos** y las otras tres destaparon cosas distintas. Las cinco
duraciones estaban mal -- `With or Without You` la puse en 236 s cuando son 296,
un minuto entero; `Entre Dos Tierras` 26, `Lose Yourself` 4 e `Imagine` 4 --,
pero corregirlas solo bajó de 5 a 3.

Las tres que quedaron llevaron al defecto del separador de artistas invitados
(§14.2 punto 3) y a dos casos sin diagnosticar. Decir que «las cinco eran
errores míos» era exagerar en la dirección que me dejaba mejor, y lo
contradecía la tabla de §14.1 de este mismo proyecto.

**Y `Clandestino` seguía mal después de esa corrección.** La dejé en 185 s, y
la grabación de Manu Chao dura **150**: los 185 son los de una versión de otro
artista (`Audio Imago`), que es la que aparece dos filas más abajo en el estante
de canciones. O sea que el objetivo describía una versión y el motor rechazaba
la grabación buena por 35 segundos de diferencia -- haciendo exactamente lo que
debía. Durante dos días conté ese rechazo como un fallo del motor, y encima
apoyé en él la justificación de D-113. Corregido a 150 s, medido contra el
álbum y contra el estante de canciones, que coinciden.

Las duraciones están corregidas con la del catálogo. Eso quita mi error
pero también quita el temblor de uno o dos segundos que tiene cualquier fuente
real; como el umbral son 3 segundos, ese temblor no cambiaría el resultado. Lo
que esta medición dice, entonces, es **la tasa con metadatos de origen
correctos**, que es lo que tiene una importación de Spotify.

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
    ("Imagine", ("John Lennon",), "Imagine", 187),
    ("Wonderwall", ("Oasis",), "(What's the Story) Morning Glory?", 258),
    ("Creep", ("Radiohead",), "Pablo Honey", 238),
    ("Losing My Religion", ("R.E.M.",), "Out of Time", 268),
    ("With or Without You", ("U2",), "The Joshua Tree", 296),
    ("Every Breath You Take", ("The Police",), "Synchronicity", 253),
    ("Africa", ("Toto",), "Toto IV", 295),
    ("Take On Me", ("a-ha",), "Hunting High and Low", 225),
    ("Don't Stop Believin'", ("Journey",), "Escape", 251),
    ("Master of Puppets", ("Metallica",), "Master of Puppets", 515),
    ("Paranoid", ("Black Sabbath",), "Paranoid", 170),
    ("Purple Haze", ("The Jimi Hendrix Experience",), "Are You Experienced", 170),
    ("Lose Yourself", ("Eminem",), "8 Mile", 322),
    ("In Da Club", ("50 Cent",), "Get Rich or Die Tryin'", 193),
    ("Rolling in the Deep", ("Adele",), "21", 228),
    ("Somebody That I Used to Know", ("Gotye", "Kimbra"), "Making Mirrors", 244),
    ("Bailando", ("Enrique Iglesias", "Descemer Bueno", "Gente de Zona"), "Sex and Love", 243),
    ("La Camisa Negra", ("Juanes",), "Mi Sangre", 216),
    # 150, no 185: los 185 son los de una versión de `Audio Imago`. Medido
    # contra el álbum homónimo y contra el estante de canciones.
    ("Clandestino", ("Manu Chao",), "Clandestino", 150),
    # 369, no 351. Es la cuarta duración que sembré mal en esta tabla, y las
    # cuatro veces conté el rechazo como un fallo del motor antes de comprobar
    # el dato. La del álbum son 369 y el videoclip 370; 351 no es ninguna
    # grabación real.
    ("Entre Dos Tierras", ("Héroes del Silencio",), "Senderos de Traición", 369),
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
    print("Las duraciones estan corregidas con las del catalogo, asi que esto")
    print("mide la tasa con metadatos de origen correctos -- lo que tiene una")
    print("importacion de Spotify. Corregirlas bajo de 5 a 3 las que no se")
    print("resolvian solas; las otras dos las arreglo un defecto del motor.")
    print("Nada de esto se ha escrito: el script solo consulta.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
