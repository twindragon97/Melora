# M27 — Re-revisión del servidor, ronda 3

Alcance: `git diff a9c737b9..HEAD -- MeloraServer` (61478da F6/H1, 46348cb F7/H3, 2486945 F8/H2, 72c6767 T-H4).
Revisor: code-reviewer (read-only). Pruebas no re-ejecutadas: las mediciones del orquestador (unit+arch 3644, H4 5, `-k artwork` 82) se aceptan tal cual.

## Veredicto: **PASS**

Los tres hallazgos (H1, H2, H3) quedan cerrados, y H4 tiene ahora cobertura de integración. No hay defectos bloqueantes. Hay dos observaciones de severidad baja y una informativa.

## Hallazgos

| Sev. | Fichero:línea | Problema | Arreglo esperado |
|---|---|---|---|
| Baja | `src/melora/media/artwork_janitor.py:276` (con `artwork_ingest.py:656` y `derivatives.py:154`) | Quien espera el cerrojo decide si se salta el desalojo con `_exceeded_limit()`, que mide **sin los bytes de quien llama**. Pero los que llaman (`_refuses_for_budget`, `_fits_budget`) solo vuelven a medir **una vez** con sus bytes y no repiten el bucle. Si, tras la pasada anterior, el uso queda justo por debajo del presupuesto pero no hay sitio para los bytes propios, el que esperaba recibe `> 0`, vuelve a medir, sigue sin caber y **se niega**. Antes del cambio habría desalojado su propio lote. El razonamiento de devolver «lo que liberó la pasada anterior» se sostiene, porque nadie lee la cifra como «yo liberé N», pero se pierde un reintento en el borde. Con lotes de `LRU_BATCH_SIZE` (50) el caso es estrecho: el derivado se sirve sin guardarse y la ingesta se rechaza. | Elegir una de dos: pasar `new_bytes` a `make_room(needed_bytes)` y comparar el límite con ellos, o aceptarlo y anotarlo como decisión. |
| Baja | `tests/unit/test_artwork_janitor.py` `TestMakeRoomMutualExclusion` | Solo se prueba la rama «ya cabe → no desalojar». Falta la rama complementaria: un waiter que sigue por encima del límite tras la pasada ajena **sí** desaloja otro lote. Una mutación que devolviera siempre `_last_pass_evicted` a los waiters pasaría la prueba. | Añadir el caso «sigue lleno tras la pasada → segundo `evict_lru`». |
| Info | `src/melora/platform/config.py:1340-1345` / `artwork_ingest.py:549-568` | El tope `LEASE − COVER_DEADLINE − 5 s` (25 s) supone **una** fuente y ninguna espera en `limiter.acquire`. `_download` recorre todas las `source_urls`, cada una con su propio plazo de 30 s, y antes espera el limitador; con 2 fuentes se alcanza el lease de 60 s incluso con retraso 0. Es **previo** a este diff: el tope cumple lo que H2 pedía. | Ninguno en este milestone. Si importa, apuntarlo en mejoras: un plazo global por claim o la renovación del lease. |

## Comprobaciones pedidas

1. **¿Cierra cada arreglo su hallazgo?**
   - **H1 (F6):** sí. `asyncio.Lock` por instancia; `passes_seen` se lee antes del `async with`, así que un waiter detecta una pasada completada mientras esperaba. Ningún llamador interpreta la cifra como bytes ni como filas propias: los tres (`_refuses_for_budget`, `_fits_budget`, `_enforce_budget`) solo distinguen `== 0` de `> 0` y vuelven a medir. Si la pasada anterior desalojó 0, el waiter que ya cabe recibe 0 y se niega; es coherente, porque no había nada desalojable hace un instante.
   - **H3 (F7):** sí. `_destination_matches` convierte el `FileNotFoundError` de `filecmp.cmp` en «distinto» y `os.replace` publica. Otros `OSError` siguen propagándose, que es lo correcto.
   - **H2 (F8):** sí. El tope se deriva de las constantes reales (60 − 30 − 5 = 25 s) y avisa al recortar. `test_m27_f5_lifecycle` fija la relación `delay + COVER_DEADLINE < LEASE`.
2. **Defectos nuevos:**
   - *Alcance del cerrojo:* cubre `evict_lru` y `_delete_files`, más `_exceeded_limit` en la rama del waiter. No hay E/S externa ni esperas largas dentro. Es por proceso: solo el proceso `api` construye `ArtworkJanitor`, `ArtworkFetcher` y `ArtworkDerivatives` (`app.py:838-875`), así que basta con un `uvicorn` de un worker. Con varios workers el cerrojo no serializaría entre ellos (nota, no defecto actual).
   - *Reentrada / interbloqueo:* no hay. `_enforce_budget` llama a `make_room` **sin** tener el cerrojo, y `make_room` no se llama a sí mismo ni llama a `_enforce_budget`. `asyncio.Lock` no es reentrante, pero ningún camino lo necesita.
   - *Import diferido en `config`:* sigue el patrón que ya existe en el fichero (`config.py:1315` importa `melora.media.artwork_ingest` de forma diferida para `ArtworkStorageLimits`; igual con `acquisition`, `playback`, etc.). No añade dependencia de capa nueva ni ciclo: `artwork_ingest` e `image_fetch` no importan `platform.config` a nivel de módulo. Sin drift.
3. **¿Las pruebas tienen sentido?**
   - Exclusión mutua: es significativa (5 concurrentes → un solo `evict_lru`), pero cubre una sola rama (ver la tabla).
   - Publicación con destino que desaparece: simula la carrera real (borra el fichero y lanza `FileNotFoundError`) y comprueba el contenido publicado y que el temporal ya no existe. Correcta.
   - `test_artwork_collapse::test_it_is_capped` compara el resultado con la propia función, así que es casi tautológica. El valor numérico lo fija `test_m27_f5_lifecycle`, así que se acepta.
   - Integración H4 (5): cubre la ruta (404 `artwork.pending`, columnas reseteadas, segunda petición sin segunda transición), el `UPDATE` condicional por hash, la idempotencia, la `pending` que no se toca, 8 concurrentes con una sola transición (con `asyncio.timeout`) y que la fila se pueda reclamar. Son significativas. La aserción `claim_next(...) is None` depende de que `_seed`/`_clean_catalog` dejen la tabla limpia; hoy verde.

## Siguiente paso
No toca superficie de autenticación ni de aislamiento multiusuario. Aun así afecta al disco compartido y al desalojo, así que debe pasar por `security-auditor` según el proceso (milestone-gates).
