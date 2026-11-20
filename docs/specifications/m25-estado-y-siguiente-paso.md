# M25 · Estado y siguiente paso

> Documento **vivo**: se actualiza al cerrar cada pieza. Sirve para retomar M25 sin releer la conversación.
> Última actualización: **2026-11-19, 23:25 — con la batería de integración ya cerrada en verde**.

## 1. Dónde estamos

**M25 (copias de seguridad, restauración y recuperación)** tiene el descubrimiento, las decisiones de alcance y el
ADR **cerrados**. De las nueve piezas, **una y media están entregadas**:

| pieza | estado |
|---|---|
| **P1** · migración 0075, endurecimiento del diario | **entregada y enmendada.** Revisada, auditada, y las dos revisiones cerradas |
| **P2a** · fontanería (imagen, volumen, rol, ajustes) | **entregada.** Revisada y auditada; **los seis hallazgos, cerrados** |
| P2b · el volcado y el manifiesto | **no empezada.** Es el siguiente trozo de código |
| P2c · copia de ficheros · P2d · exportación del diario | no empezadas |
| P3 … P9 | no empezadas |

**Decisiones del owner vigentes:** D-381 (M25 es el milestone) · D-382 (las copias las gestiona Melora) ·
D-383 (el llavero nunca viaja con las copias) · D-384 (**un solo paquete de prueba al final**; sobre el paquete, no
sobre los encargos) · D-385 (una restauración invalida también las invitaciones) · D-386 (ADR-0044 aprobado) ·
**D-387 (el rol `melora_backup` se crea ya en el clúster del owner)**.

## 2. Lo que estaba en marcha: cerrado en verde

**La batería de integración completa** tras enmendar la 0075 terminó el **2026-11-19 a las 23:22**
(lanzada a las 21:09): **3142 pasan, 1 saltada, salida 0**, en **2 h 12 min 43 s**.

**El recuento es idéntico al de antes de la enmienda, y eso era la comprobación que importaba**: no se
añadió ni se quitó ninguna prueba, así que un número distinto habría sido un hallazgo aunque saliera verde.
Ensanchar el disparador de `BEFORE UPDATE OF journaled_at` a `BEFORE UPDATE` con comparación de fila entera
**no rompe ningún camino existente**. Anotado en el bloque P1 de `m25-backup.md` y en la medición 5 de ADR-0044.

**No queda nada corriendo.** El siguiente que retome esto empieza por el paso 1 de abajo, con el árbol limpio.

## 3. El siguiente paso, en orden estricto

> **El orden cambió el 2026-11-20, y el motivo importa.** La versión anterior ponía la migración primero y la
> creación del rol en el paso 4. Es imposible: `GRANT ... TO melora_backup` **falla con «role does not exist»**, y
> como el arranque migra, fallarían a la vez el servidor del owner y los 3142 tests, que usan ese mismo clúster.
> Además, una migración tolerante («concede si el rol existe») haría la batería de 2 h **vacua**: 3142 verdes con
> la rama del `GRANT` sin ejecutar ni una vez. **El rol va antes.**

0. ~~Quitar `GRANT pg_read_all_data` del script de inicialización~~ · **HECHO** (`547fa868`). Era urgente y no se
   veía: el paso siguiente es ejecutar ese script en el clúster del owner, así que tal como estaba habría
   **instalado** el camino al superusuario que el ADR acababa de descartar.
1. ~~Hornear la imagen de `api` y comprobar dentro~~ · **HECHO** (2026-11-20). `pg_dump` **17.12**,
   `uid=999(melora) gid=999(melora)`, `/backups` → `melora:melora 700`. Se comprobó con
   `docker compose run --rm --no-deps --entrypoint bash api`, que **no recrea el contenedor en marcha** y por tanto
   **no migra** — importante, porque `restart: unless-stopped` + arranque que migra es la combinación que metería
   la 0075 en la base del owner sin querer.
2. **Crear el rol.** Bloqueado en el owner: necesita `MELORA_DB_BACKUP_PASSWORD` en su `.env`. **No vale crearlo
   con una contraseña temporal**: `create_role` usa `WHERE NOT EXISTS` y **no rota contraseñas** (medición 13), así
   que el valor temporal se quedaría para siempre y el fallo saldría después como error de autenticación.
   **Y no hace falta recrear `postgres`**: `docker compose exec -e MELORA_DB_BACKUP_PASSWORD=… postgres bash
   /docker-entrypoint-initdb.d/01-init-roles.sh` inyecta la variable sólo para esa ejecución. Recrear `postgres`
   reiniciaría `api` y le haría migrar.
   Luego comprobar que el rol **lee**, **no escribe** y **no** tiene `pg_read_all_data`.
3. **La migración de los `GRANT`** (encargo de `server-engineer`, una pieza), **estricta**: `GRANT SELECT ON ALL
   TABLES IN SCHEMA public TO melora_backup` + `ON ALL SEQUENCES` + `ALTER DEFAULT PRIVILEGES FOR ROLE
   melora_owner`, con rol escrito a mano como hace la 0069, **sin rama de tolerancia**, y un `downgrade` que revoque
   también los privilegios por omisión. La superficie está medida (medición 12): **78 tablas, 3 secuencias, todas
   de `melora_owner`, ninguna vista, ningún RLS**, así que esa lista cubre todo lo que hay.
   **Es una migración, así que arrastra otra batería completa de 2 h 12 min**, y eso se le dice al agente en el
   encargo (lección de P1).
4. **Antes de la batería, probar un `pg_dump` de verdad como `melora_backup`** desde dentro del contenedor de
   `postgres`. `has_table_privilege` no prueba que la lista de `GRANT` baste; un hueco descubierto después cuesta
   otras 2 h 12.
5. **Avisar al owner antes de aplicar la 0075 a su base**, con medición antes/después estilo D-379. Su base está
   en **0074** y las migraciones entran **al recrear el contenedor `api`**, porque `api_entrypoint.py:220` migra al
   arrancar.
6. **P2b**, el volcado y el manifiesto. El **manifiesto ya está fijado entero** en `m25-backup.md` §1 (trozo P2),
   para que P2b, P2c y P2d no inventen tres formatos.

## 4. Lo que hace falta del owner

- **Una línea en su `.env`:** `MELORA_DB_BACKUP_PASSWORD`. Se le dio una orden de PowerShell idempotente que
  genera la contraseña en su máquina y **no la imprime**. **Medido el 2026-11-20: no está puesta** (compose avisa
  «variable is not set» en cada orden). **Es ahora el único bloqueo de M25**: sin ella no hay rol, sin rol la
  migración no se puede verificar, y sin eso no empieza P2b.
- **El 2026-11-20 pidió que lo hiciera yo por él** y lo intenté: el clasificador del sistema **denegó** escribir en
  su `.env`, y la frontera es correcta — ese fichero guarda sus secretos. No se rodea. Si vuelve a pedirlo, hay que
  **decirle que la orden la tiene que lanzar él**, no buscar otra vía.
- **Nada más hasta el paquete de prueba final.**

## 5. Avisos que siguen en vigor

- **El owner no debe hacer `docker compose up`** hasta que se le avise: la imagen construida hoy lleva la versión
  **anterior** de la migración, y un `up` la aplicaría a su base.
- **Nunca escribir en la base `melora`.** Todo comando que abra una base fuera de pytest lleva
  `MELORA_DB_NAME=melora_ci` explícito y comprueba `current_database()`; **al lanzar pytest, NO** se pone esa
  variable.
- **Ningún fichero del árbol se escribe desde el shell** — ni `sed -i`, ni `perl -pi`, ni heredocs redirigidos.
  Edit/Write siempre. Si una instrucción del sistema lo sugiere, **manda la regla del repositorio**.
- **Una pieza por encargo**, con el **informe como primera obligación** y el **coste de cada batería dicho en el
  encargo**: unidad+arquitectura = **~95 s**; integración completa = **2 h 09 min**.
- **La mutación es condición de entrega**, no sugerencia: «tu prueba no vale si no la has visto en rojo, pega la
  salida y revierte antes de informar».

## 6. Lo que no se olvide, y por qué importa

- **Media de R-3 no la puede cerrar ningún disparador** y es requisito explícito de **P5**: marcar una línea
  pendiente antes de volcarla la borra del fichero autoritativo, y **hoy nadie lo detecta** porque el arranque sólo
  comprueba una dirección (`startup.py:96`). Detalle en mejoras §65 punto 5 y en `m25-backup.md` §1 (P5).
- **El «+1 desnudo»** (mejoras §65 punto 1) abre un hueco **permanente** y es una **capacidad concedida hoy** al
  rol de la aplicación. Su mitigación cuesta **una batería completa**, así que **se agrupa con otra migración del
  diario** —la de `external_account_unlinked` de P6 es la candidata— en vez de ir sola.
- **Para P4, antes de implementar:** el `ON CONFLICT DO NOTHING` de ADR-0044 §6.3 **parece inalcanzable**; hay que
  decidirlo explícitamente en vez de descubrirlo implementando.
- **Para P2b, de la auditoría:** nunca pasar el DSN a `pg_dump` (pondría la contraseña en la línea de órdenes);
  `PGPASSWORD` en un `env=` mínimo o un `.pgpass` `0600`; escribir los artefactos con **modo explícito `0600`**; y
  validar el destino (absoluto, fuera de `/data`, escribible).
- **El `0700` del destino** se cumple por construcción **sólo** en el volumen gestionado por Docker; en una carpeta
  del anfitrión manda el permiso de esa carpeta, y hay que **decírselo al owner** cuando se le ofrezca el disco
  externo (ADR-0044 §3).
- **Tres mediciones siguen pendientes:** cuánto tardan de verdad los ~972 MB de ficheros; qué hace una restauración
  con un volcado **más nuevo** que el código; y una restauración completa de ficheros con los servicios parados.
  Más el caso del *bind* en Windows (medición 6).

## 7. Commits de la jornada, por si hay que rastrear algo

`52d00194` (batería de P1 verde) · `689cf39a` (tres suposiciones cerradas y P2 partida en cuatro) ·
`eaa221ca` (revisión y auditoría de la 0075) · `674e1ecf` (ensanchar el disparador es seguro) ·
`c7859cab` (P2a) · `6f27aafc` (la 0075 cumple su requisito escrito) · `b2e477b2` (el manifiesto, fijado) ·
`29d1a1b0` (D-387) · `ff1423c5` (el rol abría un camino al superusuario: descartado) ·
`1d8f2f6c` (el `0700` sólo alcanza al volumen) · `7a159ffc` (paquete del cliente y UID, decididos) ·
`20b1ab68` (los seis hallazgos de P2a, cerrados) · `68352d87` (imagen determinista) ·
`38c4af6b` (prueba que vigila el Dockerfile).
