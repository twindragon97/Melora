# Auditoría de seguridad del diseño: `saved-album-import.md` (D-257)

Fecha: 2026-10-27. Auditor: `security-auditor` (read-only). Objeto: `docs/specifications/saved-album-import.md`
en `81ab8ee7`.

**Veredicto: PASS con condiciones.** Las condiciones A1-A7 y las dos notas se aplican como texto vinculante
de la especificación. A8 necesita el acuse del owner y queda como única pregunta de §9.

## Condiciones

| # | condición | se aplica en |
|---|---|---|
| A1 | El refresco aplica el tope de 200 posiciones sobre presentes **más** ausentes conservadas. Si añadir lo superara: no se aplica y se audita. | §3.3 |
| A2 | Marcar ausentes sólo tras una respuesta validada y no vacía. «No existe», o una caída de más del 50 % de las posiciones, es sospechosa: tiene que verse en dos refrescos separados al menos 24 h antes de marcar. Una sola lectura fallida nunca pone `fetched_at = now()` con todo marcado. | §3.3 |
| A3 | No mandar `missing_since` al cliente: sólo `upstream: {"available": false}`. La fecha se queda en el servidor, porque revelaría cuándo alguien abrió el álbum. | §3.2 |
| A4 | El presupuesto de 30/hora cuenta toda llamada intentada al proveedor, fallos incluidos. Tras un fallo, espera (`refresh_claimed_until = now() + 15 min`, no NULL). El refresco tiene presupuesto propio, nunca el cupo de búsqueda de un usuario (coincide con el hallazgo 7 de la revisión). | §3.3, §5 |
| A5 | El refresco registra carátulas sólo con `ArtworkServing.register_source`, con la misma lista de permitidos; nunca escribe `artwork_id` desde una URL cruda. | §3.3, §4 |
| A6 | `pg_advisory_xact_lock` por usuario (`data/advisory_lock.py`) antes de contar el tope diario. | §2 |
| A7 | Todo `UPDATE` del catálogo en importación y refresco va unido a `album_provider_ref`. Prueba de que un álbum no importado nunca se toca. | §3.3, T3 |
| A8 | Convertir los 4 guardados privados existentes publica «alguien en este servidor guardó X». En un servidor doméstico pequeño eso puede acercarse a revelar quién. El owner tiene que darse por enterado. | §9 |

## Notas

- Decir en S2 que `album.id` es `uuid4`.
- Hipótesis a comprobar en S1: si algún trabajo de fusión o deduplicación existente reescribe
  `album_track.track_id` como `melora_app`. Si lo hace, necesita permiso.
