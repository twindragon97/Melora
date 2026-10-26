# M27 · Revisión de código

## Servidor (`git diff 1856cdf..HEAD -- MeloraServer/src`, 2026-10-26)

**Veredicto: PASS con cambios.** Nada de nivel BLOCK. Hay un fallo de corrección sin camino de recuperación (R-M1) y un bucle que puede morir en silencio (R-M2). El resto es robustez y duplicación. La seguridad queda para la auditoría paralela.

Comprobado sin hallazgo:

- **Upsert sin huérfanas (S4b2).** El `ON CONFLICT DO NOTHING` espera al COMMIT del ganador. El `SELECT` de las colisiones va en una sentencia aparte, con una instantánea nueva, así que lo ve.
- **Claim y lease (S5a/S12b).** Usan `SKIP LOCKED` en una sola sentencia. Que `_CLAIM_ONE_SQL` no lleve la guarda de desalojo es intencionado: la petición de bytes cuenta como vista.
- **Colapso (S5b) frente al claim, la promoción y el desalojo.** No hay interbloqueo: los tres bloquean con `FOR UPDATE SKIP LOCKED` y nunca esperan.
- **Colapsos encadenados L→S y S→T.** Se serializan sobre S. La compresión es una sentencia posterior y ve el commit del otro, así que se mantiene el salto único.
- **Lifespan.** Todo para al apagar:
  - el flusher del oyente, en el `finally` de `run`;
  - el backfill y el janitor, con `_stop_task`;
  - la ingesta y el fetcher (con sus `_through_tasks`), con `aclose`.
- **Cotas.** Todo está acotado:
  - oyente: 5000 ids;
  - interés: 2000 por sesión, durante 10 min;
  - backfill: 500 en cola más 2000 tratados;
  - racha de 404: 4096;
  - cola de miniaturas: `max_pending`;
  - single-flight de derivados: se limpia al terminar.
- **Forma del objeto `artwork`.** Seis claves en las filas de pista, álbum, artista, externos y Descargas. La renovación y `artwork.changed` van sin `inherited`, como dice la spec §2.5. Se firma por petición o por stream en todos los caminos. No hay discriminadores nuevos.

| id | sev. | hallazgo | dónde | escenario | remedio |
|---|---|---|---|---|---|
| R-M1 | media | Carrera entre el borrado de ficheros del janitor y la republicación del mismo hash | `artwork_janitor.py:323-333` (`_delete_files`); `artwork_ingest.py:610-625` (`_publish`) | 1. El janitor confirma el desalojo de S, con hash H. 2. Un fetch-through (S12b, sin guarda) o el paso 2 de otra fila X con la misma imagen renombra el original a la ruta de H. 3. El janitor comprueba `is_hash_in_use(H)`, que da falso porque X aún no publicó. 4. El janitor hace `unlink`. 5. X publica y queda `available` sin original. La ruta devuelve `404 pending` para siempre: `DerivativeUnavailableError` → `_pending`, una `available` no es reclamable y nada la devuelve a `pending`. Si es `persistent`, el janitor no vuelve a tocarla. | Elegir una: (a) tras el `UPDATE` de `publish`, comprobar que el original existe y, si no, volver a `pending` con `evicted_at`; (b) `pg_advisory_xact_lock(hashtext(H))` alrededor de comprobar y borrar, y del `UPDATE` de publicar; (c) en `media_artwork._serve`, ante `DerivativeUnavailableError` en una `available`, devolverla a `pending`. Prueba con un hook que fuerce el orden. |
| R-M2 | media | El escritor de BlurHash muere en silencio y su lote crece sin tope | `artwork_ingest.py:152-156` (`_run`), `:138-150`; `artwork_store.py:186-202` (sólo `SQLAlchemyError`) | El bucle no tiene `except Exception`, a diferencia del fetcher, el janitor y el backfill. Un `OSError` de conexión (en `touch` y en el backfill se captura aparte, así que sale) o un fallo de `on_flushed` mata la tarea. Desde entonces `_pending` crece sin límite, no se guarda ningún BlurHash de miniatura hasta reiniciar y el paso 2 deja de despertarse por lotes. | `except Exception` con registro en `_run`; `OSError` en `write_blurhashes`; tope de `_pending` que descarte lo más antiguo, porque el paso 2 lo recalcula. |
| R-L1 | baja | Posible interbloqueo entre `touch` y `collapse_into` | `artwork_refs.py:131-136`; `artwork_fetch_store.py:303-316` | `touch` bloquea varias filas sin orden fijo. Si una respuesta sirve la perdedora L (aún `pending`) y la superviviente S, `touch` puede tomar L y luego S mientras el colapso tiene S y espera L. Postgres aborta uno. El colapso se recupera con el lease de 60 s y `touch` sólo avisa: se pierde trabajo, no datos. | Bloquear en orden por id (subselect `ORDER BY id FOR UPDATE`), o documentar que se acepta. |
| R-L2 | baja | El colapso no comprueba que la superviviente siga teniendo el hash | `artwork_fetch_store.py:161`, `:304-306` | Si el janitor desaloja S entre `find_hash_owner` y el `FOR UPDATE`, L se funde en una S `pending` y se tiran los bytes recién bajados. Se recupera cuando se vuelva a ver, pero es una descarga perdida. | Leer también `content_hash` en el `FOR UPDATE` y exigir que siga siendo H; si no, `False`. |
| R-L3 | baja | La recomprobación de S12 no hace lo que dice el comentario | `artwork_janitor.py:127-153` | El `NOT EXISTS` del `UPDATE ... FROM picked` usa la misma instantánea que `picked`, así que no ve un like confirmado durante la sentencia. La ventana [DA-3] está aceptada en ADR-0007. | Corregir el docstring o quitar el segundo `NOT EXISTS`. |
| R-L4 | baja | `ImageCpu.run` libera el semáforo si se cancela quien espera, con el hilo aún vivo | `image_cpu.py:28-30` | S7b lo arregló sólo en `run_within`. Hoy sólo se cancela al apagar, pero un llamante futuro cancelable rompería el tope de 4. | Proteger con `shield` y liberar al terminar el hilo, o documentar la restricción. |
| R-L5 | baja | Derivados en vuelo sin cierre | `derivatives.py:82-99` | No hay `aclose`: al apagar quedan tareas pendientes («Task was destroyed but it is pending»). | `aclose()` que cancele y espere `_in_flight`, llamado en el lifespan. |
| R-L6 | baja | Un fallo al cerrar se salta los cierres siguientes | `app.py:397-408` | Si `thumbnail_ingest.aclose()` lanza, ni el fetcher ni `image_fetcher` se cierran, que es lo que el docstring dice evitar. | Un `try` por pieza. |
| R-L7 | baja | Sin llavero, las filas de Descargas del stream pierden `url` y `expires_at` | `routes/events.py:69-72`; `download_artwork.py:38-46` | La trama sale sin firmar y `unsigned_artwork` tiene cuatro claves, no seis. `artwork.changed` sí las lleva a `null`. | Si no se puede firmar, añadir `url: null` y `expires_at: null`. |
| R-L8 | baja | La espera de desarrollo puede igualar el lease | `artwork_ingest.py:512-513`; `LEASE_SECONDS=60`; tope de la espera de desarrollo, 60 s | Con 60 s de espera más la descarga, el otro trabajador reclama la misma fila. Es inocuo, pero confunde el paquete de prueba. | Tope por debajo del lease, por ejemplo 45 s. |
| R-D1 | baja | Duplicación | `media_tickets.py:60,112` y `artwork_refs.py:39,187` (plantilla y `artwork_url` idénticas); `_rfc3339_utc` y el formato en línea de `track_row.artwork_url_fields`; `_free_bytes` tres veces; `_warn_if_persistent_near_budget` en fetcher y janitor; `unsigned_artwork` frente a `artwork_object` | Si una copia cambia y la otra no, la renovación y las filas firman URL distintas. | Una sola `artwork_url` en `media/artwork_refs.py`, una función de fecha, `_free_bytes` en `artwork_files` y el aviso compartido. |

No se reabren las decisiones ya registradas:

- álbumes del catálogo fuera del backfill;
- filas de catálogo en Descargas;
- `null` en los externos de género;
- sin `artwork.changed` sin permiso de descargas;
- `i.ytimg.com`;
- DA-7.

No se ejecutaron pruebas: la batería estaba en marcha. R-M1 sale de razonar sobre el código; no está reproducido.
