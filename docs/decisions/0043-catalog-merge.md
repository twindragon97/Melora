# ADR-0043: Merge administrativo de pistas y artistas

- Status: Accepted (D-363, D-364, D-365, D-366; 2026-11-13).
- Date: 2026-11-13
- Enmienda: ADR-0001 §9, ADR-0024 L116, ADR-0020 L137, ADR-0025 («Revisar si») y ADR-0014 L509 (lista abajo). Lo que no
  se menciona sigue vigente.
- Origen: inventario `docs/discovery/merge-inventory.md`; investigación `docs/research/merge-duplicates-research.md`;
  especificación `docs/specifications/m24d-merge.md` (su Anexo A es el borrador de este ADR); revisión de diseño
  `docs/quality/m24d-design-review.md` (H1-H8, C0 R1-R5, hechos M1-M7); maquetas `docs/design/m24d-mobile.html` y
  `docs/design/m24d-desktop.html` (D-366).

## Context

- ADR-0020 §2 y D-206 aceptan duplicados: la identidad no une por nombre y nunca hay merge automático. ADR-0020 deja a
  M24 el rol de base con el que se corrige.
- ADR-0001 §9 ya define el merge de pistas, pero con una tabla `TrackAlias` y reescribiendo el historial.
- ADR-0025 dejó los artistas duplicados (y los conflictos de MBID) esperando.
- En la instancia real hay 4 duplicados medidos (inventario §7): dos pistas (Avantasia · «Lay All Your Love On Me»,
  Def Leppard · «Pour Some Sugar On Me») y dos artistas (Guns N' Roses, Wind Rose; en ambos, una fila completa y otra sin
  referencias de proveedor). Ninguna regla automática los detecta.
- D-363 y D-364 fijan alcance (pistas y artistas; álbumes fuera), detección (el sistema propone, el admin une), undo
  exacto, privacidad, pantalla y audio. D-365 cierra las cinco preguntas de la especificación; D-366 aprueba las maquetas.

## Decision

1. **Ids viejos: redirección por `merged_into_id`, sin `TrackAlias`.**
   - `merged_into_id` ya es el alias, como en MusicBrainz y en `artwork` (ADR-0007).
   - Cadenas **comprimidas a un salto**, con `CHECK` contra sí misma e índice parcial.
   - Las rutas responden con la superviviente: `id` = B y el campo aditivo `redirected_from` = A.
   - *Descartadas:* `TrackAlias` (duplica `merged_into_id` sin un caso que la necesite); `404` para ids viejos (rompe
     colas, cachés y Liked del cliente instalado); cadenas de N saltos (dos criterios en el código y coste en cada
     lectura).

2. **Condiciones del cliente instalado (C0).** La forma de 1 la tolera: ningún parser rechaza claves desconocidas y los
   dos discriminadores por clave no la usan. A cambio, el servidor cumple:
   - **R1.** `GET /me/library/tracks/contains` responde con **las claves pedidas** y el valor de la superviviente (el
     cliente descarta claves que no pidió).
   - **R2.** `POST /media/tickets` **no redirige `asset_id`** (el cliente empareja tickets por `asset_id` exacto).
   - El campo se llama exactamente `redirected_from`, y la redirección **nunca añade** `track`, `video_id` ni `browse_id`
     a un objeto que antes no los traía (evita activar los discriminadores por presencia de clave).
   - Aceptados: R3 (filas A en pantalla sin progreso hasta releer), R4 (un like sobre una fila A vieja cae en B). R5 es
     pieza de cliente de M24d-2 (guardia de `/artist/A`).
   - *Descartado:* cambiar `id` sin campo de procedencia (el cliente no podría remapear) o versionar la API por esto.

3. **Escritura privilegiada por funciones `SECURITY DEFINER`** (`catalog_merge_tracks`, `catalog_merge_artists`,
   `catalog_undo_merge`). Plantilla: 0064 y 0050.
   - Propiedad de `melora_owner`; `search_path = pg_catalog, pg_temp` y todo calificado con `public.` (H1); `EXECUTE`
     solo para `melora_app`, **nunca** para `melora_worker`; sin SQL dinámico (el undo usa un `CASE` estático por tabla).
   - El permiso se comprueba en la ruta, que genera el `merge_id` y escribe la auditoría **antes** de llamar. La función
     exige esa fila de su propia transacción y toma de ella el actor (criterio A2/N1 de 0064, H2). La localiza por
     `action`, `resource_type`, `resource_id` = id absorbido (o `merge_id` al deshacer), `actor_session_id` no nulo y
     `xmin` en curso; el `merge_id` de `change_summary` debe coincidir con su parámetro (M6).
   - Valida dentro, de nuevo bajo bloqueo: argumentos no nulos y distintos, filas existentes y no fusionadas,
     `reason` ≤ 500.
   - `unique_violation` y `foreign_key_violation` salen como un SQLSTATE propio sin detalle; la ruta nunca registra ni
     devuelve `message_detail` (H8).
   - *Descartada:* `UPDATE`/`DELETE` por columnas a `melora_app` (patrón 0040:111). Harían falta en unas diez tablas,
     incluidas `track.merged_into_id`, `track_recording` (su `DELETE` se retiró a propósito, 0011:254), `track_artist` y
     `artist_provider_ref` (nadie tiene `UPDATE`, 0030); ampliaría para siempre lo que cualquier ruta puede hacer sobre
     datos de otros usuarios, y la app tendría que leer el registro privado del undo.
   - *Descartada:* rol de base propio con otra conexión (segunda credencial y otro pool para una operación rara).

4. **Registro del merge.**
   - `catalog_merge` es catálogo, legible por la app, y basta para calcular `can_undo`. No guarda el nombre del actor:
     se resuelve al leer y es «deleted user» si el id es NULL (H4).
   - `catalog_merge_moved_row` es dato privado: solo lo tocan las funciones; toda fila privada lleva `user_id`
     (`CHECK`), derivado del dueño si la tabla no lo tiene (H3); se borra en cascada con la cuenta, y la función la borra
     al deshacer el merge.
   - **No entra en `USER_SCOPED_TABLES`**, y es la única tabla con columna `user_id` que no entra (S1a-bis). Ese
     registro lo recorre `_delete_private_state` con `DELETE ... WHERE user_id = :id` **como `melora_app`**, y
     PostgreSQL exige `SELECT` sobre la columna que lee el `WHERE`: registrarla daría a la app DELETE y
     `SELECT (user_id)` sobre el diario, con lo que podría **contar filas por cuenta** — justo lo que prohíben el
     punto de grants de este ADR y D-363. Queda declarada en `CASCADE_DELETED_USER_TABLES`, y dos pruebas sostienen
     la exención: la FK de una sola columna hacia `app_user` con `confdeltype = 'c'`, y que al borrar una cuenta sus
     filas del diario quedan en cero.
   - El undo es exacto y **LIFO por superviviente**. Solo restaura lo que sigue como lo dejó el merge, comparando el
     `user_id` actual antes de tocar la fila (D-365 Q1), y no relanza las descargas canceladas.
   - *Descartado:* undo aproximado o sin registro (D-363.3 pide exacto); instantánea del nombre del actor (no se
     seudonimiza al borrar la cuenta).

5. **Reescribir o resolver al leer**, tabla por tabla (spec §4.2 y §4.4).
   - El **historial (`listen`) no se reescribe**: se lee con un salto, como `artwork`. `listen` sigue siendo solo
     inserción. Enmienda ADR-0001 §9.
   - `mix_item` y `recommendation_item` se resuelven al leer y se sustituyen al regenerar. Cierra ADR-0014 L509.
   - El love de Last.fm se mueve con la regla de los likes.
   - *Descartado:* reescribir `listen` (rompe su invariante de solo inserción y exigiría `UPDATE` sobre historial).

6. **Audio: el mejor disponible** (D-364.2). La superviviente conserva su audio; si solo lo tiene A, pasa a B. Las
   grabaciones se intercambian para que la de la superviviente corresponda a su audio.

7. **Metadatos y créditos:** los de la superviviente; solo se rellena su carátula si no tiene. *Descartado:* mezclar
   campo a campo (sin regla clara y no reversible de forma simple).

8. **Candidatos.**
   - Pista: mismo artista principal, título normalizado y `version_type`, con Δ de duración ≤ `tolerated_s` (más
     estrecho que D-363.2; dicho al owner en D-366).
   - Artista: mismo nombre normalizado, o mismo MBID vía `musicbrainz_lookup`.
   - Preseleccionada la más completa (D-365 Q4). Descartes persistentes por par y reversibles (D-365 Q2). Solo pares
     propuestos (D-365 Q5). Nunca hay merge automático (ADR-0020 §2, D-206).

9. **Concurrencia y cancelación del job** (corregido por M7).
   - `FOR UPDATE` de las dos filas en orden de id, con `lock_timeout`. Orden global de bloqueos: `track`, después cuota
     y job.
   - La descarga en curso de A se cancela **dentro de la función definer**, en la misma transacción que el merge
     (`downloading` y `validating` pasan a `cancel_requested`). Avisos, tiempo real y señal al worker salen **después**
     del commit. Si el merge falla, el job no queda cancelado («Nothing was changed» es cierto). El worker comprueba el
     estado bajo bloqueo antes de publicar (S7c, obligatorio).
   - *Descartado:* cancelar en el store con la conexión de la ruta, como proponía H5. `melora_app` solo tiene `SELECT`
     y `UPDATE (admin_priority)` sobre `acquisition_job` (0068, M7), y `withdraw_request` confirma por su cuenta.
   - Los escritores de referencias privadas (lista completa, con prueba de arquitectura) resuelven la entidad viva con
     `FOR KEY SHARE`.
   - **Dependencia:** bloquear filas exige `UPDATE` en alguna columna; `melora_app` lo tiene por
     `GRANT UPDATE (artwork_id)` de 0039 (M1). Una prueba de arquitectura falla si desaparece. El rol del worker se mide
     antes de S10b (H6).

10. **Privacidad.** Ninguna ruta, auditoría ni UI expone usuarios ni recuentos de datos privados (D-363.4).

## Enmiendas a insertar en otros ADR (las aplica el orquestador)

- **ADR-0001 §9:** `TrackAlias` → `merged_into_id`; el historial se resuelve al leer, no se reescribe.
- **ADR-0024 L116:** fusionada ⇒ superviviente.
- **ADR-0020 L137:** el rol queda decidido: funciones `SECURITY DEFINER` (ADR-0043 §3).
- **ADR-0025 «Revisar si»:** el merge de artistas está hecho; con MBID distinto no se une.
- **ADR-0014 L509:** cerrado (mixes y recomendaciones se resuelven al leer).

## Consequences

- **Positivas:**
  - un solo criterio de lectura para ids fusionados, igual que `artwork`;
  - los datos de usuario no se pierden al unir;
  - undo real y exacto;
  - sin grants nuevos de escritura amplios para `melora_app`.
- **Negativas:**
  - la lógica vive en PL/pgSQL: no tiene pruebas unitarias, se prueba contra `melora_ci` (con `downgrade`/`upgrade`
    explícitos, M2) y cada arreglo tras aprobar es una migración nueva;
  - los ficheros de audio de A quedan sin uso hasta que exista la limpieza de `media.delete`;
  - un job cancelado no vuelve con el undo.
- **Riesgos aceptados:**
  - retención de `catalog_merge_moved_row` (dato privado en reposo) mientras el merge viva: `later_merge` es un bloqueo
    temporal y borrarlas antes dejaría `can_undo = true` sin nada que restaurar. Se puede atar a la retención de
    auditoría (M24b) si algún día molesta;
  - `merge.busy` es un canal lateral débil: revela que alguien escribe sobre A o B en ese instante;
  - `is_downloading` en los candidatos, que el admin ya ve por M24c.

## Revisar si

- Aparecen álbumes duplicados (hoy no hay ninguno, D-363.1).
- El catálogo crece tanto que la consulta de candidatos necesita índice.
- Se añade la unión manual de pares no propuestos (D-365 Q5).
