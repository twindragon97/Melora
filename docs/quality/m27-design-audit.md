# M27 · Auditoría de seguridad del diseño

Sobre `docs/specifications/m27-artwork.md` (5d55b2e), antes de implementar. Auditoría de sólo lectura,
2026-10-25.

**Veredicto: PASS con condiciones.** Ninguna bloquea el diseño, y la base es sólida:
- **SSRF:** la URL viene sólo del proveedor, hay lista de hosts exacta, se conecta a la IP validada,
  las redirecciones se revalidan a mano y se usa `trust_env=False`.
- **Tickets:** atados a usuario, sesión y `artwork_id`.
- El original no se sirve nunca.
- `artwork.changed` va por sesión.
- Las rutas de disco se derivan del hash.

Las condiciones de abajo entran como criterios de aceptación de las piezas. Las severidades son de
diseño: no hay código aún.

## Comprobado en el código

- **`media/ticket.py`:** `res` va firmado y `verify_media_ticket` comprueba el recurso (l. 200) antes que
  el perfil (l. 204). Un ticket de carátula en la ruta de audio, o al revés, se rechaza con
  `RESOURCE_KIND_MISMATCH` sea cual sea el `prf`. **DA-1 no permite reutilizar un ticket entre recursos**,
  siempre que se cumpla C8.
- **`media/session_liveness.py`:** existe y devuelve `SESSION_NOT_ALIVE`. Revoca al cerrar sesión sólo si
  se llama (C7).
- **`media_audio.py:53`:** usa `max-age` fijo, igual al TTL del audio. La carátula (§1.7) usa los segundos
  que le quedan al ticket. Correcto.

## Medias

**M1. El tope de bytes se puede saltar con `Content-Encoding` (§1.3, S3).** httpx descomprime gzip/br
solo, y si el tope de 64 KiB / 2 MiB cuenta bytes de red, la memoria no queda acotada.
- Pedir `Accept-Encoding: identity` y rechazar cualquier otra codificación.
- Contar los bytes ya decodificados (`iter_bytes`).
- Rechazar pronto si `Content-Length` supera el tope.
- Prueba con bomba gzip en las unitarias de S3.

**M2. La lista de IPs bloqueadas está incompleta, sobre todo en IPv6 (§1.3, S3).** Faltan:
- IPv4 mapeada `::ffff:0:0/96`;
- IPv4 compatible `::/96`;
- NAT64 `64:ff9b::/96` y `64:ff9b:1::/48`;
- 6to4 `2002::/16`;
- Teredo `2001::/32`;
- `fec0::/10`, `100::/64` y `2001:db8::/32`;
- `0.0.0.0/8`, `192.0.0.0/24`, `198.18.0.0/15`, TEST-NET, `240.0.0.0/4` y `255.255.255.255`.

Remedio:
- Permitir en vez de prohibir: aceptar sólo `ipaddress.ip_address(x).is_global`, desenvolviendo antes
  `ipv4_mapped`, `sixtofour` y `teredo` y comprobando también la IPv4 embebida.
- Rechazar si falla **cualquiera** de las direcciones de `getaddrinfo`, y conectar sólo a una que haya
  pasado.
- Rechazar IP literales y `userinfo` en la URL.
- Usar un solo parser (`httpx.URL`) en el normalizador y en el descargador.
- Pruebas con `::ffff:127.0.0.1`, `64:ff9b::a9fe:a9fe` y `2002:7f00:1::`.

**M3. El presupuesto de disco sólo se aplica cada hora (§1.11, S5a/S12).** Toda fila que aparece en una
búsqueda pasa a `pending` y se descarga. Un usuario autenticado haciendo muchas búsquedas distintas podría
escribir GB por hora antes del janitor. La cuenta: 4 huecos, hasta 20 req/s, y hasta 2 MiB por original
más 5 derivados.
- Comprobar el presupuesto **antes** de publicar en S5a y en los derivados de S7: negarse, o desalojar por
  LRU en el momento.
- Mínimo duro de espacio libre en el volumen.
- Opcional: bajar la portada sólo de filas accedidas hace poco (`last_accessed_at`).
- Las persistentes no entran en el LRU: hace falta una métrica o una alerta.

**M4. Imágenes no confiables decodificadas dentro del proceso de la API (§1.4/§1.5/§1.7,
S4a/S4b/S5a/S7).** Ese proceso tiene las credenciales de la base de datos y la clave HMAC de los tickets.
Un fallo de memoria en libwebp/libjpeg (precedente: CVE-2023-4863) comprometería la API. Que la fuente sea
la CDN de Google, que recodifica, lo hace menos probable, pero no lo elimina.

Mínimos:
- Toda operación de Pillow fuera del bucle de eventos y con concurrencia acotada, también la decodificación
  de la miniatura (S4b) y la de la portada y su hash (S5a).
- `Image.open(..., formats=["JPEG","PNG","WEBP"])`, para que no se carguen otros decodificadores.
- A2a fija una versión reciente de Pillow para la revisión de dependencias.
- Reconstruir la imagen Docker con cada parche de seguridad de libwebp/libjpeg.

Recomendado, y decidido en el ADR: decodificar en un `ProcessPool` o en el worker, con límite de memoria.
Si no se adopta, el riesgo queda escrito.

**M5. Trabajo en segundo plano y crecimiento de tablas sin tope (§1.9 DA-2, §1.5 S4b, S10).** Cada
respuesta puede dejar hasta 24 tareas esperando al `ImageHostLimiter`. El *single-flight* sólo deduplica
ids iguales.
- Cola global acotada de miniaturas pendientes que descarta la más antigua. No se pierde nada: el paso 2 la
  calcula después.
- Tope de tareas por sesión.
- Las filas `artwork` y `artwork_source` no se borran nunca (D-246). Documentar el crecimiento y confirmar
  qué lo acota: el límite de peticiones de la búsqueda externa, que existe o hay que añadir.

**M6. La cola de derivados de S7 no tiene tiempo máximo (§1.7).** Con 5 perfiles × N ids y 2 hilos por
proceso, las peticiones pueden esperar sin límite.
- Espera máxima al semáforo; después, `404 artwork.pending` con `Retry-After`, como el *fetch-through*.
- El *fetch-through* de 3 s pasa por `ImageHostLimiter` y por el *lease* de la fila
  (`fetch_claimed_until`), para que dos procesos no bajen la misma portada.

## Bajas

- **L1. Renovar tickets se contradice (§1.8, S6):**
  - dice «devuelve … por cada id que existe» y a la vez «un id desconocido recibe la misma respuesta»;
  - si se omiten los desconocidos, sirve para saber qué UUID existen.

  Fijar uno de los dos comportamientos.
- **L2. El límite es por sesión, no por usuario (§1.7, S7):** se multiplica abriendo sesiones. Añadir un
  agregado por usuario, o confirmar que el login ya limita la creación de sesiones.
- **L3. Canal lateral por el estado compartido (D-46/D-83):**
  - que una portada siga `available` sin accesos recientes sugiere que alguien la tiene referenciada;
  - que tenga `blurhash` ya en la primera vista, o lo que tarda el *fetch-through*, sugiere que otro la vio.

  Es inherente a un catálogo compartido y lo mitiga no exponer `persistence` ni `last_accessed_at`. Se
  anota como **riesgo aceptado** en §6. No añadir campos que lo afinen, como `fetched_at`.
- **L4. Conectar a la IP con `sni_hostname` (§0, §1.3):** el mecanismo es sólido. Condiciones:
  - `verify` nunca a `False`;
  - cabecera `Host` explícita;
  - IPv6 entre corchetes;
  - una prueba de que un SNI o un certificado erróneos fallan.

  Alternativa más limpia: un `AsyncNetworkBackend` de httpcore que resuelva y valide en `connect_tcp` y
  cubra solo también las redirecciones.
- **L5. Almacenamiento (S5a/S7):**
  - el temporal va en el mismo sistema de ficheros que el destino, con nombre aleatorio y `O_EXCL`;
  - barrido de temporales huérfanos al arrancar;
  - la extensión del original sale del formato detectado, nunca del `Content-Type` ni de la URL;
  - validar `content_hash` con `^[0-9a-f]{64}$` también al leerlo de la base de datos;
  - comprobar que el superviviente de `merged_into_id` no está a su vez fusionado.

## Condiciones de DA-1 y de sesión (explícitas en S6/S7)

- **C7.** La ruta de carátula con `?ticket=` comprueba que la sesión sigue viva en **cada** petición, sin
  exigir `playback.use`. Sin esto, un ticket de 24 h sobrevive al cierre de sesión. Si se cachea, TTL de
  segundos e invalidación al cerrar sesión.
- **C8.** La excepción `prf="*"` depende de `expected_resource == ARTWORK`, el de la ruta y no
  `claims.resource`:
  - la comprobación de `res` sigue siendo incondicional y va primero;
  - `mint_artwork_ticket` no recibe perfil;
  - ningún comparador compartido trata `"*"` como comodín;
  - el perfil pedido se valida contra el conjunto cerrado antes que el ticket.

## Sin hallazgo

- La URL nunca viene del cliente.
- Redirecciones: 3 como mucho, revalidadas.
- Sin cookies y con User-Agent fijo.
- `MAX_IMAGE_PIXELS = 4M`, con el aviso convertido en error.
- Dimensiones comprobadas por la cabecera antes de decodificar.
- Animadas rechazadas.
- Sin EXIF en los derivados.
- `max-age` como mucho lo que le queda al ticket.
- `ticket=` redactado en los logs.
- Registro de interés de `artwork.changed` por sesión, URL firmada por stream, sin fiarse del payload de
  NOTIFY.
- `ARTWORK_DEV_FETCH_DELAY_MS` sólo en desarrollo.

## Hipótesis abiertas

- Que la búsqueda externa tenga límite de peticiones; M3 y M5 dependen de ello.
- Cuántos procesos de API hay (S11a). Con más de uno, la tabla UNLOGGED de interés va por `session_id` y
  sólo la lee el stream de esa sesión.

## Piezas afectadas

| Pieza | Hallazgos |
|---|---|
| S3 | M1, M2, L4 |
| S4a | M4 |
| S4b | M4, M5 |
| S5a | M3, M4, L5 |
| S6 | L1, C8 |
| S7 | M3, M6, L2, L5, C7 |
| S10 | M5 |
| S11b | S11a |
| S12 | M3, L3 |
