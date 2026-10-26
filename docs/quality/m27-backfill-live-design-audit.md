# M27 · Auditoría de diseño de D-251/D-252 (`m27-backfill-live.md`)

Auditoría de sólo lectura, del 2026-10-26. La transcribe el orquestador.

**Veredicto: PASS con condiciones.** Hay que escribir C1–C3 en la especificación. **Se rechaza `uuid5`:
hay que usar HMAC.**

## Hallazgos

| # | Sev. | Hallazgo | Condición |
|---|---|---|---|
| F1 | **Media** | **Un V `uuid5` da una señal en vivo de lo que hacen otros usuarios.** Los ids del catálogo son compartidos y el espacio de nombres está en el código fuente. `POST /media/tickets` registra interés en cualquier id. B puede calcular el V de 2000 entidades y recibir `artwork.changed` cuando **otro** usuario abre una de ellas, porque el carril de servidas la rellena en segundos. Reabre el canal que `media/artwork_store.py:120-121` ya rechazó (R-M2) y choca con `.claude/rules/server.md` | **C1:** `V = HMAC-SHA256(K, "<kind>:<entity_id>")`, truncado a 128 bits con versión y variante UUID **no v4** (p. ej. v8). K tiene que ser un secreto **persistente** del servidor: propio, o derivado con etiqueta fija del material de claves existente; nunca en el repo ni generado en cada arranque. Una sola función de derivación. Así una sesión sólo tiene un V si se lo han servido |
| F2 | Baja | Cada `404 pending` de la ruta de bytes gasta cupo (`media_artwork.py:90-115`) | **C2:** criterio de aceptación con prueba. Con H1 de la revisión (V sin `url`) el cliente no lo pide, y la prueba lo fija |
| F3 | Baja | El reparto a los alias (§2.4) no tiene tope de salida | **C3:** acotar la expansión con un `LIMIT` o el mismo tope que `MAX_PENDING_ARTWORK_IDS` y trocear; mejor aún, expandir sólo a los alias con interés registrado |

## Comprobado sin hallazgo

- **Filas privadas por usuario:** no filtran. Sus ids son `uuid4` y no salen en las respuestas.
  **Obligatorio:** derivar V de la clave primaria de la fila, **nunca de `browse_id`**, que es compartido.
  Hay que corregir §2.5, donde dice que V sale de ids que ya están en la respuesta.
- **Entrega en el reparto:** el hub cruza `{requested_id, artwork_id}` con el interés propio de cada sesión.
  No delata cuántos alias hay.
- **Ruta de bytes por el alias:** no se salta ninguna autorización. Sólo está el ticket ligado a la sesión.
- **Barrido y colas:** un único ritmo global de llamadas al proveedor. Un usuario sólo consigue alargar el
  barrido, no multiplicar el tráfico saliente. No hay URL nueva controlada por el usuario.
- **Alias sin `artwork_source`:** son inertes para el fetcher, el janitor y el colapso. La carrera de
  `FOR SHARE` + `COALESCE` es correcta.

## Hipótesis (no bloquean)

- `ON CONFLICT DO NOTHING` deja un `V → R1` obsoleto si la entidad se rellena después con R2. Es una imagen
  vieja, no un problema de seguridad; anotarlo en §2.6.
- Una ráfaga de NOTIFY en la pasada de álbumes: lo que pasa del tope se recupera con la renovación.
- El TTL del interés frente al freno: es H2 de la revisión.
