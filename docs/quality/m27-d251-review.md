# M27 · Revisión de D-251 (F10, S-sw1, S-sw2, S-sw3)

`git diff 19ebd12f..HEAD -- MeloraServer`, 2026-10-26. Revisión de sólo lectura; la transcribe el orquestador.

**Veredicto: PASS.** Nada bloquea. Hay una media que conviene cerrar antes de que D-252 construya sobre los
caminos de relleno.

| Sev. | Dónde | Problema | Arreglo |
|---|---|---|---|
| Media | `artwork_backfill.py:348-352` | Un `DatabaseUnavailableError` en `lookup` o `fill_if_null` cae en `except Exception` y asienta la clave. En el carril del barrido eso la pierde hasta el siguiente reinicio, porque el cursor ya pasó | `except DatabaseUnavailableError` antes: dejar la clave en cabeza y devolver 2 s, con su prueba |
| Baja | `test_artwork_backfill.py` | El extremo a extremo no distingue M1, y la rama `musicbrainz_lookup` del filtro de artistas no tiene ninguna fila de prueba | Añadir un artista sólo con referencia de MB y canal resuelto, y el caso negativo |
| Baja | `artwork_backfill.py:111-124` | Tercera copia escrita a mano de la regla del canal | Cubierta por la prueba anterior; derivarla de `browse_ids_of_artists` si la regla cambia |
| Baja | `artwork_backfill.py:158-166` | Una clave promovida desde el barrido puede salir expulsada del carril servido por capacidad: la cobertura del barrido es «mejor esfuerzo» | Anotarlo en la spec |
| Baja | `run_once` | Con la base caída, un aviso cada 2 s | Opcional: acotar el aviso |
| Baja (producto) | F10 y la pasada de álbumes | Si la grabación es un vídeo, el álbum se queda con una miniatura de vídeo; una recopilación toma la carátula de la primera pista que se rellene | Decisión de producto; anotarlo junto a §1.5 |
| Info | `artwork_backfill.py:316` | `if ids: return` devuelve aunque no se encolara nada: se pierde un tic | Basar la condición en lo encolado |
| Info | `artwork_backfill.py:125-132` | `browse_id IS NOT NULL` no tiene efecto (0029 lo declara NOT NULL) | — |

**Comprobado:**
- **Spec:** §1.1–§1.4 y L2/L3/M1 se cumplen.
- **Bucle:** no hay espera activa; el camino que devuelve 0 está acotado y cada llamada al proveedor va seguida
  de 2 s.
- **Fallos:** ninguno mata el bucle, y `CancelledError` no se traga.
- **Concurrencia:** limpia frente al janitor y al fetcher, que nunca borran.
- **SQL:** `DISTINCT ON` determinista y paginación por clave estable sobre uuid.
- **Permisos:** probados con `melora_app`.
- **Volumen:** el mismo ritmo de llamadas al proveedor.
