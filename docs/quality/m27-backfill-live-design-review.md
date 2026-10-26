# M27 · Revisión de diseño de D-251/D-252 (`m27-backfill-live.md`)

Revisión de sólo lectura sobre `fe9cdfc8`, hecha el 2026-10-26 y transcrita por el orquestador.

**Veredicto: PASS con cambios.** El id virtual cabe en 0039 sin migración y el reparto por alias no filtra
nada entre sesiones. Antes de empezar S-live1 hay que enmendar la especificación con H1 y H2.

## Hallazgos

| # | Sev. | Dónde | Problema | Arreglo |
|---|---|---|---|---|
| H1 | Alta | spec §2.2/§2.6; `routes/media_artwork.py:111-119` | Los limitadores cuentan antes de `_serve`, así que cada `404 pending` de un V gasta cupo de los 600/min | Servir V con `url: null` y `expires_at: null`; enmendar `m27-artwork.md:528`. El cliente ya lo soporta: `artwork_image.dart:375` no pide nada y no hay brillo |
| H2 | Alta | `artwork_interest.py:23` frente a `artwork_backfill.py:39` | Con H1, V no tiene ticket y no hay renovación que refresque el interés. Vaciar el carril de servidas puede tardar ~1000 s, más 600 s por cada freno | `INTEREST_TTL_SECONDS = 1800`; sigue acotado por `MAX_INTERESTS_PER_SESSION = 2000` |
| M1 | Media | spec §1.2 | El barrido recorre filas que nunca se resolverán | Filtrarlas en SQL: pista con `track_recording`, externos con `browse_id`, artista con canal. Las que el proveedor deja sin imagen cuestan ~2 s por reinicio, aceptado sin migración |
| M2 | Media | spec §2.2/S-live1 | No dice dónde se acuña V | Sólo en `resolve_for_tracks`/`albums`/`artists` (instancia con cola, `app.py:646`) y en `external_library.py`. Los caminos por `resolve_for_artwork_ids` no acuñan V, y es correcto. Un álbum creado después del arranque cuyas pistas ya tienen carátula espera al siguiente reinicio |
| M3 | Media | spec §3 T-live | No exige el oyente real | Usar el arnés `_World` de `tests/integration/test_artwork_events.py` (LISTEN → lote → relectura). Quitar §2.4 tiene que ponerlo en rojo |
| L1 | Baja | spec §2.4 | «Pocos alias» no es exacto | Acotado por las entidades que referencian R (decenas). Deduplicar, sin tope |
| L2 | Baja | spec §1.1 | La SQL toma la primera pista **con carátula** | Corregir el texto |
| L3 | Baja | `artwork_backfill.py:43,121-125` | Los dos carriles comparten la memoria `_settled` de 2000 entradas | Memoria propia del barrido, o aceptarlo |
| L4 | Baja | spec §2.3 | `FOR SHARE` dentro de `INSERT … SELECT … ON CONFLICT` | Mantener la comprobación en T-live; la spec ya tiene alternativa |

## Respuestas

1. **0039 admite el alias.** `kind` se copia de R. `persistence` y `state` toman sus valores por defecto,
   y `content_hash` y `blurhash` quedan a NULL. No es un alias de sí mismo, la FK apunta a R y `melora_app`
   tiene INSERT. No hace falta `artwork_source` ni tocar enums. Todos los lectores resuelven al superviviente.
2. **Volumen:** H1.
3. **TTL del interés:** H2.
4. **§2.4** es correcto (`hub.py:550-564`), está acotado y no filtra nada (`sessions_matching`). Falta M3.
5. **Instancias sin cola:** M2.
6. **Interacciones:**
   - el janitor ignora los alias y nunca borra V;
   - el fetcher no los reclama;
   - el colapso los recomprime;
   - V no lleva nada del usuario.
7. **Barrido:** la paginación es sólida y la promoción correcta. No hay bucle activo. Devolver 0 **sólo**
   cuando `lookup` es `None`. Faltan M1 y L3.
