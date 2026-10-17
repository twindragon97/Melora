"""`melora seed --demo-catalog` / `--reset-demo-catalog` (M6 §7 paso 6, m6-catalog.md §5).

Contiene **todo** el contenido y la lógica de la semilla; `entrypoints/cli.py`
solo parsea argumentos, aplica la guarda de entorno en tiempo de ejecución
(M6 §5.1 guarda 1) e imprime el resumen que devuelven las funciones de aquí.

Corre como `melora_owner` (`Settings.owner_database_url`), no como
`melora_app`: `melora_app` solo tiene `SELECT` sobre las tablas de catálogo
(ADR-0004 §7.1, migración `0006_catalog`), y en M6 el único escritor de
catálogo es esta semilla.

### Por qué el marcado y los `INSERT` viven en la misma transacción

Si un fallo a mitad de la siembra pudiera dejar filas de catálogo ya
insertadas **sin** su fila correspondiente en `demo_catalog_row`, la guarda 2
(`_NON_DEMO_CATALOG_ROW_EXISTS_SQL`, más abajo) las clasificaría como
catálogo real en el siguiente intento -- no puede distinguir "esto es
catálogo real" de "esto es demo a medio marcar" -- y `melora seed
--demo-catalog` se negaría a sembrar para siempre, sin que exista ningún
comando soportado para deshacer ese estado (`--reset-demo-catalog` tampoco
serviría: no ve esas filas como suyas). La instancia quedaría encallada. Una
sola transacción por todo el lote convierte ese escenario en imposible: o se
confirma la siembra entera, con sus marcas, o no se confirma nada.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.normalization import NORMALIZER_VERSION, normalize_name, normalize_title
from melora.catalog.variant import VariantDescriptor, variant_key
from melora.platform.config import Settings
from melora.platform.errors import MeloraError


class DemoSeedNotAllowedError(MeloraError):
    """Guarda de entorno (M6 §5.1 guarda 1) aplicada en la propia escritura.

    La CLI ya se niega antes (`entrypoints/cli.py:_seed`), pero esa guarda
    protege el comando; esta protege la escritura, que es la parte que no se
    deshace. Cualquier llamador --una prueba, un script, un milestone
    futuro-- tiene que declarar desarrollo para poder sembrar.
    """


class ResetWouldTouchForeignRowsError(MeloraError):
    """El reset arrastraría por cascada filas que la semilla no creó.

    Lo encontró la auditoría de seguridad de M6, y contradice lo que yo había
    escrito ("retira exactamente el lote y nada más"). Es verdad para las filas
    de `artist`/`album`/`track`, que se borran por su marca; **es falso para
    las relaciones**, que caen por `ON DELETE CASCADE`:

    - una pista real colocada en un álbum de demostración pierde su fila de
      `album_track`;
    - un artista real acreditado en una pista de demostración pierde su fila de
      `track_artist`;
    - desde M13, un `audio_asset` real enlazado a una pista de demostración
      pierde su `track_asset` y se queda huérfano, con su fichero en disco y
      sin nada que lo referencie.

    Hoy no es alcanzable porque la semilla es el único escritor de catálogo.
    Deja de serlo en cuanto exista otro (M11, M13, M20), y el reset **no** tiene
    guarda de entorno -- a propósito, para que siempre se pueda limpiar --, así
    que se puede ejecutar contra una instancia real. Antes de borrar se
    comprueba, y si la cascada se llevaría algo ajeno se para en vez de dejar
    un rastro silencioso.
    """


class NonDemoCatalogRowsExistError(MeloraError):
    """Guarda de contenido (M6 §5.1 guarda 2): hay catálogo real sin marcar.

    Los datos demo nunca se mezclan con un catálogo real: si aparece
    cualquier fila de `artist`/`album`/`track` que no tenga su
    correspondiente entrada en `demo_catalog_row`, la semilla se niega a
    escribir nada.
    """


# Identificador fijo del lote sembrado por este módulo. `--reset-demo-catalog`
# borra exactamente las filas marcadas con este id, nunca por rango de fecha
# ni por heurística de contenido.
BATCH_ID = "m6-demo-catalog-v1"

# Instante fijo de `created_at` para **todas** las filas del lote, sembradas o
# no: dos ejecuciones tienen que producir volcados byte-idénticos, y `now()`
# lo impediría. Se elige el día en que el owner cerró el alcance de M6
# (`docs/specifications/m6-catalog.md`, "Fecha: 2026-09-28 · Estado:
# ALCANCE CONFIRMADO") -- es arbitrario como cualquier otro instante fijo
# habría sido, pero documentado y estable, que es lo único que exige la
# propiedad determinista.
_SEEDED_AT = datetime(2026, 9, 28, tzinfo=timezone.utc)


# --- Identidades fijas -------------------------------------------------------
#
# Escritas literalmente, nunca con `uuid4()`: son parte del contrato
# determinista de la semilla (m6-catalog.md §5.2). Generadas una vez con
# `uuid5` sobre nombres legibles para que no colisionen por accidente entre
# sí ni con datos reales, y copiadas aquí como texto -- la semilla no vuelve
# a calcularlas en cada ejecución.

ARTIST_NEBULA_CHOIR = UUID("0703727e-9a79-503e-84eb-48b2316afd95")
ARTIST_IRON_LARKSPUR = UUID("e6237005-a498-5a68-b080-dc3d28210012")
ARTIST_CORAL_STATIC = UUID("db83852f-acf2-577e-be92-760b992acbd4")
ARTIST_MIDNIGHT_FERRIS = UUID("549e9f8f-4038-547f-a295-ef51f61eb70d")

ALBUM_GLASS_ORBIT = UUID("d4534d38-22be-5144-9151-948f22837cdb")
ALBUM_COLLECTED = UUID("11be700c-5aef-5fdb-9275-0a6f1ca6ca70")
ALBUM_RUST_CATHEDRAL = UUID("51e26084-5884-54e3-994f-e40b8650f118")
ALBUM_TIDEWHEEL = UUID("560e054b-b1ba-5cb2-932a-397ba2a42bc1")
ALBUM_SALT_LANTERN = UUID("9cd205a6-f9ef-5bde-b78a-9bec94b1bb3b")
ALBUM_PAPER_COMETS = UUID("33e12c5c-b507-572b-9e33-7dd0286dd301")
ALBUM_AFTERGLOW_FRAGMENTS = UUID("cd70c7d1-ebad-54fd-99e7-d29dab1e9dd3")

TRACK_HALCYON_DRIFT = UUID("5f53d8ec-feb2-5fca-bfd5-4e116b5a82e1")
TRACK_WINTER_STATIC = UUID("fd655deb-8446-54b8-ac2e-d4e367b13409")
TRACK_LOW_TIDE_RADIO = UUID("a6607963-a13f-5616-a562-c77a9d1d44e9")
TRACK_PAPERWEIGHT_SKY = UUID("b9ccf924-84ae-5a0b-a56c-365d910b4cb6")
TRACK_ULTRAVIOLET_HYMN = UUID("da4deffe-4b76-59b4-874a-01bcd33a88d3")
TRACK_GLASS_ORBIT_TITLE = UUID("41b5c4ed-a360-5afb-ad78-6e1e21de3c1a")
TRACK_SLOW_AURORA = UUID("bda64654-0f95-5c93-855b-0132ce415f18")
TRACK_AFTERLIGHT = UUID("78cb98bf-79f6-517f-8189-8de414b1a983")

TRACK_COMET_SEASON = UUID("9a77dba9-4134-52e6-b2a3-f9da2cfc994f")
TRACK_MIRROR_STATIC = UUID("5756b18d-8675-5656-9c89-81c2bc51b6c4")
TRACK_FAINT_CONSTELLATION = UUID("317d6e1c-0e57-5891-a824-4805af2d16fe")
TRACK_QUIET_FREQUENCY = UUID("78dd45b9-0108-5f18-9c98-10edc1170ed5")
TRACK_NEBULA_REPRISE = UUID("6b83827c-e4c2-5050-8174-4d61ca0604d7")

TRACK_RUST_CATHEDRAL_TITLE = UUID("141b033d-0801-5b72-bf0c-32ce4ce7767d")
TRACK_IRON_HALO_EXPLICIT = UUID("67e45050-73b2-50cb-85a6-a308e868657f")
TRACK_COPPER_VEINS = UUID("8ea702b7-21a5-562a-8e51-4614fe9de784")
TRACK_IRON_HALO_CLEAN = UUID("857c7be8-003b-50ec-8b49-e146e8246923")
TRACK_SALT_AND_THUNDER = UUID("b38fe5f1-9411-5f8f-861b-fc13f5a73137")
TRACK_BARBED_HYMN = UUID("9d02268a-993e-5a14-aec1-dc9a9555eae7")
TRACK_FOUNDRY_LIGHT = UUID("9881432d-d445-539b-b18b-de96959071fc")
TRACK_HOLLOW_BELL = UUID("145d0c1c-fa4f-552b-9e8f-9e0624e9601f")
TRACK_RUST_CATHEDRAL_REPRISE = UUID("d7e81850-f116-5195-a043-fb044f1d790a")

TRACK_TIDEWHEEL_TITLE = UUID("5411ee5a-0406-5764-9da2-a8f338b93fd1")
TRACK_BRINE_AND_GLASS = UUID("591fb1b3-406f-5663-b941-b68689325b61")
TRACK_LOW_CURRENT = UUID("ef9a7c06-5295-57ec-b218-a2da5ffa9837")
TRACK_ANCHOR_SONG = UUID("eace06e3-4844-56c5-b8f4-51cf69bfa3fc")
TRACK_STATIC_BLOOM = UUID("5ba08131-6afb-5308-9cd0-7c012b047ffc")
TRACK_CORAL_HOUR = UUID("2d74b81c-d739-5230-b2dc-97323dfdcc57")
TRACK_UNDERTOW = UUID("78e50ce8-2107-565b-8050-b8c127486faa")
TRACK_SALTWATER_CHOIR = UUID("2040be34-feee-5c99-8594-8340f5925189")
TRACK_DRIFTLESS = UUID("3efaf8da-53b9-5120-bd8c-6e667a14abf7")
TRACK_TIDEGLASS_OUTRO = UUID("da05e179-dffb-58ed-befe-0ede71161fc8")

TRACK_SALT_LANTERN_TITLE = UUID("0ec74fc3-ea0b-5632-88be-e0bfeb29ccdf")

TRACK_PAPER_COMETS_TITLE = UUID("d2de1590-9199-5a2a-9376-2fa347323988")
TRACK_NIGHT_FERRY = UUID("3e26b4b0-1b8a-52bc-ba29-68f51b62196c")
TRACK_STREETLIGHT_STATIC = UUID("742e699a-1754-5de2-8315-06eec71f1a94")
TRACK_COMET_TAIL = UUID("805ebc51-9968-5d5b-8128-be0b51a221c9")
TRACK_BORROWED_HOURS = UUID("034a8bc9-9e7e-59ad-ab8b-8495bb66d3f6")
TRACK_FADED_MARQUEE = UUID("c3f5d48a-9f30-554f-b68d-aa4f519933ad")
TRACK_AFTERPARTY_RADIO = UUID("29206bbc-6320-5633-abbe-1c05b4d8ff10")
TRACK_LAST_TRAIN_STATIC = UUID("5fdcf94e-431d-53e5-9890-c5cc08646a52")

TRACK_AFTERGLOW_FRAGMENT_1 = UUID("592c7f4d-165b-5688-a8fb-ebb3ae5900b2")
TRACK_NEON_INTERLUDE = UUID("388d8132-8099-586b-b724-834719cc7eaa")
TRACK_AFTERGLOW_FRAGMENT_2 = UUID("7fc0d66c-8e3b-5c44-a1b2-f5bc9e23324b")
TRACK_QUIET_STATIC = UUID("ccc78b10-899a-55d1-aaca-71851d3f524b")

# Los tres hechos de contenido que m6-catalog.md §5.3 pide "a propósito",
# nombrados para que las pruebas los puedan verificar por identidad en vez de
# por posición dentro de una lista:
# - `TRACK_HALCYON_DRIFT` aparece en `ALBUM_GLASS_ORBIT` (el original) y en
#   `ALBUM_COLLECTED` (el recopilatorio): la misma fila de `track`, dos filas
#   de `album_track`.
# - `TRACK_SALT_LANTERN_TITLE` lleva un `track_artist` con `role='featured'`
#   para `ARTIST_MIDNIGHT_FERRIS`, además del `primary` de `ARTIST_CORAL_STATIC`.
# - `TRACK_IRON_HALO_EXPLICIT` y `TRACK_IRON_HALO_CLEAN` son la misma
#   grabación en dos filas de `track` distintas -- mismo título, distinto
#   `explicitness` y por tanto distinto `variant_key` (ADR-0001 §3): dos
#   identidades, no una fila con una bandera.


@dataclass(frozen=True, slots=True)
class _DemoArtist:
    id: UUID
    name: str


@dataclass(frozen=True, slots=True)
class _DemoAlbum:
    id: UUID
    title: str
    artist_id: UUID
    release_date: date
    release_type: str
    edition: str
    total_tracks: int


@dataclass(frozen=True, slots=True)
class _DemoTrack:
    id: UUID
    title: str
    artist_id: UUID
    duration_ms: int
    explicitness: str = "clean"
    version_type: str = "original"
    version_label: str = ""
    remaster_year: int | None = None
    is_official_audio: bool = True


@dataclass(frozen=True, slots=True)
class _DemoAlbumTrack:
    album_id: UUID
    track_id: UUID
    disc_no: int
    track_no: int


@dataclass(frozen=True, slots=True)
class _DemoTrackArtist:
    track_id: UUID
    artist_id: UUID
    role: str
    position: int


def _duration_ms(index: int) -> int:
    """Una duración de ejemplo variada pero determinista.

    No es ningún dato real -- nadie mide estas pistas -- solo evita que las
    45 filas midan literalmente lo mismo en pantalla. Función pura del
    índice, sin aleatoriedad ni reloj.
    """
    return 150_000 + (index * 6_173) % 150_000


_ARTISTS: tuple[_DemoArtist, ...] = (
    _DemoArtist(ARTIST_NEBULA_CHOIR, "Nebula Choir"),
    _DemoArtist(ARTIST_IRON_LARKSPUR, "Iron Larkspur"),
    _DemoArtist(ARTIST_CORAL_STATIC, "Coral Static"),
    _DemoArtist(ARTIST_MIDNIGHT_FERRIS, "Midnight Ferris"),
)

# 7 álbumes (m6-catalog.md §5.3): 4 con `release_type='album'`, 1
# `compilation` (agrupados como "5 álbumes" en el reparto del owner, que
# habla en el sentido genérico de "publicación de formato largo" y no del
# valor exacto de la columna), 1 `single`, 1 `ep`.
_ALBUMS: tuple[_DemoAlbum, ...] = (
    _DemoAlbum(
        ALBUM_GLASS_ORBIT, "Glass Orbit", ARTIST_NEBULA_CHOIR,
        date(2018, 3, 16), "album", "standard", 8,
    ),
    _DemoAlbum(
        ALBUM_COLLECTED, "Nebula Choir: Collected", ARTIST_NEBULA_CHOIR,
        date(2022, 11, 2), "compilation", "standard", 6,
    ),
    _DemoAlbum(
        ALBUM_RUST_CATHEDRAL, "Rust Cathedral", ARTIST_IRON_LARKSPUR,
        date(2019, 7, 5), "album", "standard", 9,
    ),
    _DemoAlbum(
        ALBUM_TIDEWHEEL, "Tidewheel", ARTIST_CORAL_STATIC,
        date(2020, 5, 22), "album", "standard", 10,
    ),
    _DemoAlbum(
        ALBUM_SALT_LANTERN, "Salt Lantern", ARTIST_CORAL_STATIC,
        date(2021, 8, 14), "single", "standard", 1,
    ),
    _DemoAlbum(
        ALBUM_PAPER_COMETS, "Paper Comets", ARTIST_MIDNIGHT_FERRIS,
        date(2017, 2, 10), "album", "standard", 8,
    ),
    _DemoAlbum(
        ALBUM_AFTERGLOW_FRAGMENTS, "Afterglow Fragments", ARTIST_MIDNIGHT_FERRIS,
        date(2023, 1, 20), "ep", "standard", 4,
    ),
)

# 45 pistas (m6-catalog.md §5.3). `TRACK_HALCYON_DRIFT` es la única que
# aparece en dos álbumes (ver `_ALBUM_TRACKS`); su `artist_id` aquí es el que
# alimenta `track.primary_artist_id`, y no cambia por aparecer en el
# recopilatorio.
_TRACKS: tuple[_DemoTrack, ...] = (
    # Glass Orbit
    _DemoTrack(TRACK_HALCYON_DRIFT, "Halcyon Drift", ARTIST_NEBULA_CHOIR, _duration_ms(0)),
    _DemoTrack(TRACK_WINTER_STATIC, "Winter Static", ARTIST_NEBULA_CHOIR, _duration_ms(1)),
    _DemoTrack(TRACK_LOW_TIDE_RADIO, "Low Tide Radio", ARTIST_NEBULA_CHOIR, _duration_ms(2)),
    _DemoTrack(TRACK_PAPERWEIGHT_SKY, "Paperweight Sky", ARTIST_NEBULA_CHOIR, _duration_ms(3)),
    _DemoTrack(TRACK_ULTRAVIOLET_HYMN, "Ultraviolet Hymn", ARTIST_NEBULA_CHOIR, _duration_ms(4)),
    _DemoTrack(TRACK_GLASS_ORBIT_TITLE, "Glass Orbit", ARTIST_NEBULA_CHOIR, _duration_ms(5)),
    _DemoTrack(TRACK_SLOW_AURORA, "Slow Aurora", ARTIST_NEBULA_CHOIR, _duration_ms(6)),
    _DemoTrack(TRACK_AFTERLIGHT, "Afterlight", ARTIST_NEBULA_CHOIR, _duration_ms(7)),
    # Nebula Choir: Collected (5 pistas nuevas + Halcyon Drift reutilizada)
    _DemoTrack(TRACK_COMET_SEASON, "Comet Season", ARTIST_NEBULA_CHOIR, _duration_ms(8)),
    _DemoTrack(TRACK_MIRROR_STATIC, "Mirror Static", ARTIST_NEBULA_CHOIR, _duration_ms(9)),
    _DemoTrack(
        TRACK_FAINT_CONSTELLATION, "Faint Constellation", ARTIST_NEBULA_CHOIR, _duration_ms(10)
    ),
    _DemoTrack(TRACK_QUIET_FREQUENCY, "Quiet Frequency", ARTIST_NEBULA_CHOIR, _duration_ms(11)),
    _DemoTrack(TRACK_NEBULA_REPRISE, "Nebula Reprise", ARTIST_NEBULA_CHOIR, _duration_ms(12)),
    # Rust Cathedral, incluida la pareja explicit/clean
    _DemoTrack(
        TRACK_RUST_CATHEDRAL_TITLE, "Rust Cathedral", ARTIST_IRON_LARKSPUR, _duration_ms(13)
    ),
    _DemoTrack(
        TRACK_IRON_HALO_EXPLICIT, "Iron Halo", ARTIST_IRON_LARKSPUR, _duration_ms(14),
        explicitness="explicit",
    ),
    _DemoTrack(TRACK_COPPER_VEINS, "Copper Veins", ARTIST_IRON_LARKSPUR, _duration_ms(15)),
    _DemoTrack(
        TRACK_IRON_HALO_CLEAN, "Iron Halo", ARTIST_IRON_LARKSPUR, _duration_ms(16),
        explicitness="clean",
    ),
    _DemoTrack(TRACK_SALT_AND_THUNDER, "Salt & Thunder", ARTIST_IRON_LARKSPUR, _duration_ms(17)),
    _DemoTrack(TRACK_BARBED_HYMN, "Barbed Hymn", ARTIST_IRON_LARKSPUR, _duration_ms(18)),
    _DemoTrack(TRACK_FOUNDRY_LIGHT, "Foundry Light", ARTIST_IRON_LARKSPUR, _duration_ms(19)),
    _DemoTrack(TRACK_HOLLOW_BELL, "Hollow Bell", ARTIST_IRON_LARKSPUR, _duration_ms(20)),
    _DemoTrack(
        TRACK_RUST_CATHEDRAL_REPRISE, "Rust Cathedral (Reprise)", ARTIST_IRON_LARKSPUR,
        _duration_ms(21),
    ),
    # Tidewheel
    _DemoTrack(TRACK_TIDEWHEEL_TITLE, "Tidewheel", ARTIST_CORAL_STATIC, _duration_ms(22)),
    _DemoTrack(TRACK_BRINE_AND_GLASS, "Brine and Glass", ARTIST_CORAL_STATIC, _duration_ms(23)),
    _DemoTrack(TRACK_LOW_CURRENT, "Low Current", ARTIST_CORAL_STATIC, _duration_ms(24)),
    _DemoTrack(TRACK_ANCHOR_SONG, "Anchor Song", ARTIST_CORAL_STATIC, _duration_ms(25)),
    _DemoTrack(TRACK_STATIC_BLOOM, "Static Bloom", ARTIST_CORAL_STATIC, _duration_ms(26)),
    _DemoTrack(TRACK_CORAL_HOUR, "Coral Hour", ARTIST_CORAL_STATIC, _duration_ms(27)),
    _DemoTrack(TRACK_UNDERTOW, "Undertow", ARTIST_CORAL_STATIC, _duration_ms(28)),
    _DemoTrack(TRACK_SALTWATER_CHOIR, "Saltwater Choir", ARTIST_CORAL_STATIC, _duration_ms(29)),
    _DemoTrack(TRACK_DRIFTLESS, "Driftless", ARTIST_CORAL_STATIC, _duration_ms(30)),
    _DemoTrack(TRACK_TIDEGLASS_OUTRO, "Tideglass (Outro)", ARTIST_CORAL_STATIC, _duration_ms(31)),
    # Salt Lantern (single, con artista `featured`)
    _DemoTrack(TRACK_SALT_LANTERN_TITLE, "Salt Lantern", ARTIST_CORAL_STATIC, _duration_ms(32)),
    # Paper Comets
    _DemoTrack(
        TRACK_PAPER_COMETS_TITLE, "Paper Comets", ARTIST_MIDNIGHT_FERRIS, _duration_ms(33)
    ),
    _DemoTrack(TRACK_NIGHT_FERRY, "Night Ferry", ARTIST_MIDNIGHT_FERRIS, _duration_ms(34)),
    _DemoTrack(
        TRACK_STREETLIGHT_STATIC, "Streetlight Static", ARTIST_MIDNIGHT_FERRIS, _duration_ms(35)
    ),
    _DemoTrack(TRACK_COMET_TAIL, "Comet Tail", ARTIST_MIDNIGHT_FERRIS, _duration_ms(36)),
    _DemoTrack(TRACK_BORROWED_HOURS, "Borrowed Hours", ARTIST_MIDNIGHT_FERRIS, _duration_ms(37)),
    _DemoTrack(TRACK_FADED_MARQUEE, "Faded Marquee", ARTIST_MIDNIGHT_FERRIS, _duration_ms(38)),
    _DemoTrack(
        TRACK_AFTERPARTY_RADIO, "Afterparty Radio", ARTIST_MIDNIGHT_FERRIS, _duration_ms(39)
    ),
    _DemoTrack(
        TRACK_LAST_TRAIN_STATIC, "Last Train Static", ARTIST_MIDNIGHT_FERRIS, _duration_ms(40)
    ),
    # Afterglow Fragments (EP)
    _DemoTrack(
        TRACK_AFTERGLOW_FRAGMENT_1, "Afterglow (Fragment I)", ARTIST_MIDNIGHT_FERRIS,
        _duration_ms(41),
    ),
    _DemoTrack(TRACK_NEON_INTERLUDE, "Neon Interlude", ARTIST_MIDNIGHT_FERRIS, _duration_ms(42)),
    _DemoTrack(
        TRACK_AFTERGLOW_FRAGMENT_2, "Afterglow (Fragment II)", ARTIST_MIDNIGHT_FERRIS,
        _duration_ms(43),
    ),
    _DemoTrack(TRACK_QUIET_STATIC, "Quiet Static", ARTIST_MIDNIGHT_FERRIS, _duration_ms(44)),
)

# 46 posiciones álbum-pista: 45 pistas únicas + una posición extra porque
# `TRACK_HALCYON_DRIFT` ocupa una en `ALBUM_GLASS_ORBIT` (el original) y otra
# en `ALBUM_COLLECTED` (el recopilatorio) -- la relación N:M de ADR-0001 §2
# ejercitada de verdad, no solo declarada en el esquema.
_ALBUM_TRACKS: tuple[_DemoAlbumTrack, ...] = (
    # Glass Orbit
    _DemoAlbumTrack(ALBUM_GLASS_ORBIT, TRACK_HALCYON_DRIFT, 1, 1),
    _DemoAlbumTrack(ALBUM_GLASS_ORBIT, TRACK_WINTER_STATIC, 1, 2),
    _DemoAlbumTrack(ALBUM_GLASS_ORBIT, TRACK_LOW_TIDE_RADIO, 1, 3),
    _DemoAlbumTrack(ALBUM_GLASS_ORBIT, TRACK_PAPERWEIGHT_SKY, 1, 4),
    _DemoAlbumTrack(ALBUM_GLASS_ORBIT, TRACK_ULTRAVIOLET_HYMN, 1, 5),
    _DemoAlbumTrack(ALBUM_GLASS_ORBIT, TRACK_GLASS_ORBIT_TITLE, 1, 6),
    _DemoAlbumTrack(ALBUM_GLASS_ORBIT, TRACK_SLOW_AURORA, 1, 7),
    _DemoAlbumTrack(ALBUM_GLASS_ORBIT, TRACK_AFTERLIGHT, 1, 8),
    # Nebula Choir: Collected — track_no 2 es la misma grabación que arriba.
    _DemoAlbumTrack(ALBUM_COLLECTED, TRACK_COMET_SEASON, 1, 1),
    _DemoAlbumTrack(ALBUM_COLLECTED, TRACK_HALCYON_DRIFT, 1, 2),
    _DemoAlbumTrack(ALBUM_COLLECTED, TRACK_MIRROR_STATIC, 1, 3),
    _DemoAlbumTrack(ALBUM_COLLECTED, TRACK_FAINT_CONSTELLATION, 1, 4),
    _DemoAlbumTrack(ALBUM_COLLECTED, TRACK_QUIET_FREQUENCY, 1, 5),
    _DemoAlbumTrack(ALBUM_COLLECTED, TRACK_NEBULA_REPRISE, 1, 6),
    # Rust Cathedral
    _DemoAlbumTrack(ALBUM_RUST_CATHEDRAL, TRACK_RUST_CATHEDRAL_TITLE, 1, 1),
    _DemoAlbumTrack(ALBUM_RUST_CATHEDRAL, TRACK_IRON_HALO_EXPLICIT, 1, 2),
    _DemoAlbumTrack(ALBUM_RUST_CATHEDRAL, TRACK_COPPER_VEINS, 1, 3),
    _DemoAlbumTrack(ALBUM_RUST_CATHEDRAL, TRACK_IRON_HALO_CLEAN, 1, 4),
    _DemoAlbumTrack(ALBUM_RUST_CATHEDRAL, TRACK_SALT_AND_THUNDER, 1, 5),
    _DemoAlbumTrack(ALBUM_RUST_CATHEDRAL, TRACK_BARBED_HYMN, 1, 6),
    _DemoAlbumTrack(ALBUM_RUST_CATHEDRAL, TRACK_FOUNDRY_LIGHT, 1, 7),
    _DemoAlbumTrack(ALBUM_RUST_CATHEDRAL, TRACK_HOLLOW_BELL, 1, 8),
    _DemoAlbumTrack(ALBUM_RUST_CATHEDRAL, TRACK_RUST_CATHEDRAL_REPRISE, 1, 9),
    # Tidewheel
    _DemoAlbumTrack(ALBUM_TIDEWHEEL, TRACK_TIDEWHEEL_TITLE, 1, 1),
    _DemoAlbumTrack(ALBUM_TIDEWHEEL, TRACK_BRINE_AND_GLASS, 1, 2),
    _DemoAlbumTrack(ALBUM_TIDEWHEEL, TRACK_LOW_CURRENT, 1, 3),
    _DemoAlbumTrack(ALBUM_TIDEWHEEL, TRACK_ANCHOR_SONG, 1, 4),
    _DemoAlbumTrack(ALBUM_TIDEWHEEL, TRACK_STATIC_BLOOM, 1, 5),
    _DemoAlbumTrack(ALBUM_TIDEWHEEL, TRACK_CORAL_HOUR, 1, 6),
    _DemoAlbumTrack(ALBUM_TIDEWHEEL, TRACK_UNDERTOW, 1, 7),
    _DemoAlbumTrack(ALBUM_TIDEWHEEL, TRACK_SALTWATER_CHOIR, 1, 8),
    _DemoAlbumTrack(ALBUM_TIDEWHEEL, TRACK_DRIFTLESS, 1, 9),
    _DemoAlbumTrack(ALBUM_TIDEWHEEL, TRACK_TIDEGLASS_OUTRO, 1, 10),
    # Salt Lantern
    _DemoAlbumTrack(ALBUM_SALT_LANTERN, TRACK_SALT_LANTERN_TITLE, 1, 1),
    # Paper Comets
    _DemoAlbumTrack(ALBUM_PAPER_COMETS, TRACK_PAPER_COMETS_TITLE, 1, 1),
    _DemoAlbumTrack(ALBUM_PAPER_COMETS, TRACK_NIGHT_FERRY, 1, 2),
    _DemoAlbumTrack(ALBUM_PAPER_COMETS, TRACK_STREETLIGHT_STATIC, 1, 3),
    _DemoAlbumTrack(ALBUM_PAPER_COMETS, TRACK_COMET_TAIL, 1, 4),
    _DemoAlbumTrack(ALBUM_PAPER_COMETS, TRACK_BORROWED_HOURS, 1, 5),
    _DemoAlbumTrack(ALBUM_PAPER_COMETS, TRACK_FADED_MARQUEE, 1, 6),
    _DemoAlbumTrack(ALBUM_PAPER_COMETS, TRACK_AFTERPARTY_RADIO, 1, 7),
    _DemoAlbumTrack(ALBUM_PAPER_COMETS, TRACK_LAST_TRAIN_STATIC, 1, 8),
    # Afterglow Fragments
    _DemoAlbumTrack(ALBUM_AFTERGLOW_FRAGMENTS, TRACK_AFTERGLOW_FRAGMENT_1, 1, 1),
    _DemoAlbumTrack(ALBUM_AFTERGLOW_FRAGMENTS, TRACK_NEON_INTERLUDE, 1, 2),
    _DemoAlbumTrack(ALBUM_AFTERGLOW_FRAGMENTS, TRACK_AFTERGLOW_FRAGMENT_2, 1, 3),
    _DemoAlbumTrack(ALBUM_AFTERGLOW_FRAGMENTS, TRACK_QUIET_STATIC, 1, 4),
)

# Un `primary` por cada una de las 45 pistas, más el `featured` de
# `TRACK_SALT_LANTERN_TITLE` -- el único caso de M6 que ejercita
# `track_artist.role` fuera de `primary` (m6-catalog.md §5.3).
_TRACK_ARTISTS: tuple[_DemoTrackArtist, ...] = tuple(
    _DemoTrackArtist(track.id, track.artist_id, "primary", 1) for track in _TRACKS
) + (
    _DemoTrackArtist(TRACK_SALT_LANTERN_TITLE, ARTIST_MIDNIGHT_FERRIS, "featured", 2),
)


# --- SQL ----------------------------------------------------------------

# Anti-join, no un recuento: una sola fila de catálogo real basta para negar
# la siembra entera (guarda 2), y contar filas no distinguiría "todo es
# demo" de "hay una fila real de más" tan barato como esto. `LIMIT 1` porque
# solo hace falta saber si existe, no cuántas.
# ¿Está ya este lote? Se pregunta por sus **marcas**, no por el contenido del
# catálogo: es la marca la que define el lote (guarda 3), y es lo que permite
# distinguir "sembrado ahora" de "ya estaba y no se ha escrito nada". Sin esta
# distinción el comando imprimía las mismas 45 pistas en los dos casos.
_BATCH_ALREADY_PRESENT_SQL = text(
    "SELECT 1 FROM demo_catalog_row WHERE batch_id = :batch_id LIMIT 1"
)

# ¿Se llevaría el borrado alguna fila que no pertenece al lote?
#
# Las tres primeras ramas son las cascadas que salen de `track`/`album` (migración
# `0006_catalog`). Cada rama busca una relación que **cruza** la frontera del
# lote: un lado marcado como demo y el otro no. `track_asset` no necesita
# comparar nada: ningún asset es demo (la semilla no inserta ninguno), así que
# cualquier binding sobre una pista del lote es ajeno por definición.
# Las cinco últimas ramas son estado de usuario (like, guardado, seguimiento,
# escucha, ítem de playlist) con `RESTRICT` hacia el catálogo: ninguna fila de
# usuario es demo, así que cualquiera apuntando al lote es ajena. Sin ellas el
# reset fallaba con un `IntegrityError` genérico en vez de esta negativa.
_RESET_WOULD_TOUCH_FOREIGN_ROWS_SQL = text(
    "SELECT 'album_track' AS relacion FROM album_track at "
    "WHERE (at.album_id IN (SELECT entity_id FROM demo_catalog_row "
    "                       WHERE entity_type = 'album' AND batch_id = :batch_id) "
    "   OR at.track_id IN (SELECT entity_id FROM demo_catalog_row "
    "                      WHERE entity_type = 'track' AND batch_id = :batch_id)) "
    "  AND NOT (at.album_id IN (SELECT entity_id FROM demo_catalog_row "
    "                           WHERE entity_type = 'album' AND batch_id = :batch_id) "
    "       AND at.track_id IN (SELECT entity_id FROM demo_catalog_row "
    "                           WHERE entity_type = 'track' AND batch_id = :batch_id)) "
    "UNION ALL "
    "SELECT 'track_artist' FROM track_artist ta "
    "WHERE ta.track_id IN (SELECT entity_id FROM demo_catalog_row "
    "                      WHERE entity_type = 'track' AND batch_id = :batch_id) "
    "  AND ta.artist_id NOT IN (SELECT entity_id FROM demo_catalog_row "
    "                           WHERE entity_type = 'artist' AND batch_id = :batch_id) "
    "UNION ALL "
    "SELECT 'track_asset' FROM track_asset tas "
    "WHERE tas.track_id IN (SELECT entity_id FROM demo_catalog_row "
    "                       WHERE entity_type = 'track' AND batch_id = :batch_id) "
    "UNION ALL "
    "SELECT 'track_like' FROM track_like tl "
    "WHERE tl.track_id IN (SELECT entity_id FROM demo_catalog_row "
    "                      WHERE entity_type = 'track' AND batch_id = :batch_id) "
    "UNION ALL "
    "SELECT 'saved_album' FROM saved_album sa "
    "WHERE sa.album_id IN (SELECT entity_id FROM demo_catalog_row "
    "                      WHERE entity_type = 'album' AND batch_id = :batch_id) "
    "UNION ALL "
    "SELECT 'followed_artist' FROM followed_artist fa "
    "WHERE fa.artist_id IN (SELECT entity_id FROM demo_catalog_row "
    "                       WHERE entity_type = 'artist' AND batch_id = :batch_id) "
    "UNION ALL "
    "SELECT 'listen' FROM listen li "
    "WHERE li.track_id IN (SELECT entity_id FROM demo_catalog_row "
    "                      WHERE entity_type = 'track' AND batch_id = :batch_id) "
    "UNION ALL "
    "SELECT 'playlist_item' FROM playlist_item pi "
    "WHERE pi.track_id IN (SELECT entity_id FROM demo_catalog_row "
    "                      WHERE entity_type = 'track' AND batch_id = :batch_id) "
    "LIMIT 1"
)

_NON_DEMO_CATALOG_ROW_EXISTS_SQL = text(
    "SELECT 1 FROM artist ar WHERE NOT EXISTS ("
    "  SELECT 1 FROM demo_catalog_row d WHERE d.entity_type = 'artist' AND d.entity_id = ar.id"
    ") "
    "UNION ALL "
    "SELECT 1 FROM album al WHERE NOT EXISTS ("
    "  SELECT 1 FROM demo_catalog_row d WHERE d.entity_type = 'album' AND d.entity_id = al.id"
    ") "
    "UNION ALL "
    "SELECT 1 FROM track t WHERE NOT EXISTS ("
    "  SELECT 1 FROM demo_catalog_row d WHERE d.entity_type = 'track' AND d.entity_id = t.id"
    ") "
    "LIMIT 1"
)

_INSERT_ARTIST_SQL = text(
    "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, created_at) "
    "VALUES (:id, :name, :name_normalized, NULL, :normalizer_version, :created_at) "
    "ON CONFLICT (id) DO NOTHING"
)
_INSERT_ALBUM_SQL = text(
    "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_date, "
    "release_type, edition, total_tracks, normalizer_version, created_at) "
    "VALUES (:id, :title, :title_normalized, :primary_artist_id, :release_date, "
    ":release_type, :edition, :total_tracks, :normalizer_version, :created_at) "
    "ON CONFLICT (id) DO NOTHING"
)
_INSERT_TRACK_SQL = text(
    "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
    "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
    "remaster_year, is_official_audio, variant_key, normalizer_version, "
    "merged_into_id, created_at) "
    "VALUES (:id, :title, :title_normalized, :primary_artist_id, :duration_ms, NULL, "
    ":version_type, :explicitness, :version_label, :remaster_year, :is_official_audio, "
    ":variant_key, :normalizer_version, NULL, :created_at) "
    "ON CONFLICT (id) DO NOTHING"
)
_INSERT_ALBUM_TRACK_SQL = text(
    "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
    "VALUES (:album_id, :track_id, :disc_no, :track_no) "
    "ON CONFLICT (album_id, track_id) DO NOTHING"
)
_INSERT_TRACK_ARTIST_SQL = text(
    "INSERT INTO track_artist (track_id, artist_id, role, position) "
    "VALUES (:track_id, :artist_id, :role, :position) "
    "ON CONFLICT (track_id, artist_id, role) DO NOTHING"
)
_MARK_DEMO_ROW_SQL = text(
    "INSERT INTO demo_catalog_row (entity_type, entity_id, batch_id, created_at) "
    "VALUES (:entity_type, :entity_id, :batch_id, :created_at) "
    "ON CONFLICT (entity_type, entity_id) DO NOTHING"
)

_SELECT_MARKED_IDS_SQL = text(
    "SELECT entity_id FROM demo_catalog_row WHERE entity_type = :entity_type AND batch_id = :batch_id"
)
_DELETE_TRACKS_SQL = text("DELETE FROM track WHERE id IN :ids").bindparams(
    bindparam("ids", expanding=True)
)
_DELETE_ALBUMS_SQL = text("DELETE FROM album WHERE id IN :ids").bindparams(
    bindparam("ids", expanding=True)
)
_DELETE_ARTISTS_SQL = text("DELETE FROM artist WHERE id IN :ids").bindparams(
    bindparam("ids", expanding=True)
)
_DELETE_DEMO_ROWS_SQL = text("DELETE FROM demo_catalog_row WHERE batch_id = :batch_id")


def _artist_params(artist: _DemoArtist) -> dict[str, object]:
    return {
        "id": artist.id,
        "name": artist.name,
        "name_normalized": normalize_name(artist.name),
        "normalizer_version": NORMALIZER_VERSION,
        "created_at": _SEEDED_AT,
    }


def _album_params(album: _DemoAlbum) -> dict[str, object]:
    return {
        "id": album.id,
        "title": album.title,
        "title_normalized": normalize_title(album.title),
        "primary_artist_id": album.artist_id,
        "release_date": album.release_date,
        "release_type": album.release_type,
        "edition": album.edition,
        "total_tracks": album.total_tracks,
        "normalizer_version": NORMALIZER_VERSION,
        "created_at": _SEEDED_AT,
    }


def _track_params(track: _DemoTrack) -> dict[str, object]:
    # `variant_key` se calcula llamando a `catalog.variant.variant_key`, no
    # se escribe a mano: es la única forma de que la clave publicada
    # coincida siempre con la fórmula congelada de ADR-0001 §3 (m6-catalog.md
    # §5.2).
    descriptor = VariantDescriptor(
        version_type=track.version_type,
        explicitness=track.explicitness,
        version_label=track.version_label,
        remaster_year=track.remaster_year,
        is_official_audio=track.is_official_audio,
    )
    return {
        "id": track.id,
        "title": track.title,
        "title_normalized": normalize_title(track.title),
        "primary_artist_id": track.artist_id,
        "duration_ms": track.duration_ms,
        "version_type": track.version_type,
        "explicitness": track.explicitness,
        "version_label": track.version_label,
        "remaster_year": track.remaster_year,
        "is_official_audio": track.is_official_audio,
        "variant_key": variant_key(descriptor),
        "normalizer_version": NORMALIZER_VERSION,
        "created_at": _SEEDED_AT,
    }


def _album_track_params(album_track: _DemoAlbumTrack) -> dict[str, object]:
    return {
        "album_id": album_track.album_id,
        "track_id": album_track.track_id,
        "disc_no": album_track.disc_no,
        "track_no": album_track.track_no,
    }


def _track_artist_params(track_artist: _DemoTrackArtist) -> dict[str, object]:
    return {
        "track_id": track_artist.track_id,
        "artist_id": track_artist.artist_id,
        "role": track_artist.role,
        "position": track_artist.position,
    }


def _demo_row_mark(entity_type: str, entity_id: UUID) -> dict[str, object]:
    return {
        "entity_type": entity_type,
        "entity_id": entity_id,
        "batch_id": BATCH_ID,
        "created_at": _SEEDED_AT,
    }


@dataclass(frozen=True, slots=True)
class SeedSummary:
    """Lo que `melora seed --demo-catalog` imprime al terminar."""

    artists: int
    albums: int
    tracks: int
    album_tracks: int
    track_artists: int

    #: `False` cuando el lote ya estaba y la ejecución no escribió ni una fila.
    #:
    #: Los recuentos de arriba describen **el lote**, no el trabajo hecho, y
    #: eso era una afirmación falsa cuando el comando se ejecutaba dos veces:
    #: la segunda inserta cero filas (`ON CONFLICT DO NOTHING`, la propiedad de
    #: idempotencia funcionando) e imprimía igualmente "45 pistas sembradas".
    #: Con esto, quien lo ejecuta puede distinguir las dos cosas -- y también
    #: notaría el día que un conflicto inesperado se tragase el lote entero.
    wrote_rows: bool


@dataclass(frozen=True, slots=True)
class ResetSummary:
    """Lo que `melora seed --reset-demo-catalog` imprime al terminar."""

    artists: int
    albums: int
    tracks: int


async def seed_demo_catalog(settings: Settings) -> SeedSummary:
    """Siembra el catálogo de demostración fijo (m6-catalog.md §5).

    **Comprueba `settings.is_development` aquí también**, no solo en
    `entrypoints/cli.py:_seed`. No es una segunda fuente de verdad: la fuente
    es `Settings.environment`, y esto es la misma pregunta hecha en el último
    sitio por el que hay que pasar para escribir. La guarda de la CLI protege
    *el comando*; esta protege *la escritura*, que es lo que de verdad no se
    puede deshacer.

    Que hacía falta no es una hipótesis. Las primeras pruebas de esta semilla
    llamaban a esta función con el `Settings` del fixture de test, cuyo
    `environment` es `PRODUCTION` por defecto, y sembraban sin problema: el
    único camino guardado era la CLI. Cualquier ayudante de pruebas, script de
    mantenimiento o milestone futuro que llame directamente aquí habría tenido
    el mismo agujero. Ahora quien quiera sembrar tiene que declarar
    desarrollo, igual que un operador.

    `reset_demo_catalog` **no** lleva esta guarda, y es deliberado: solo borra
    filas marcadas como demo, así que negarse a limpiar en producción dejaría
    a alguien con datos de ejemplo dentro y sin forma soportada de quitarlos.
    Prohibir la escritura y prohibir la limpieza no son la misma decisión.

    Deliberadamente **sin** ningún `audio_asset` ni `track_asset`: un asset
    de mentira apuntando a un fichero que no existe sería una mentira en la
    pool de medios compartida (m6-catalog.md §5.3). Toda pista sembrada sale
    `metadata_only` porque `catalog/availability.py` no encuentra ningún
    asset que mirar, no porque el código lo fuerce.
    """
    if not settings.is_development:
        raise DemoSeedNotAllowedError(
            "El entorno declarado no es development: la semilla de "
            "demostración no escribe nada (m6-catalog.md §5.1 guarda 1)."
        )

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            # Guarda 2 y las inserciones, en la misma transacción que sus
            # marcas de `demo_catalog_row` (ver docstring del módulo): o se
            # confirma el lote entero, con sus marcas, o no se escribe nada.
            async with connection.begin():
                conflicting_row = (
                    await connection.execute(_NON_DEMO_CATALOG_ROW_EXISTS_SQL)
                ).first()
                if conflicting_row is not None:
                    raise NonDemoCatalogRowsExistError(
                        "El catálogo contiene filas que no están registradas en "
                        "demo_catalog_row; melora seed --demo-catalog se niega a "
                        "mezclar datos de demostración con catálogo real "
                        "(m6-catalog.md §5.1 guarda 2)."
                    )

                # Dentro de la misma transacción que las inserciones: el
                # estado que se informa tiene que ser el que había cuando se
                # decidió escribir, no uno leído antes o después.
                batch_already_present = (
                    await connection.execute(
                        _BATCH_ALREADY_PRESENT_SQL, {"batch_id": BATCH_ID}
                    )
                ).first() is not None

                await connection.execute(
                    _INSERT_ARTIST_SQL, [_artist_params(artist) for artist in _ARTISTS]
                )
                await connection.execute(
                    _INSERT_ALBUM_SQL, [_album_params(album) for album in _ALBUMS]
                )
                await connection.execute(
                    _INSERT_TRACK_SQL, [_track_params(track) for track in _TRACKS]
                )
                await connection.execute(
                    _INSERT_ALBUM_TRACK_SQL,
                    [_album_track_params(row) for row in _ALBUM_TRACKS],
                )
                await connection.execute(
                    _INSERT_TRACK_ARTIST_SQL,
                    [_track_artist_params(row) for row in _TRACK_ARTISTS],
                )

                marks = (
                    [_demo_row_mark("artist", artist.id) for artist in _ARTISTS]
                    + [_demo_row_mark("album", album.id) for album in _ALBUMS]
                    + [_demo_row_mark("track", track.id) for track in _TRACKS]
                )
                await connection.execute(_MARK_DEMO_ROW_SQL, marks)
    finally:
        await engine.dispose()

    return SeedSummary(
        artists=len(_ARTISTS),
        albums=len(_ALBUMS),
        tracks=len(_TRACKS),
        album_tracks=len(_ALBUM_TRACKS),
        track_artists=len(_TRACK_ARTISTS),
        wrote_rows=not batch_already_present,
    )


async def reset_demo_catalog(settings: Settings) -> ResetSummary:
    """Retira el lote `BATCH_ID`, o se niega si la cascada tocaría algo ajeno.

    Los ids a borrar se leen de `demo_catalog_row`, no de las constantes de
    este módulo: es la marca, y no el contenido actual del fichero, la que
    define qué es "el lote" (m6-catalog.md §5.1 guarda 3).

    **No dice ya "y nada más" sin comprobarlo.** Esa frase era falsa para las
    relaciones -- ver `ResetWouldTouchForeignRowsError` -- y la comprobación
    está ahora antes del borrado, dentro de la misma transacción. Sigue **sin**
    guarda de entorno: negarse a limpiar dejaría a alguien con datos de ejemplo
    dentro y sin forma soportada de quitarlos, y prohibir escribir y prohibir
    limpiar no son la misma decisión.
    """
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                foreign_row = (
                    await connection.execute(
                        _RESET_WOULD_TOUCH_FOREIGN_ROWS_SQL, {"batch_id": BATCH_ID}
                    )
                ).first()
                if foreign_row is not None:
                    raise ResetWouldTouchForeignRowsError(
                        "El reset arrastraría por cascada filas de "
                        f"{foreign_row[0]} que no pertenecen al lote "
                        f"{BATCH_ID}; melora seed --reset-demo-catalog se "
                        "niega a borrar datos que no sembró. Deshaz esa "
                        "relación primero."
                    )

                track_ids = (
                    await connection.execute(
                        _SELECT_MARKED_IDS_SQL, {"entity_type": "track", "batch_id": BATCH_ID}
                    )
                ).scalars().all()
                album_ids = (
                    await connection.execute(
                        _SELECT_MARKED_IDS_SQL, {"entity_type": "album", "batch_id": BATCH_ID}
                    )
                ).scalars().all()
                artist_ids = (
                    await connection.execute(
                        _SELECT_MARKED_IDS_SQL, {"entity_type": "artist", "batch_id": BATCH_ID}
                    )
                ).scalars().all()

                # Orden de borrado: pista -> álbum -> artista. `album_track` y
                # `track_artist` caen solos por `ON DELETE CASCADE` desde
                # `track` (migración `0006_catalog`); si se borrara `artist`
                # antes que `track`, el `ON DELETE RESTRICT` de
                # `track.primary_artist_id` y `track_artist.artist_id`
                # rechazaría el borrado mientras quedara una pista sembrada
                # de por medio.
                if track_ids:
                    await connection.execute(_DELETE_TRACKS_SQL, {"ids": track_ids})
                if album_ids:
                    await connection.execute(_DELETE_ALBUMS_SQL, {"ids": album_ids})
                if artist_ids:
                    await connection.execute(_DELETE_ARTISTS_SQL, {"ids": artist_ids})
                await connection.execute(_DELETE_DEMO_ROWS_SQL, {"batch_id": BATCH_ID})
    finally:
        await engine.dispose()

    return ResetSummary(artists=len(artist_ids), albums=len(album_ids), tracks=len(track_ids))
