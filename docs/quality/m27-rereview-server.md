# M27: segunda revisión del servidor (los arreglos F1 a F5)

**Alcance:** `git diff abc14b84..a9c737b9 -- MeloraServer` (e6013fa1, 18ea1cb2, c167a953, 298610d2, a9c737b9). Revisión de solo lectura, 2026-10-26.
**Pruebas:** no ejecuté ninguna. La batería unitaria y de arquitectura (3642 en verde) la midió el orquestador, y la de integración se estaba ejecutando a la vez.

## Veredicto: PASS con cambios

Ningún hallazgo es de nivel BLOCK. F1, F3 y F5 (R-L4, R-L5, R-L6) cierran lo que citan. F2 cierra R-M1 por la vía (c), que devuelve la fila a `pending` desde la ruta. F4 cierra M3, pero con el arreglo entra un desalojo sin exclusión mutua en el camino de las peticiones. R-L8 sigue abierto.

## ¿Cierra cada arreglo su hallazgo?

| Arreglo | Hallazgo | ¿Lo cierra? | Pruebas |
|---|---|---|---|
| F1 | L-1 `fec0::/10` | Sí. `_DENIED_NETWORKS` se aplica a cada candidato de `_with_embedded`, incluidas las direcciones embebidas. Además se añade un plazo total por descarga. | `fec0::1` en la parametrización y prueba del servidor que gotea. Con el código anterior habrían fallado. |
| F2 | R-M1 | Sí, por la vía (c). `OriginalMissingError` provoca el `UPDATE` condicional y la respuesta `404 pending`, y `last_accessed_at = now() + 1 microsegundo` deja la fila reclamable por `_CLAIM_SQL`. El `DatabaseUnavailableError` de `mark_original_missing` cae dentro del manejador de 503 de la ruta (`media_artwork.py:123`). | Las de publicación sirven: con el código anterior se quedaría el destino truncado. Las de la ruta usan un lector falso: «una sola transición» la garantiza el falso, y el SQL sólo se compara como texto (ver H4). |
| F3 | R-M2 | Sí. `_run` captura `Exception` y vuelve a lanzar `CancelledError`; `on_flushed` queda aislado y `_pending` tiene un tope de 500 que descarta lo más antiguo. El `OSError` se captura en `_run` y no en `write_blurhashes`, como proponía la revisión. Es aceptable, porque `flush` ya ha sacado el lote antes y no se reintenta en bucle. | Sirven: las pruebas de `OSError` y de `on_flushed` comprueban que la tarea sigue viva. |
| F4 | M3 (auditoría) | Sí: se mide, se desaloja una vez con `make_room`, se vuelve a medir y, si no cabe, se sirve sin guardar. | Sirven para el camino de una sola petición. La concurrencia no se prueba (H1). |
| F5 | R-L4, R-L5, R-L6 | Sí. Comprobé que el cupo se cuenta bien al cancelar: el *callback* de terminación libera exactamente una vez, `cancel()` sobre una tarea que ya corre no hace nada, sobre una pendiente dispara el *callback*, y un fallo de `submit` libera una vez. | `test_cancelar_al_que_espera...` fallaría con el `async with` anterior, porque el pico llegaría a 4. |
| F5 | R-L8 | **No del todo** (H2). | La prueba no tiene en cuenta la descarga. |

## Hallazgos

| ID | Sev. | Fichero:línea | Problema | Arreglo |
|---|---|---|---|---|
| H1 | media-baja | `derivatives.py:149-160` (`_fits_budget`); `artwork_janitor.py:265` (`make_room`, `LRU_BATCH_SIZE=50`) | El *single-flight* es por `(hash, perfil)`. Si N derivados distintos fallan la caché a la vez con el disco sobre el presupuesto, cada uno llama a `make_room` y se desalojan N×50 originales para hacer sitio a unos WebP de unos 20 KB. Una cuadrícula de 48 portadas puede desalojar unas 2400. La respuesta HTTP espera a todo eso, con el borrado de ficheros incluido. Además, cada petición pasa a borrar ficheros, que es justo la carrera de R-M1: ahora se recupera, pero cada recuperación es una descarga más. | Un `asyncio.Lock` en `ArtworkDerivatives` alrededor de `make_room`, y volver a medir después de tomarlo (quien espera mide de nuevo antes de desalojar). Añadir una prueba con dos `_store` concurrentes sobre el presupuesto que compruebe `make_room_calls == 1`. |
| H2 | baja | `config.py:1335` (tope de 50 s); `artwork_ingest.py:531-532` (la espera va antes de `_download`); `image_fetch.py:38` (`COVER_DEADLINE_SECONDS=30`); `LEASE_SECONDS=60` | R-L8 sigue abierto: 50 s de espera más una descarga de hasta 30 s por fuente suman más que el lease de 60 s, y otro trabajador puede reclamar la fila, que es el síntoma que describía la revisión. La prueba sólo comprueba `delay <= LEASE-10`. Sólo afecta a desarrollo. | Topar la espera en `LEASE - COVER_DEADLINE - margen` (unos 25 s), o renovar el lease después de la espera. Que la prueba compruebe la suma. |
| H3 | baja | `artwork_files.py:96` (`filecmp.cmp`) | Hay una carrera nueva (TOCTOU): si el janitor borra el destino entre `is_file()` y `cmp`, sale un `FileNotFoundError`. Antes, `exists()` seguido de `os.replace` no podía fallar así. En `_publish` (`artwork_ingest.py:630-633`) sólo hay un `finally`, así que la excepción llega a `_work` o al fetch-through, donde se registra, y la fila queda reclamada hasta que caduca el lease, unos 60 s. | Envolver `filecmp.cmp` en `try/except FileNotFoundError` (tratarlo como distinto) y seguir con `os.replace`. |
| H4 | baja | `artwork_servable.py:30-37`; `test_media_artwork_route.py` (la prueba de la cadena SQL) | Ni `_MARK_ORIGINAL_MISSING_SQL` ni su interacción con `_CLAIM_SQL` (`last_accessed_at <= evicted_at`) se han ejecutado nunca contra Postgres: la unitaria sólo compara la cadena. El razonamiento es correcto (`now()` es constante dentro de la transacción), pero no está medido. | Prueba de integración (para `test-verifier`): una fila `available` con un hash pasa a `pending` con `mark_original_missing`; la segunda llamada devuelve `False`; `claim_next` la reclama. Salvo que la batería que se está ejecutando ya lo cubra. |
| H5 | baja | `artwork_servable.py:33-34` | Hay un bucle sin freno. Si algo hace que el original falte de forma sistemática (por ejemplo, la API y el worker montan volúmenes de medios distintos), cada vista vuelve a descargar la portada, porque `fetch_attempts = 0` reinicia el presupuesto de reintentos. Antes la fila se quedaba en `pending` y se veía; ahora genera tráfico de salida sin límite y sólo deja un `warning`. Un caso parecido y benigno: dos peticiones que se cruzan con una republicación pueden degradar una fila ya sana y provocar una descarga de más. | Conservar `fetch_attempts`, o contar las autocuraciones por fila o hash y pasar a `error` o `unavailable` al superar un umbral. Como mínimo, una métrica o un `error` cuando se repita. |
| H6 | baja | `image_cpu.py:33` | El `ThreadPoolExecutor` propio no se cierra nunca: no hay `aclose` ni entrada en el lifespan. Antes, `to_thread` usaba el ejecutor por defecto, que `asyncio.run` sí cierra. Al salir, `concurrent.futures` espera a los hilos (acotado), y en las pruebas cada `ImageCpu` deja hasta `threads` hilos ociosos. Es el mismo tema que R-L5. | `ImageCpu.aclose()` con `shutdown(wait=False, cancel_futures=True)`, llamado con `_close_quietly` después de los derivados. |
| H7 | nit | `app.py:43` | `from typing import Protocol` está entre `contextlib` y `datetime`, fuera del orden de isort. | Reordenar, o pasar `ruff check --fix` si el CI tiene lint. |
| H8 | nit | `derivatives.py:146` | Cada derivado que falla la caché lanza un `SUM` sobre `artwork`, y uno más si está sobre el presupuesto. Si está sobre el presupuesto y no se puede liberar, nada se guarda y cada vista repite el render y las dos consultas. El render ya está acotado por `image_cpu`. | Aceptable. Si molesta, guardar el resultado de `storage_usage` en caché unos segundos. |

## Comprobado y correcto

- `app.state.artwork_janitor` se asigna sin condiciones (`app.py:838`) antes de que se use `make_room` (`app.py:875`).
- `_DENIED_NETWORKS`: si las versiones no coinciden, `ip in network` devuelve `False` y no lanza; las IPv4 denegadas también se aplican a las embebidas.
- `flush` saca el lote antes de escribir, así que un fallo no se convierte en un bucle caliente.
- El cierre del lifespan tiene una guarda por pieza y cierra los derivados después de los productores.
- `ImageCpu`: si el bucle está cerrado, `call_soon_threadsafe` lanza `RuntimeError`, que se suprime.

## Para pasar a PASS

1. H1: la exclusión mutua en `make_room` desde los derivados, con su prueba.
2. H2: recalcular el tope de desarrollo para que la suma quede por debajo del lease.
3. H3: una línea.
4. H4: confirmar la cobertura de integración o encargarla.

H5 y H6 pueden anotarse con una decisión explícita.

Toca superficie sensible (la lista anti-SSRF de F1 y los ficheros y el presupuesto de F2/F4), así que pasa a `security-auditor` sobre el mismo diff.
