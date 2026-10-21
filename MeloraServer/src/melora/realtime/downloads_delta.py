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
    upserts = [body for key, body in current.items() if previous.get(key) != body]
    removed = []
    for key in gone_keys(previous, current):
        old = previous[key]
        removed.append(
            {
                "track_id": old.get("track_id"),
                "external_video_id": old.get("external_video_id"),
                "variant_key": old.get("variant_key"),
                "row_state": removed_row_states.get(key, ROW_STATE_WITHOUT_TRACK),
            }
        )
    return RowsDelta(upserts=upserts, removed=removed)
