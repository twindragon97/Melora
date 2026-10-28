# Una sola lista de álbumes guardados en la Biblioteca (D-265, D-268)

Estado: **implementado** (`344def8..d49f926`), plan aprobado por el owner el 2026-10-28; revisión, re-revisión y auditoría en PASS; 0041 aplicada en el servidor del owner. Pendiente de su prueba. Base: el inventario de usos de `saved_external_album` (en esta sesión) y la
corrección de álbumes guardados (`saved-album-import.md`).

## Qué cambia

- La Biblioteca pide **sólo** `GET /me/library/albums`; las copias ya llevan `browse_id` y abren la página única.
- Se retiran `GET /me/library/external-albums`, la tabla `saved_external_album` y todo lo que la lee: el estado de
  guardado heredado de la página de álbum, la carátula heredada de Recently played, el mantenimiento de carátulas
  (backfill, janitor, tipo virtual `SAVED_EXTERNAL_ALBUM`), el campo `saved_external_albums` del resumen, la
  absorción de la fila heredada al guardar, y la conversión de arranque (ya no queda nada que convertir).
- Se quedan `PUT`/`DELETE /me/library/external-albums?browse_id=` (guardar/quitar un álbum de YouTube Music).
- **Migración 0041:** comprueba que la tabla esté vacía y, si no, falla con un mensaje claro sin borrar nada; si está
  vacía, la borra. El downgrade la recrea con su forma de 0039/0040 (columnas, CHECK, índice, FK de carátula, permisos).
- **Cliente:** quitar un álbum desde su página lo quita de la Biblioteca al momento.

## Piezas (una por encargo)

| # | lado | qué | depende de |
|---|---|---|---|
| L-S1 | servidor | quitar la conversión de arranque y todo lector de la tabla en rutas y servicios (lista GET, DELETE heredado, `_save_keeping_legacy_date`, OR heredado de `_album_user_state`, Recently played, resumen) + unitarias | — |
| L-S2 | servidor | quitar el mantenimiento de carátulas de la tabla (backfill, janitor, tipo virtual) y el registro de tablas por usuario + unitarias | L-S1 |
| L-S3 | servidor | migración 0041 (para si no está vacía) + `test_migrations` + listas `TRUNCATE` de las pruebas + batería completa | L-S2 |
| L-T | prueba | integración que usaba la tabla (conversión, s4b, t5, backfill, resumen, escuchas) | L-S3 |
| L-C1 | cliente | la Biblioteca pide una sola lista; fuera el controlador, el modelo y la tarjeta de la lista antigua; total de guardados | — |
| L-C2 | cliente | quitar desde la página lo quita de la Biblioteca al momento | L-C1 |

Servidor en secuencia; cliente en secuencia; cliente y servidor pueden solaparse. **Entrega:** código y 0041 juntos
(el mantenimiento de carátulas falla si la tabla desaparece antes que su código); reconstruir con las dos `-f` sólo
con el cliente nuevo listo. Antes del paquete: revisión y auditoría del diff.

## Prueba del owner

1. Biblioteca (móvil y escritorio): aparecen tus álbumes guardados; en el registro, al volver a la Biblioteca, una
   sola petición de lista.
2. Guarda un álbum nuevo: aparece en la Biblioteca. Quítalo desde su página: desaparece de la Biblioteca al momento.
3. Lo del paquete anterior sigue igual.
