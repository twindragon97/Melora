# M25 · Estado y siguiente paso

> Documento **vivo**: se actualiza al cerrar cada pieza. Sirve para retomar M25 sin releer la conversación.
> Última actualización: **2026-11-19, final de la jornada**.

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

## 2. Lo que está en marcha ahora mismo

**La batería de integración completa**, lanzada tras enmendar la 0075. La exige
`.claude/rules/server.md` para toda pieza con migración, y cuesta **2 h 09 min**.

- Salida: `<scratchpad de la sesión>/p1b_integracion.txt` (la ruta completa está en la conversación del
  2026-11-19; el scratchpad es efímero y puede haberse limpiado).
- **Resultado esperado: 3142 pasan, 1 saltada, salida 0.** No se añadió ni se quitó ninguna prueba de
  integración respecto a la ejecución anterior, así que **un recuento distinto es un hallazgo aunque salga verde**.
- **Si la salida ya no existe, se vuelve a lanzar**: `./.venv/Scripts/python.exe -m pytest tests/integration -q`
  desde `MeloraServer/`, **sin** `MELORA_DB_NAME` (pytest la pone él).

## 3. El siguiente paso, en orden estricto

1. **Leer el resultado de la batería** y anotarlo en el bloque de estado de P1 en `m25-backup.md` y en la
   medición 5 de ADR-0044. Si hay rojas, triar contra la 0075 **antes** de seguir.
2. **La migración de los `GRANT`** (encargo de `server-engineer`, una pieza). Sustituye `pg_read_all_data` por
   `GRANT SELECT ON ALL TABLES IN SCHEMA public TO melora_backup` + `GRANT SELECT ON ALL SEQUENCES` +
   `ALTER DEFAULT PRIVILEGES FOR ROLE melora_owner GRANT SELECT ON TABLES/SEQUENCES TO melora_backup`, y **quita
   el `GRANT pg_read_all_data` del script de inicialización**. Razón completa en ADR-0044 §1 y en mejoras §66.
   **Es una migración, así que arrastra otra batería completa de 2 h 09 min**, y eso se le dice al agente en el
   encargo (lección de P1).
3. **Hornear la imagen de `api`** (`docker compose build api`) y **comprobar dentro**: `pg_dump --version` (debe
   ser 17.x), `id` (debe decir `uid=999(melora)`), y `stat -c "%U:%G %a" /backups` (debe decir `melora:melora 700`).
4. **Avisar al owner antes de aplicar la 0075 a su base**, con medición antes/después estilo D-379. Su base está
   en **0074** y la migración entra **al recrear el contenedor `api`**, porque `api_entrypoint.py:220` migra al
   arrancar.
5. **Crear el rol**: `docker compose up -d postgres` **primero** —`exec` usa el entorno fijado al crear el
   contenedor, así que añadir la variable al `.env` no basta— y después
   `docker compose exec postgres bash /docker-entrypoint-initdb.d/01-init-roles.sh`, que es idempotente.
   Luego comprobar que el rol **lee** y **no escribe**.
6. **P2b**, el volcado y el manifiesto. El **manifiesto ya está fijado entero** en `m25-backup.md` §1 (trozo P2),
   para que P2b, P2c y P2d no inventen tres formatos.

## 4. Lo que hace falta del owner

- **Una línea en su `.env`:** `MELORA_DB_BACKUP_PASSWORD`. Se le dio una orden de PowerShell idempotente que
  genera la contraseña en su máquina y **no la imprime**; no sé si la ejecutó. **Sin esa línea el paso 5 no se
  puede dar**, pero los pasos 1 a 4 sí.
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
