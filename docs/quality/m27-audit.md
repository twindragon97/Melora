# M27 · Auditoría de seguridad final (implementación)

Sobre `git diff 1856cdf..HEAD`, hecha el 2026-10-26, de sólo lectura. La auditoría de diseño previa está en
`docs/quality/m27-design-audit.md`.

**Veredicto: PASS con condiciones.** No hay hallazgos críticos, altos ni medios. Hay una baja confirmada
contra la condición M2 y unas cuantas notas informativas.

## Confirmada

**L-1 (baja): la lista de permitidas del anti-SSRF acepta `fec0::/10`.** Incumple en parte M2.
- **Dónde:** `media/image_fetch.py:82-111`. `is_allowed_address` se fía de `ipaddress.is_global`, y CPython,
  tanto en 3.12 (la imagen) como en 3.14 (el venv), no considera `fec0::` como no global.
- **Cuánto cuesta explotarlo:** requiere que el DNS de un host de Google permitido devuelva `fec0::`, es
  decir, un resolutor comprometido o interno.
- **Arreglo:** denegar explícitamente `fec0::/10` y añadir `fec0::1` a las unitarias de S3.
- El resto de casos de M2 se rechaza correctamente.

## Condiciones del diseño, comprobadas con fichero:línea

| Condición | Estado | Detalle |
|---|---|---|
| M1 | Cumplida | `identity`, otro `Content-Encoding` rechazado, `Content-Length` excesivo rechazado, bytes decodificados (`image_fetch.py:133, 224-246`) |
| M2 | Parcial | Ver L-1. Todas las direcciones comprobadas, conexión a una que pasó, sin IP literal ni `userinfo`, un solo parser, redirecciones revalidadas |
| L4 | Cumplida | `verify` intacto, `trust_env=False`, corchetes IPv6, `Host` y `sni_hostname` |
| M4 | Cumplida dentro de DA-7 | `formats=` con tres formatos, cabecera antes de `load()`, aviso de bomba como error, animadas fuera, derivados sin EXIF, todo en `ImageCpu`, Pillow fijado |
| M3 | Parcial | Ver la decisión de abajo. La ingesta comprueba presupuesto y espacio mínimo; los derivados sólo el espacio mínimo |
| M5 | Cumplida | Colas y registros acotados: miniaturas, espera, relleno, interés por sesión e ids del oyente |
| M6 | Cumplida | Espera máxima a `image_cpu` y luego `404 pending`; *fetch-through* con *lease* y cupo; sin cancelar por los que esperan |
| L1 | Cumplida | Desconocido = `pending` firmado. Un `unavailable` conocido sigue siendo distinguible: informativo, aceptado |
| L2 | Cumplida | Límites por sesión y por usuario antes de cualquier lectura |
| L3 | Riesgo aceptado | Nada de `fetched_at`, `persistence` ni `last_accessed_at` en el cable |
| L5 | Cumplida | `.tmp` en el mismo sistema de ficheros con `O_EXCL`/`O_NOFOLLOW`, barrido, extensión detectada, hash validado al construir y al leer, alias superviviente no seguido |
| Aud-C7 | Cumplida | Sesión viva en cada petición con ticket, sin `playback.use` |
| Aud-C8 | Cumplida | `res` incondicional y primero; `"*"` sólo por el recurso de la ruta; perfil e id validados (404) antes del ticket |

**S6b:** la rama de audio exige `playback.use` dentro del manejador (`media_tickets.py:258`), con pruebas
unitarias que lo fijan. Nota: como la ruta declara sólo sesión, la prueba de arquitectura ya no vigila esa
comprobación; sólo la vigilan esas unitarias.

**S7–S11, S-bf, la limpieza, los logs y el cliente: cumplidos.**
- El original no se sirve nunca.
- Se firma por petición, sesión o stream.
- El id crudo del jsonb no sale.
- Ningún `artwork_id` viene del cliente.
- NOTIFY sólo con un UUID canónico y siempre relectura.
- Entrega sólo a la sesión interesada.
- Escrituras sólo donde hay NULL.
- Ficheros borrados después del COMMIT.
- El ticket va tapado en los logs.
- El retraso de prueba sólo funciona en desarrollo.
- `resolveArtworkUrl` no manda el Bearer a otro host.
- El 401 de carátula no dispara el refresco de sesión.
- La caché no guarda URL ni ticket.
- La exención de ADR-0017 se limita a un fichero.

## Informativas (no bloquean)

- **Sin tiempo total por descarga** (`image_fetch.py:148-150`): un servidor que gotee podría retener un hueco.
  Arreglo: un plazo total en `fetch`.
- **Carrera entre la ingesta y la limpieza** (integridad, no seguridad): `publish_temp_file` descarta el
  temporal si el destino ya existe. Si la limpieza borra ese fichero tras su comprobación, una fila puede
  quedar `available` sin fichero y contestar `pending` indefinidamente.
- Con Bearer, `max-age=86400` y `private`.
- El venv de desarrollo usa Python 3.14 y la imagen 3.12: las pruebas de S3 deberían correr también en la
  versión de producción.

## Remedios

1. **Denegar `fec0::/10`**, con su prueba. Obligatorio.
2. **M3 de los derivados:** decidir entre `STORAGE_FACTOR = 2` como margen o comprobar el presupuesto en
   `derivatives.py:_store`.
3. **Plazo total en `ImageFetcher.fetch`.** Opcional.
