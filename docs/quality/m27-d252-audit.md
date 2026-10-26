# M27 · Auditoría de la implementación de D-252

`git diff 4dc16422..HEAD -- MeloraServer` (195ed120..639987f3), 2026-10-26. Auditoría de sólo lectura,
transcrita por el orquestador.

**Veredicto: PASS.** No hay vulnerabilidades confirmadas. C1, C2, C3 y la regla de `browse_id` se cumplen en
el código.

## Condiciones

- **C1. Origen de K.** K sale de material de claves que ya existía, en su versión activa
  (`artwork_virtual.py:56-58`, `keyring.py:183-211`). Se recalcula en cada llamada y no se guarda ni se
  registra. Hay una única función de derivación. V sale de la clave primaria de la fila en todos los
  caminos (`artwork_refs.py:308-349`, `external_library.py:261,402`, `artwork_backfill.py:284-295`).
- **C1. Quién puede tener V.** Un cliente sólo tiene un V si se lo han servido. El V de una fila externa es
  distinto para cada usuario.
- **C2.** Ningún V no `available` lleva URL ni ticket, en ningún camino: listas (`track_row.py:524-531`),
  `artwork.changed` (`download_artwork.py:90`) y renovación (`media_tickets.py:248-249`). No hay ningún otro
  sitio que acuñe tickets.
- **C3.** El abanico va troceado, con tope y sólo hacia alias con interés (`listener.py:307-337`). La entrega
  es por sesión (`hub.py:551-564`): B nunca ve el V de A.
- **R-M2.** Queda cerrado con HMAC: registrar ids v8 al azar no coincide con nada.
- **Filas alias.** Sólo las crea el servidor dentro de la transacción del relleno, una por entidad y versión
  de clave, y siempre apuntan al superviviente. La ruta de bytes rechaza un segundo salto
  (`media_artwork.py:143-146`).
- **Registros.** Sólo se registra el tipo de excepción (`listener.py:330`).

## Observaciones (no bloquean)

| # | Sev. | Hallazgo | Remedio |
|---|---|---|---|
| O1 | Baja | Guardar y quitar un álbum externo varias veces crea un alias permanente por cada clave primaria que acaba rellenada. Lo frena el ritmo del proveedor | Aceptarlo y documentarlo, o recolectar alias huérfanos |
| O2 | Baja | `_SELECT_ALIASES_SQL` aplica un `LIMIT` sin `ORDER BY` y filtra por interés después. Una R con muchos alias podría dejar fuera el V con interés; se arregla al renovar | Filtrar por interés antes del `LIMIT`, o dejar anotado el tope |
| O3 | Info | Tras rotar la clave, un V servido antes de la rotación no se aliasa | Documentarlo en la spec |
| O4 | Info | Queda la misma señal temporal residual que con una R `pending` real, ya aceptada | — |

**Efecto lateral, no de seguridad:** los V cuentan como candidatos en `ArtworkWait._candidates`
(`artwork_wait.py:101-110`) y ocupan huecos sin tener fuente. Pueden dejar fuera de la espera acotada a
pendientes reales.
