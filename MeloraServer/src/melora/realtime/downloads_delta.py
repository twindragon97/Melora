"""Diferencia entre dos fotos de «mis descargas» (M19 S8b, spec m19 §1.5 y §2).

Función pura, sin base de datos ni reloj: recibe las filas de la última foto
enviada y las de la relectura, ambas ya indexadas por la clave de
`merge_download_rows`, y dice qué filas hay que subir (`upserts`) y cuáles han
salido (`removed`).

Un cambio de identidad (`external|vid` -> `track|…`) no necesita caso aparte: la
clave vieja ya no está (sale como `removed`) y la nueva es una fila nueva (sale
como `upsert`). Por eso toda fila y todo `removed` llevan `external_video_id`
cuando se conoce: el cliente enlaza ambas con él.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

RowKey = tuple[object, ...]
RowBody = Mapping[str, object]

#: Campos que cambian a cada tick de progreso. Quedan fuera de la comparación:
#: ese flujo va por `download.progress`, y compararlos haría un upsert por tick.
#: `phase` y `attempt` **sí** cuentan: cambian pocas veces por descarga y un
#: cambio de intento reinicia los bytes, algo que el cliente sólo ve si recibe
#: la fila.
PROGRESS_FIELDS = frozenset({"bytes_done", "bytes_total", "percent", "speed_bps", "eta_s", "progress_seq"})

#: Campos de `display_snapshot.artwork` que dependen de la sesión y del reloj (M27 R-M5): cada
#: firma lleva un *nonce*, así que compararlos haría un upsert por cada lectura. El cambio que
#: importa es el de `artwork_id`, `state` o `blurhash`.
SIGNED_ARTWORK_FIELDS = frozenset({"url", "expires_at"})

#: `row_state` de una fila salida de la que no se sabe nada más (una fila
#: externa sin pista): la misma respuesta que da la escalera de disponibilidad
#: cuando no hay solicitud propia ni audio.
ROW_STATE_WITHOUT_TRACK = "not_available"


@dataclass(frozen=True, slots=True)
class RowsDelta:
    upserts: list[RowBody]
    removed: list[dict[str, object]]

    @property
    def is_empty(self) -> bool:
        return not self.upserts and not self.removed


def gone_keys(previous: Mapping[RowKey, RowBody], current: Mapping[RowKey, RowBody]) -> list[RowKey]:
    """Las claves de la foto anterior que ya no están, en el orden de aquella."""
    return [key for key in previous if key not in current]


def compute_delta(
    previous: Mapping[RowKey, RowBody],
    current: Mapping[RowKey, RowBody],
    removed_row_states: Mapping[RowKey, str],
) -> RowsDelta:
    """`removed_row_states` trae el `row_state` de las filas salidas, calculado
    por quien relee dentro de la misma transacción; una clave ausente cuenta
    como `ROW_STATE_WITHOUT_TRACK`."""
    upserts = [body for key, body in current.items() if _differs(previous.get(key), body)]
    removed = []
    for key in gone_keys(previous, current):
        old = previous[key]
        entry = {
            "track_id": old.get("track_id"),
            "external_video_id": old.get("external_video_id"),
            "variant_key": old.get("variant_key"),
            "row_state": removed_row_states.get(key, ROW_STATE_WITHOUT_TRACK),
        }
        if _is_import_pick(old):
            # El cliente casa estas filas por `resolution|<id>` (M20 §9.6); el resto de
            # entradas conserva su forma de siempre.
            entry["resolution_id"] = old["resolution_id"]
        removed.append(entry)
    return RowsDelta(upserts=upserts, removed=removed)


def _is_import_pick(body: RowBody) -> bool:
    return (
        body.get("track_id") is None
        and body.get("external_video_id") is None
        and body.get("resolution_id") is not None
    )


def _differs(previous: RowBody | None, current: RowBody) -> bool:
    if previous is None:
        return True
    return _comparable(previous) != _comparable(current)


def _comparable(body: RowBody) -> dict[str, object]:
    comparable = {name: value for name, value in body.items() if name not in PROGRESS_FIELDS}
    snapshot = comparable.get("display_snapshot")
    if isinstance(snapshot, Mapping) and isinstance(snapshot.get("artwork"), Mapping):
        artwork = snapshot["artwork"]
        comparable["display_snapshot"] = {
            **snapshot,
            "artwork": {
                name: value for name, value in artwork.items() if name not in SIGNED_ARTWORK_FIELDS
            },
        }
    return comparable
