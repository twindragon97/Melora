# ADR-0044: Copias de seguridad, restauración y recuperación (M25)

- Status: **Accepted (2026-11-19, D-386)**. El owner aprobó las tres cosas que le cambian el despliegue: el volumen
  nuevo `/backups` con los datos privados en claro, el cliente de PostgreSQL añadido a la imagen de `api` y el rol
  de base de datos nuevo de sólo lectura. Decisiones de producto que lo enmarcan y que **no** se reabren aquí:
  **D-381** (M25 es el siguiente), **D-382** (las copias las gestiona Melora), **D-383** (el llavero nunca viaja),
  **D-384** (se entrega de una vez), **D-385** (una restauración invalida también las invitaciones pendientes),
  **D-89** (se revocan todas las sesiones).
- Date: 2026-11-19
- Origen: `docs/specifications/m25-backup.md` (su §2 es la agenda de este ADR y su §2.1 los escenarios de aceptación),
  `docs/specifications/m25-backup-inventory.md`, `docs/research/m25-backup-research.md`.
- Enmienda: ADR-0004 §8 (ver «Lo que este ADR reporta a ADR-0004»; en particular **§8.4, que dice que la
  reconciliación corre con el rol `melora_app`**, y **§8.1 con D-253, que deja los avatares fuera de la copia**),
  ADR-0039 §6 (completa la tabla de reaplicación), y ADR-0003/ADR-0010 en lo tocante al componente periódico: la
  pasada nocturna **no** va en el *scheduler* del worker (clave 3) sino en `api`, con una clave propia.
  Lo que no se menciona sigue vigente.
- Marcas de este documento: **[DECISIÓN]** es firme; **[SUPOSICIÓN]** depende de una medición que todavía no está
  hecha y queda listada en «Validation / revisit trigger».

## Context

Lo que ya está decidido en ADR-0004 §6.1 y §8 (contenido de la copia, sitio del diario y del checkpoint, señales
S1-S5, secuencia de reconciliación, caminos de pérdida) **no se discute aquí**. Lo que falta, y es lo que este ADR
cierra, es el modelo operativo: qué proceso ejecuta la copia, con qué rol de base de datos, dónde cae el artefacto,
qué cuenta como copia buena, y cómo se reaplica un diario que hoy tiene nueve tipos cuando §8.4 se escribió para uno
de ellos.

Hechos medidos el 2026-11-19 que condicionan las decisiones (son datos, no suposiciones):

1. `pg_dump` **no está** en la imagen de `api`; sí en el servicio `postgres` (16.15, la misma versión del servidor).
2. `api` monta `media:/data/media:ro`, `artwork`, `cache`, `instance` (escritura) y `keyring` **en escritura**
   (`docker-compose.yml:283`; el encargo decía `keyring:ro`, y lo medido es `keyring:/keyring`, escribible, porque
   `api` escribe el checkpoint). El `worker` monta `media` con escritura, `cache`, `instance:ro`, `toolchain`,
   `keyring:ro` y **no monta `artwork`**. El *scheduler* periódico vive en el worker.
3. **No existe ningún montaje de destino para copias** en `docker-compose.yml`, y `docker-compose.dev.yml` sólo
   superpone el servicio `postgres` (puerto publicado y script de la base de pruebas). Ningún contenedor tiene el
   socket de Docker.
4. Orden de la preparación de `api`: `apply_migrations()` (L220) → relleno de digests (L229) → arranque del diario
   (L232) → bootstrap del Owner (L233).
5. `verify_journal_against_mirror` (`security_journal/startup.py:70`) **rechaza el arranque** si la cola del fichero
   va por delante del espejo, y `flush` falla por `_require_tail_matches_mirror` (`writer.py:403`) en el mismo caso.
   Hoy, por tanto, restaurar un volcado antiguo deja el servidor sin arrancar: es S2 fallando cerrada a propósito, y
   es la línea base contra la que se mide P4.
6. `JOURNAL_KINDS` tiene **nueve** tipos (`format.py:47`), no sólo borrados, e incluye `credential_changed`,
   `role_changed`, `permissions_changed`, `user_disabled`, `user_enabled` y `owner_transferred`.
7. El espejo guarda **todo lo que la línea necesita**: `generation, kind, subject_digest, digest_key_version,
   tombstone_id, payload, at` (`writer.py:156`), y la línea se reconstruye con `build_line` a partir de la fila más el
   `instance_id` de `security_journal_state` (`writer.py:413`). O sea que una línea del fichero es **recomputable
   byte a byte** desde el espejo, para **todos** los tipos.
8. **Privilegios reales de `melora_app` (medido leyendo las migraciones, incluidos los `REVOKE`):**
   - `security_journal_entry`: `SELECT, INSERT` y `UPDATE (journaled_at)` (0056:113-114). **Sigue vigente.**
   - `security_journal_state`: `UPDATE (journal_generation)` (0056:115), pero **0057:79 le revoca el `INSERT`**.
     Da igual: la fila es única y ya existe.
   - `user_tombstone`: 0007:467 le dio `SELECT, INSERT`, y **0009:146 le revoca el `INSERT`**. Hoy **no puede
     insertar tombstones**.
   - El borrado va por la función `SECURITY DEFINER` `delete_user_account` (0064), que **exige** una entrada
     `users.delete` de la propia transacción y, para un actor `system`, **exige además `session_user = melora_owner`**
     (0064:186-188).
   Consecuencia directa: **los pasos 3 y 5 de §8.4 no se pueden ejecutar como `melora_app`**, al contrario de lo que
   §8.4 dice. Esto decide el punto 6.
9. `melora_app` tampoco puede hacer un volcado completo: tiene permisos por columna (ADR-0004 §7.1) y la enmienda de
   §7 de 2026-11-13 dice que no puede ni leer `catalog_merge_moved_row`.
10. Tamaños: `pgdata` 212,9 MB (contiene `melora` **y** `melora_ci`), `media` 832,5 MB, `artwork` 139,4 MB,
    `instance` 28 KB, `keyring` 12 KB. Total propio de Melora ~1,26 GB.
11. El prototipo móvil (L1318-1327) dibuja copia nocturna, «Última copia» y «Back up now» con el texto «external
    disk». **No dibuja ninguna restauración**, y el prototipo de escritorio no menciona copias.
12. Claves de *advisory lock* en uso: 1 a 14 (`docs/specifications/advisory-lock-keys.md`). La siguiente libre es la
    **15**.
13. La ruta real del diario es **`/data/instance/journal.jsonl`**: `config.py:1312` fija `_INSTANCE_ROOT =
    /data/instance` y `security_journal_directory()` devuelve ese directorio, sin variable de entorno a propósito;
    el nombre del fichero es `JOURNAL_FILE_NAME = "journal.jsonl"` (`writer.py:51`). ADR-0039 §6 lo dice bien;
    ADR-0004 §8.2 dice `/data/instance/security-journal/journal.jsonl`, que **no existe**.
14. Los **avatares** viven en `<raíz de carátulas>/avatars/<file_key>` (`media/avatar_files.py:20,45`), son
    `UserPrivateState` (ADR-0039 §9) y **sus nombres no son `original.*`**, así que la regla de copia de §8.1/D-253
    (`/data/artwork/**/original.*`) **los deja fuera**.
15. El bootstrap del Owner (`identity/bootstrap.py:11-18`) busca un usuario con `role = 'owner' AND status =
    'active'` y, si no hay, **crea** uno con las variables `MELORA_OWNER_*`; **no promueve** una cuenta existente.
    Sin esas variables y sin Owner activo, lanza `ConfigurationError` (fallo cerrado).

## Options considered

Sólo las que discriminan; las descartadas van con su motivo en cada decisión.

| Dimensión | Opciones |
|---|---|
| Quién ejecuta el volcado | (a) cliente `pg_dump` 16 en la imagen de `api`; (b) ejecutarlo dentro del servicio `postgres`; (c) un servicio de copia propio |
| Rol del volcado | `melora_app`; `melora_owner`; un rol nuevo de sólo lectura |
| Destino | volumen con nombre; *bind* del anfitrión; subdirectorio de `/data` |
| Rol de la reconciliación | `melora_app` (lo que dice §8.4); **`melora_owner` en la fase de preparación**; una función `SECURITY DEFINER` nueva |
| Cierre frente a R-1 | excepción al disparador; rol exento; **cierre por reproducción generación a generación** |
| Validación de un diario importado | sólo cadena de hashes; cadena + espejo; cadena + espejo + **MAC de exportación en el manifiesto** |

## Decision

### 1. El volcado lo ejecuta `api`, con un rol nuevo de sólo lectura **[DECISIÓN]**

- **Proceso: `api`.** Es la única opción que satisface D-382 sin inventar un canal entre procesos: `api` atiende
  «Back up now», es el **escritor único** del diario (así que el vaciado previo a la exportación es una llamada en
  proceso, no un protocolo) y es el único contenedor que ve `artwork` (hecho 2). Se le añade a la imagen el cliente
  `postgresql-client` **16**, que coincide con el servidor (hecho 1); el volcado viaja por la red interna de compose.
  - *Descartada (b), ejecutarlo en el servicio `postgres`:* ningún contenedor tiene el socket de Docker (hecho 3), así
    que `api` no puede lanzar nada ahí. Sería un procedimiento para el operador en el anfitrión, que es justo lo que
    D-382 retira.

  > **Corrección del orquestador (medido el 2026-11-19, medición 11): el cliente es el 17, no el 16.** La imagen
  > base `python:3.12-slim` ya es Debian **trixie** (13.7), y ahí el paquete es `postgresql-client` **17+278**;
  > `postgresql-client-16` **no existe** en sus repositorios. Instalar el 16 exigiría añadir el repositorio PGDG a
  > la imagen expuesta a la red, lo que contradice que el `api` sea deliberadamente mínimo (ADR-0010 §3.1).
  > **No hace falta:** la regla de PostgreSQL es que `pg_dump` debe ser **igual o más nuevo** que el servidor, así
  > que 17 contra 16.15 es la dirección soportada y 16 contra 16.15 sólo lo sería por empate. Se instala el paquete
  > por defecto y la decisión pasa a ser **«cliente ≥ versión del servidor»**, no un número fijo que caduca cada
  > año. Se instala **sólo en la etapa `melora-api`**, nunca en `runtime-base`, para que el worker no lo reciba.

  > **Decisión complementaria del 2026-11-19, con la medición delante: se instala `postgresql-client-17`
  > explícito, y se ACEPTA lo que arrastra, dicho por su nombre.** La auditoría de P2a objetó —con razón en el
  > hecho— que el metapaquete no trae sólo `pg_dump`. **Medido** en un contenedor de usar y tirar
  > (`dpkg -L`): entran **20 binarios** (`psql`, `pg_dumpall`, `pg_basebackup`, `createdb`, `createuser`,
  > `dropdb`, `dropuser`, `reindexdb`, `vacuumdb`, `pgbench`…) **y un Perl completo** (`/usr/bin/perl`,
  > `perl-modules-5.40`), porque `postgresql-client-common` lo exige — así que **instalar el `-17` explícito no
  > evita ni `psql` ni Perl**: lo único que evita es el **major flotante**.
  >
  > **Se acepta, y éste es el razonamiento, no una omisión:** la alternativa estrecha —copiar sólo el binario
  > desde la imagen de `postgres`— cruza versiones de distribución (`postgres:16` es bookworm; la base de Melora
  > ya es trixie), así que ataría `pg_dump` a un `libpq` de otra distribución y podría **romperse en silencio** en
  > la siguiente actualización de la base. Y el beneficio real es pequeño: la imagen **ya contiene Python y las
  > credenciales de base de datos de la aplicación**, así que quien logre ejecutar código en `api` no gana
  > capacidad relevante por tener además `psql` o Perl. La preocupación de ADR-0010 §3.1 es específica —**no meter
  > un descargador que ejecuta código de terceros**—, y esto no lo es.
  >
  > Lo que **sí** se corrige es el major flotante: `postgresql-client-17` explícito, para que una reconstrucción
  > dentro de seis meses no cambie el contenido sin que nadie lo decida. Si el servidor sube a 18, hace falta
  > tocar el Dockerfile — y eso es **visible**, que es justo lo que se quiere.
  >
  > **ENMENDADO el 2026-11-21, al medir una restauración de verdad (medición 39): pasa a `postgresql-client-16`
  > desde el repositorio PGDG.** La decisión de arriba razonaba sobre **volcar**, donde «cliente ≥ servidor» es
  > la dirección soportada, y eso sigue siendo cierto. Pero **restaurar no funciona en ninguna de las dos
  > direcciones** con cliente 17 y servidor 16: el 17 escribe el archivo en formato **1.16**, que el 16 **no sabe
  > leer** (`unsupported version (1.16) in file header`), y cuando restaura el propio 17 emite
  > `SET transaction_timeout = 0;` —una sentencia del preámbulo que pone **el cliente**, no el volcado— que el
  > servidor 16 **rechaza**, matando la restauración entera. O sea que la copia era **irrestaurable**, que es
  > exactamente lo contrario de lo que este ADR promete.
  >
  > La frase «`postgresql-client-16` **no existe** en sus repositorios» era cierta **de Debian** y falsa del
  > ecosistema: **medido**, `apt.postgresql.org` ofrece **16.16-1.pgdg13+1** para trixie. Así que se añade el
  > repositorio PGDG —el oficial del proyecto PostgreSQL, con su clave— y se instala el **16**, que **iguala al
  > servidor**. Eso cuesta un repositorio más en la imagen y lo gana todo: las copias se pueden leer.
  >
  > **Consecuencia que hay que decir:** cualquier copia hecha con el cliente 17 queda **ilegible** para el nuevo
  > cliente. Hoy es inocuo porque el volumen de copias está **vacío** y no hay retención (P7 no existe todavía);
  > encontrarlo **antes** de P7 es la diferencia entre rehacer una imagen y tener un archivo de copias inservible.
  >
  > **Y se fija el UID/GID del usuario del contenedor a `999:999`** (medido: es el que ya tiene hoy, así que el
  > cambio es inocuo para los volúmenes existentes). Motivo: `useradd --system` **no** fija el número, y el caso
  > del disco externo lo necesita — con un *bind*, los permisos son los del anfitrión y `pg_dump` falla si la
  > carpeta no pertenece al UID de `melora`. Sin número fijo, la instrucción que se le dé al operador no se podría
  > escribir, y una actualización de la imagen base podría cambiarlo y dejar **inaccesibles los volúmenes
  > existentes**.
  - *Descartada (c), un servicio de copia propio:* añade un contenedor, un rol, una copia de la imagen y un
    disparador entre procesos, y seguiría necesitando `artwork` e `instance`. Contra ADR-0004 §1 (la arquitectura más
    simple que cumple). Se revisita si el volcado compite por CPU o memoria con el tráfico.
- **Rol: `melora_backup`, nuevo, de sólo lectura.** `GRANT pg_read_all_data TO melora_backup` (rol predefinido de
  PostgreSQL ≥ 14), `CONNECT` sobre `melora`, **sin** DML, sin `TRIGGER` y sin `ALTER`. Su contraseña
  (`MELORA_DB_BACKUP_PASSWORD`) la recibe **sólo** `api`; el worker no la ve.
  - *Por qué no `melora_app`:* hecho 9. Ampliarle la lectura rompería el aislamiento que §7.1 protege.
  - *Por qué no `melora_owner`:* sus credenciales se descartan antes de servir (§7.1); mantenerlas vivas para copiar
    convertiría a `api` en propietario del esquema durante todo el tiempo de servicio, y propietario es quien puede
    desactivar los disparadores de la auditoría.
  - **Coste dicho:** `api` pasa a tener en su entorno una credencial que lee **todas** las columnas de todas las
    tablas, incluidas las que hoy no puede leer. Quien comprometa el proceso `api` gana lectura total, no escritura.
    Se acepta porque la alternativa es no poder cumplir D-382, y porque `pg_read_all_data` **no** da escritura ni
    permite desactivar disparadores, que es la invariante que §7.1 protege.

    > **CORREGIDO el 2026-11-19: `pg_read_all_data` queda DESCARTADO, y el «coste dicho» de arriba era FALSO.**
    > La auditoría de P2a lo planteó como hipótesis y **lo medí yo en el clúster real, sin escribir nada**:
    >
    > | comprobación | resultado |
    > |---|---|
    > | `has_table_privilege('pg_read_all_data','pg_authid','select')` | **true** |
    > | `has_column_privilege('pg_read_all_data','pg_authid','rolpassword','select')` | **true** |
    > | `has_table_privilege('pg_read_all_data','pg_shadow','select')` | **true** |
    > | `has_table_privilege('public','pg_authid','select')` | false |
    > | ACL de `pg_authid` | `{postgres=arwdDxt/postgres}` |
    >
    > O sea que el rol podría leer los **verificadores SCRAM de todos los roles, el superusuario incluido**. Un
    > verificador se ataca sin conexión, y el premio es el superusuario del clúster: escritura, y poder desactivar
    > los disparadores de la auditoría — **exactamente la invariante que ADR-0004 §7.1 protege**. Así que «lectura
    > total, no escritura» no describía la realidad: era lectura total **más un camino a la escritura**. Y como
    > `pg_authid` es **compartido en todo el clúster**, revocar `CONNECT` sobre las otras bases **no lo cierra**.
    >
    > **Decisión que lo sustituye, y además es más estrecha en todo lo demás:** `melora_backup` recibe
    > `GRANT SELECT ON ALL TABLES IN SCHEMA public` y `ALTER DEFAULT PRIVILEGES FOR ROLE melora_owner GRANT SELECT
    > ON TABLES` (y lo mismo para secuencias, que `pg_dump` necesita). Ventajas, todas medidas o directas:
    > - **No toca ningún catálogo del sistema**, así que no hay verificadores de contraseña a la vista.
    > - El **alcance de lectura** queda acotado a un esquema de una base: ya no hay catálogo del sistema a la vista.
    >
    >   > **Corrección del 2026-11-20, y la frase anterior era falsa.** Aquí decía que esto «cierra de paso» el
    >   > hallazgo de que los `GRANT CONNECT` del script son **no-ops** —`PUBLIC` conserva `CONNECT` por defecto— y
    >   > que por tanto el rol ya no podría abrir `melora_ci` ni `postgres`. **No lo cierra: lo que se acotó es la
    >   > lectura, no la conexión.** Medido el 2026-11-20 con la 0076 ya aplicada: `melora_backup` tiene `CONNECT`
    >   > sobre **`melora`, `melora_ci`, `postgres` y `template1`**, y `PUBLIC` también sobre las cuatro. La prueba
    >   > empírica estaba ya dentro de este documento sin que nadie la leyera así: la **medición 14** volcó
    >   > `melora_ci` con ese rol, y `docker/postgres-init-dev/02-init-test-db.sh` **no** le concede `CONNECT` ahí
    >   > — o sea que conectó por el de `PUBLIC`, el agujero que esta línea presumía cerrado.
    >   >
    >   > El daño real hoy es casi nulo (`melora_ci` son datos de prueba, `postgres` está vacía) y por eso no se
    >   > arregla con prisa; lo que **no** es aceptable es la afirmación falsa, porque es lo que hace que la
    >   > próxima auditoría no mire. Cerrarlo de verdad pide `REVOKE CONNECT ON DATABASE <cada base> FROM PUBLIC`
    >   > más los `GRANT CONNECT` explícitos —que sólo entonces dejarían de ser no-ops—, **y hay una trampa**: si
    >   > alguien revoca el de `PUBLIC` sin añadir el `GRANT` sobre `melora_ci`, rompe la batería de integración,
    >   > que hoy depende de ese `CONNECT` heredado. Anotado en mejoras §67.
    > - **Cabe en una migración**, y ahí es donde el proyecto concede privilegios tabla a tabla (§7.1). Esto
    >   **matiza mi medición 10**: lo que no cabe en una migración es **crear** el rol (hace falta CREATEROLE);
    >   concederle privilegios sobre los objetos de `melora_owner` **sí**, porque es su propietario.
    > - El `ALTER DEFAULT PRIVILEGES` es lo que evita que una tabla futura deje el volcado incompleto o roto.
    >
    > **Reparto final:** el script de inicialización **crea el rol** (necesita superusuario) y le da `CONNECT`;
    > una **migración nueva** le da los `SELECT`. El orden sale solo: en una máquina limpia el script corre antes
    > de que `api` migre.
    >
    > **Coste que sí es verdad, dicho de nuevo:** quien comprometa `api` gana **lectura de todos los datos de
    > usuario de la base de la instancia** —correos, hashes de contraseña de la aplicación, playlists, historial—.
    > Eso sigue siendo grave y sigue siendo el precio de cumplir D-382. Lo que ya **no** gana es el camino al
    > superusuario del clúster ni las otras bases.
    >
    > **Consecuencia de calendario:** añade una migración, y por tanto **otra batería completa** de 2 h 09 min.
    > Se acepta: es más barato ahora, con el rol todavía sin existir, que después.
- **`pg_dump` no lleva roles.** Los roles los crea el script de inicialización del servicio `postgres` a partir del
  `.env`, como hoy. El manifiesto no los registra y el escenario 3 (máquina limpia) los recrea por esa vía.

  > **Precisión del orquestador (medido el 2026-11-19, mediciones 9 y 10).** Esto no es sólo «como hoy»: es **la
  > única vía**. `melora_owner` tiene `rolsuper=false` y `rolcreaterole=false` en el clúster real, así que
  > **ninguna migración puede crear el rol ni concederle `pg_read_all_data`**. Y el volumen de datos del owner ya
  > está inicializado, así que Docker **no** volverá a ejecutar el script por su cuenta. Consecuencias concretas:
  > - **La pieza P2a es un paso de operador, no una migración** — y por tanto **no** arrastra la batería completa de
  >   tres horas que exige una migración.
  > - El script ya es **idempotente a propósito** y se reejecuta a mano:
  >   `docker compose exec postgres bash /docker-entrypoint-initdb.d/01-init-roles.sh`.
  > - **El owner tiene que añadir `MELORA_BACKUP_*` a su `.env`** antes de que la copia funcione. Eso es trabajo
  >   suyo en su máquina, así que va dicho en el paquete de prueba, no supuesto.
  > - El DDL propuesto es válido y da exactamente lo prometido: `SELECT` sobre todo, **cero** `INSERT`/`UPDATE`, sin
  >   superusuario ni `bypassrls`. Probado en una transacción deshecha, porque los roles son **globales al clúster**
  >   y `melora_ci` lo comparte con `melora`: crear un rol «de prueba» sin deshacerlo ya sería un cambio en la
  >   instancia del owner.
- **Programación: la nocturna la programa y la ejecuta `api`**, en su propio bucle periódico (donde ya vive
  `run_periodic_flush`), **no** el *scheduler* del worker. Así no hace falta ningún disparador entre procesos.
  Exclusión entre réplicas de `api` con la **clave 15** de *advisory lock*, tomada como *lock de sesión* no
  bloqueante (`pg_try_advisory_lock`): la pasada dura minutos y no puede sostener una transacción, igual que la
  clave 6. Si otra réplica la tiene, el turno se salta.
  - Esto **se desvía** de la suposición de `m25-backup.md` §2 («la copia nocturna la programa el worker») y del
    reparto de la clave 3. A propósito: el worker no ve `artwork` y monta `instance` en sólo lectura, así que
    programar allí obligaría a un disparador y a ampliar sus montajes sin ganar nada.

### 2. La copia de ficheros la hace el mismo proceso, y la restauración otro contenedor **[DECISIÓN]**

- **Copiar** lo hace **`api`**: `media:ro` basta para leer y es el único que monta `artwork` (hecho 2). No se amplía
  ningún montaje existente. Lo que se copia del volumen de carátulas es:
  1. `artwork/**/original.*` (sin los `<perfil>.webp`; D-253), **y**
  2. **`artwork/avatars/**` completo** — añadido aquí porque los avatares son `UserPrivateState` y la regla de D-253
    los dejaba fuera (hecho 14). Sin esto, toda restauración pierde todos los avatares. Se reporta a ADR-0004 §8.1.

    > **Precisión del orquestador (medido el 2026-11-19 en la instancia real):** el hueco es real y estructural
    > —`artwork/avatars/<file_key>` no encaja en `**/original.*`—, pero **hoy no hay ningún avatar que perder**:
    > `/data/artwork/avatars` existe y está **vacío**, frente a **409** ficheros `original.*`. O sea que es un
    > defecto que todavía no ha costado nada, y conviene arreglarlo antes de que alguien se ponga una foto.
- **Restaurar** necesita escritura sobre `media`, y `api` lo monta en sólo lectura. Por eso `melora restore` **no
  corre en `api`**: corre en un contenedor de un solo uso, servicio `restore` bajo el *profile* `maintenance` de
  compose, construido de la imagen de `api`, con `media` y `artwork` en **escritura**, `instance` en escritura (para
  escribir el marcador S1), `keyring:ro`, el destino de copias en **sólo lectura**, y las credenciales de
  `melora_owner` del `.env`. Se ejecuta con `api` y `worker` **parados**, como exige §8.6.
- El orden es el del sector (`m25-backup-research.md`, Immich): **base primero, ficheros después**. Al revés, la base
  restaurada apunta a ficheros que la copia no tiene.
- La exportación del diario se escribe **después del volcado** y **después de un vaciado**, para que cubra al menos
  la generación contenida en el volcado.

### 3. Destino: volumen propio fuera de `/data`, montado en `/backups` **[DECISIÓN]**, con los permisos como suposición

- **Volumen con nombre `backups`, montado en `/backups`**, declarado en `docker-compose.yml`. **Fuera de `/data`**,
  por el mismo motivo por el que el llavero está fuera (D-91): un montaje anidado bajo `media:ro` falla en Docker, y
  un artefacto de copia dentro del árbol respaldado se respaldaría a sí mismo.
- `api` lo monta en **escritura**; el `worker` **no lo monta**; el contenedor `restore` lo monta en **sólo lectura**.
- **Disco externo:** el prototipo dice «external disk» (hecho 11), así que el volumen admite redirigirse a un *bind*
  del anfitrión con `MELORA_BACKUP_HOST_PATH` sin cambiar el compose base. En `docker-compose.dev.yml`, que hoy sólo
  superpone `postgres`, se añade el *bind* a un directorio local ignorado por git para poder inspeccionar los
  artefactos durante el desarrollo.
- **Decisión de seguridad, dicha sin rodeos: el volcado lleva todo el `UserPrivateState` en claro** (los secretos de
  instancia van cifrados dentro, §6.1, pero las playlists, el historial, los emails y los hashes de contraseña van
  tal cual). Reglas: directorio raíz `0700`, ficheros `0600`, propietario el usuario del contenedor, y **nunca** un
  destino servido por HTTP ni compartido con otro servicio.
- **[SUPOSICIÓN]** que esos modos se **cumplan** en un *bind* del anfitrión del owner, que es Windows: en un *bind* de
  Docker Desktop los bits POSIX pueden no aplicarse. Hay que medirlo antes de prometer el permiso; si no se cumple,
  la decisión es **documentar que en Windows el destino queda protegido por los permisos de la carpeta del anfitrión
  y no por el modo del fichero**, no fingir que sí.

  > **Precisión del 2026-11-19, de la revisión de P2a y del propio implementador: la promesa `0700` sólo alcanza a
  > uno de los dos casos.** La imagen de `api` crea ahora `/backups` con `chown melora:melora` y `chmod 700`, y eso
  > **manda** cuando el destino es el **volumen con nombre**: Docker copia a un volumen vacío los permisos de la
  > ruta que tapa. Pero cuando el operador apunta `MELORA_BACKUP_HOST_PATH` a una **carpeta del anfitrión**, los
  > permisos son **los de esa carpeta** y la imagen no los controla, así que el `chmod` de la imagen es inerte ahí.
  >
  > O sea que la decisión queda así, sin fingir: **`0700` se cumple por construcción en el volumen gestionado por
  > Docker, y en un destino del anfitrión es responsabilidad del operador** — y en Windows, donde los bits POSIX
  > pueden no aplicarse, lo que protege es el permiso de la carpeta. Eso hay que **decirlo en el paquete de
  > prueba** cuando se le ofrezca el disco externo, no dejarlo en letra pequeña.
  >
  > **Añadido el 2026-11-20, de la auditoría del re-cierre:** el arreglo que hace `mkdir(mode=0o700, …)` sobre la
  > raíz **no cambia el modo de un directorio que ya existe**, y `/backups` existe siempre (lo crea la imagen). O sea
  > que ese arreglo sólo actúa cuando la raíz **no** existe, y no corrige nada del caso del *bind*: no hay que
  > leerlo como si cerrase este párrafo. Lo que el *bind* expone, dicho con precisión: el **contenido** sigue
  > protegido porque `<instance_id>` nace `0700`, pero **el listado de la raíz revela qué instancias tienen copias y
  > con qué marcas de tiempo**. Si hace falta avisar al validar el destino, se decide **en P3**, que es la pieza que
  > tendrá llamador.
  >
  > Y el `0600` de los **ficheros** no lo da ninguna de las dos cosas: depende del modo con que los escriba el
  > código, así que es **requisito explícito de P2b** (modo explícito al crear, no confiar en el `umask`) y no algo
  > que el despliegue resuelva.
- **Fuera de alcance (§6 de la especificación):** cifrar el artefacto entero y copiar a un destino remoto.

### 4. Qué es una copia buena, y qué pasa cuando una noche falla **[DECISIÓN]**

- **Disposición:** `/backups/<instance_id>/<marca UTC>.partial/` mientras se escribe; al terminar bien, se renombra
  el directorio a `/backups/<instance_id>/<marca UTC>/`. Dentro: `database.dump`, `media/`, `artwork/`,
  `journal.jsonl` y, **el último**, `manifest.json`.

  > **Corrección del 2026-11-20:** este párrafo decía `dump.pgcustom`, y P2b escribió `database.dump` (medido en el
  > manifiesto real, medición 29). Manda el código, porque es lo que existe; se corrige aquí para que nadie
  > implemente P2c o P3 contra un nombre que no se escribe en ningún sitio.
- **Formato del volcado: `pg_dump -Fc` (*custom*)** y no SQL en texto: permite restaurar con `pg_restore` por partes,
  comprime de serie y es lo que recomienda la documentación de PostgreSQL para volcados de una base completa.
- **Una copia es buena si y sólo si está en un directorio sin sufijo `.partial` y su `manifest.json` valida.** Es la
  única definición que no exige mirar dentro de los artefactos.
- **Atomicidad:** cada artefacto se cierra con `fsync`; el manifiesto se escribe a un temporal del mismo directorio,
  `fsync`, y `os.replace` sobre el nombre final (la misma mecánica probada de `checkpoint.py:110-117`); después
  `fsync` del directorio y renombrado del directorio, atómico dentro del mismo volumen.
- **Una copia que falla a mitad no sustituye a la anterior**: se queda en `.partial`, se registra el fallo, y la
  siguiente pasada la descarta. «Última copia» muestra **la última buena**, nunca el último intento. Un fallo deja
  **marca persistente** en Administración, no un aviso que se va (regla 3 de `.claude/rules/ui-feedback.md`).
- **Contenido del manifiesto:** `instance_id`; `journal_generation` contenida en el volcado (H_b); `key_version` y
  `digest_key_version` requeridas (§6.1 regla 5); **revisión de Alembic** del volcado; generación, `sha256` y número
  de líneas de la exportación del diario, con su MAC (punto 7); recuentos y tamaños de lo copiado; hora de inicio y
  de fin. **Nunca** claves.
- **H_b y la revisión de Alembic se leen de la misma instantánea que el volcado** **[DECISIÓN]**: transacción
  `REPEATABLE READ`, `pg_export_snapshot()`, `pg_dump --snapshot=<id>`, y en esa misma transacción se leen
  `security_journal_state.journal_generation` y `alembic_version`. Leerlos fuera daría un manifiesto que no describe
  el volcado.
  > **Suposición cerrada, medida por el orquestador el 2026-11-19 (medición 8).** `pg_dump -Fc --snapshot=<id>`
  > **se acepta**: escribió 469 033 bytes de `melora_ci` con la instantánea exportada por otra sesión. Y un rol
  > **sin** superusuario puede ejecutar `pg_export_snapshot()` (probado con `SET ROLE melora_app`,
  > `is_superuser=off`). La alternativa de leer los dos valores del volcado ya escrito **queda descartada por
  > innecesaria**, no por peor.
- **Melora no promete haber probado que la copia restaura.** Lo que el manifiesto verifica es que lo copiado cuadra
  con lo anunciado. De Jellyfin, Navidrome e Immich ninguno documenta probar la restauración
  (`m25-backup-research.md`), e Immich es el único que verifica la restauración sola. Si algún día Melora dice «copia
  verificada», tendrá que decir **qué** verificó.
- **Retención y compactación del diario: no caduca nada en M25** **[DECISIÓN]**. La regla queda anotada para cuando
  haga falta: *un registro del diario se puede compactar sólo si **toda** copia restaurable es posterior a él*, y
  *ninguna versión del llavero se destruye mientras una copia retenida la necesite* (§6.1 regla 6). A ~300 bytes por
  registro y 28 KB hoy no hay ahorro que justifique arriesgar una garantía. La retención de **copias** (cuántas se
  guardan) la fija P7; aquí sólo se decide que **la copia retenida más antigua es el dato que habilitaría cualquier
  compactación futura**.

### 5. El desfase de §8.4 con el diario real: reaplicación por dimensiones **[DECISIÓN]**

§8.4 se escribió para un diario de sólo tombstones; el diario que existe tiene nueve tipos (hecho 6). La
reaplicación no es «aplicar entradas en orden», sino **plegar por sujeto y dimensión y aplicar una vez**, que es lo
que ADR-0039 §6 ya preparó al guardar el estado completo en cada `payload`.

**Procedimiento.** Se leen todas las líneas vigentes, se indexan por `(subject_digest, dimensión)` y **gana la
generación más alta** de cada par; después se aplica **una vez** por par.

| dimensión | tipos que la mueven | ventana | cómo se aplica el estado ganador | sujeto ausente en la base restaurada |
|---|---|---|---|---|
| existencia | `user_deleted`, `tombstones_overridden` | todas las generaciones | fase A (contención por digest) y fase B (purga + re-seudonimización) de §8.4-§8.5 | se omite y se cuenta |
| estado | `user_disabled`, `user_enabled` | todas | el tipo **es** el estado: desactivar o reactivar | se omite y se cuenta |
| rol | `role_changed`, `owner_transferred` | todas | ver abajo; las dos se pliegan **juntas** | se omite y se cuenta |
| concesiones | `permissions_changed` | todas | fijar el conjunto completo de `revoked` del `payload` | se omite y se cuenta |
| credencial | `credential_changed` | **sólo `generation > H_b`** | **no se reaplica la credencial**: se fija `CREDENTIAL_RESET_REQUIRED` (D-104, D-105) | se omite y se cuenta |
| vínculo externo | `external_account_unlinked` | **sólo `generation > H_b`** | *fail safe*: se vuelve a eliminar la credencial restaurada y el usuario reenlaza (ADR-0012) | se omite y se cuenta |
| — | `journal_initialized` | — | nada; marca el origen de la cadena | — |

Reglas que esa tabla no dice y que son decisión:

1. **Las dos dimensiones no idempotentes van acotadas por H_b.** `credential_changed` y `external_account_unlinked`
   **no describen un estado reaplicable**, sino un hecho; aplicar el ganador sin mirar la generación forzaría un
   cambio de contraseña a todo el que haya cambiado la suya alguna vez, y desharía un reenlace que ya estaba hecho
   antes de la copia. Sólo se aplican las entradas **posteriores al volcado**. Las demás dimensiones sí son estados
   completos y se aplican sin ventana (lo de generación `≤ H_b` debería ser no-op, y si encuentra algo se aplica y se
   eleva alarma, igual que §8.2 manda para los tombstones).
2. **H_b se persiste en `restore_reconciliation` al reclamar** (paso 0), **no se recalcula**. La reproducción del
   punto 6 mueve el contador hasta J_max, así que un reintento tras un fallo ya no podría deducir el corte.
3. **La existencia gana sobre todo lo demás.** Si el estado ganador de un sujeto es «borrado», el resto de sus
   dimensiones no se aplica: no hay a quién.
4. **`credential_changed` nunca restaura una credencial, y no debe.** D-88 prohíbe hashes en el diario, así que el
   `payload` (`{"via": …}`) no basta **por diseño**. La única reaplicación segura es exigir cambio de credencial, que
   es exactamente para lo que existe `CREDENTIAL_RESET_REQUIRED`. Esto cierra la revisión que ADR-0039 §6 dejó
   prevista («revisar §6 si M25 encuentra que algún `payload` no basta»): **encontrado uno, y no es un defecto**.
   Aplica también al **Owner**; la salida documentada para que la instancia no se quede fuera de sí misma es el
   break-glass, que ya existe desde M5b y ya avisa de ello (`owner_break_glass.py:84`).
5. **`owner_transferred` se resuelve por estado final, y las degradaciones van antes que la promoción.** Cada
   `owner_transferred` implica **dos** asignaciones de rol (el sujeto saliente a `admin`, su `to_digest` a `owner`).
   Del pliegue se toma el **último** `owner_transferred`; se aplican **todas** las degradaciones a `admin` que salgan
   de la dimensión rol y **sólo después** la única promoción a `owner`. Con dos traspasos encadenados, promover antes
   de degradar chocaría con el índice único, que es incondicional sobre `status` (ADR-0039 §8).
6. **Si el Owner resuelto existe pero está inactivo, se reactiva** (el Owner no puede estar desactivado, D-328.4), y
   así el bootstrap posterior no intenta crear un segundo.
7. **Si el pliegue deja la instancia sin Owner** (el `to_digest` no existe en la base restaurada o acabó borrado), la
   reconciliación **no inventa uno**: cierra la dimensión con cero Owner y lo registra con un código estable. El
   bootstrap del Owner, que corre inmediatamente después (hecho 4, L233), **crea** uno desde `MELORA_OWNER_*`
   (hecho 15: crea, no promueve); si esas variables no están, lanza `ConfigurationError` y el arranque falla cerrado,
   que es el comportamiento correcto. En consecuencia, **la validación «exactamente un Owner» del paso 7 de D-94 se
   evalúa después del bootstrap**, no dentro de la reconciliación.
   Coste honesto: en ese caso el Owner superviviente es una **cuenta nueva** del `.env`, no la que el diario decía.
   No hay forma de hacerlo mejor: el diario sólo guarda digests y el bootstrap no sabe promover.
8. **Nombres de concesión que el código ya no conoce** (líneas antiguas con permisos retirados del conjunto cerrado
   de ADR-0039 §8): se **ignoran y se cuentan**; se aplica el subconjunto conocido. Fallar cerrado por un permiso que
   ya no existe sería desproporcionado.
9. **Un `kind` desconocido en el diario ⇒ fallo cerrado.** Es lo simétrico del punto 7.9: si el fichero sabe de un
   tipo de cambio de seguridad que el código no entiende, reaplicar «lo que se entienda» sería reaplicar menos
   seguridad de la que hubo.
10. **Las entradas omitidas se registran por recuento**, nunca por sujeto: la auditoría de la reconciliación lleva
    actor `system` y **sólo recuentos** (§8.4 paso 8).
11. `external_account_unlinked` **todavía no existe** en `JOURNAL_KINDS` (hecho 6): lo añade la pieza P6 con su propia
    migración, que amplía el `CHECK` de 0056 y pasa por los guardianes de enums (ver «Registros»).

### 6. Dónde corre la reconciliación, con qué rol, y cómo convive con R-1 **[DECISIÓN]**

**6.1 Rol: `melora_owner` en la fase de preparación de `api`, no `melora_app`.** Lo medido (hecho 8) lo impone:
`melora_app` no puede insertar en `user_tombstone` (0009 se lo revocó) y la función de borrado sólo acepta un actor
`system` si `session_user = melora_owner` (0064:186-188). Los pasos 3 y 5 de §8.4 son exactamente esas dos cosas. La
fase de preparación **ya tiene** esas credenciales (las usa para migrar, L220) y las descarta antes de lanzar
Uvicorn, así que no se amplía nada ni se crea ninguna función nueva.
- *Descartada* una función `SECURITY DEFINER` propia para la reconciliación: añade superficie privilegiada
  permanente para un camino que sólo corre con el servidor sin servir, y habría que escribirla y auditarla entera.
- *Descartado* devolverle el `INSERT` sobre `user_tombstone` a `melora_app`: desharía 0009, que lo revocó a
  propósito, y ampliaría para siempre lo que cualquier ruta puede hacer.
- **Se reporta a ADR-0004 §8.4**, que dice «con el rol `melora_app` (§7.1)».

**6.2 Dónde encaja en el arranque.** La compuerta va **antes del arranque del diario de L232**, no después: hoy ese
mismo L232 es lo que rechaza el arranque cuando la cola va por delante del espejo (hecho 5), así que esperar a
«entre 232 y 233» sería esperar detrás de una puerta cerrada. **Esa comparación pasa a ser el disparador de S2**: en
lugar de rechazar, deriva a la reconciliación cuando hay marcador S1 o `H_db < J_max`, y sigue rechazando cuando no
se puede reconciliar. La reproducción y la reconciliación corren **antes** del primer vaciado y del primer
checkpoint; el bootstrap del Owner, después (L233).

**6.3 El choque con R-1 se resuelve por reproducción, sin ninguna excepción al disparador.** R-1 (mejoras §48.1)
exige que `journal_generation` suba **exactamente +1**, que todo `INSERT` en `security_journal_entry` cumpla
`generation = journal_generation` **y** `journaled_at IS NULL`, y que el `UPDATE` sólo permita `journaled_at`
NULL → valor. El paso 8 de §8.4 fija el contador a `max(H_db, J_max)`, que es un salto, y el paso 3 inserta filas con
generaciones del diario. Son **tres** colisiones (la tercera es `journaled_at IS NULL` para líneas que ya están en
el fichero). La reconciliación cierra así: por cada generación `g` de `H_db+1` a `J_max`, en orden,

1. `journal_generation := g` (exactamente `+1` respecto del valor anterior: R-1 se cumple literalmente);
2. `INSERT` de la fila espejo con `generation = g` y `journaled_at = NULL`, con los valores **de la línea del
   diario** (y `ON CONFLICT DO NOTHING` si ya está);

   > ~~**A decidir en P4 antes de implementar**~~ — **DECIDIDO el 2026-11-21, antes de encargar P4: el
   > `ON CONFLICT DO NOTHING` se QUITA.** La revisión de P1 lo marcó como «parece inalcanzable», y razonado hasta
   > el final lo es: una fila con `generation = g` sólo pudo insertarse cuando el contador valía `g` (lo exige R-2)
   > y el contador **nunca baja** (lo exige R-1), así que si el bucle empieza en `H_db+1` no puede haber filas por
   > encima. Un volcado es además **autoconsistente**: sus filas y su contador salen de la misma instantánea.
   >
   > **Y por eso quitarlo es mejor que dejarlo, no sólo más limpio: si esa colisión ocurriera alguna vez,
   > significaría que R-1 o R-2 están roto, y `DO NOTHING` lo taparía.** Una violación de unicidad aquí es
   > **fallo cerrado**. Se añade además una **aserción previa**: antes de tocar el contador, la reconciliación
   > comprueba que no existe ninguna fila del espejo con `generation > H_db`, y si existe, para con un mensaje que
   > lo diga. Es la misma disciplina que el resto de M25: lo que no se puede explicar, no se continúa en silencio.
   >
   > Los tres pasos de cada generación van **en una sola transacción**, que es lo que evita la tercera colisión
   > (una fila con `journaled_at` nulo sobreviviendo a un fallo entre el paso 2 y el 3).

   > **Y la otra pregunta abierta de P4 queda resuelta en el mismo sitio: el disparador R-1 NO necesita ninguna
   > excepción.** La especificación avisaba de que «hay que decidir si el disparador admite una excepción acotada
   > para la reconciliación (por ejemplo una función con `SECURITY DEFINER` o un rol propio)». No hace falta:
   > **este bucle avanza el contador exactamente `+1` por generación**, así que R-1 se cumple **literalmente** y el
   > paso 8 de §8.4 pasa de asignación a aserción. Conviene decirlo porque la alternativa —abrir una excepción en
   > un disparador de seguridad— habría debilitado P1 para resolver un problema que el diseño ya no tiene, y
   > además contradice la decisión de P1 de no tener **ninguna rama por rol** (ADR-0044 §6.3).
3. **`UPDATE journaled_at` de NULL a valor en la misma transacción**, porque la línea **ya está en el fichero**: así
   el vaciado nunca la ve como pendiente ni la reescribe.

Con eso, el paso 8 de §8.4 deja de ser una asignación y pasa a ser una **aserción**: al terminar,
`journal_generation = max(H_db, J_max)` por construcción; si no coincide, es un defecto y **fallo cerrado**.

Por qué importa:

- Es compatible con el vaciado tal como está escrito: `_append_pending` sólo tolera una pendiente por debajo de la
  cola si **es** la cola (`_require_row_is_file_tail`, `writer.py:427`), y con el paso 3 ninguna fila reproducida
  queda pendiente.
- Deja intacto el endurecimiento de P1, que es lo que protege el espejo de líneas forjadas. Una excepción
  habría abierto, justo en el camino de restauración, el agujero que P1 cierra. El disparador **se aplica también a
  `melora_owner`**, que es propietario pero no desactiva nada, así que la regla `+1` sigue vigilando la
  reproducción.
- **Condiciona P1, que es la primera pieza:** su disparador debe admitir el patrón
  *bump → insert con `journaled_at NULL` → update a valor en la misma transacción*, y **sin** excepciones por rol.
- **[SUPOSICIÓN]** que el disparador de P1, escrito como pide R-1, admite ese `UPDATE` en la misma transacción que el
  `INSERT`. Se mide con la propia migración de P1 en `melora_ci`, antes de entregar P1.
- Si `H_db > J_max` (el diario va por detrás, §8.3), no hay nada que reproducir: se anexan las filas que falten por
  el vaciado normal y la compuerta sigue abierta.

**6.4 `rebuild-from-db` e importar una exportación necesitan un camino de anexado propio en el escritor.** `flush`
sólo lee filas con `journaled_at IS NULL` (`writer.py:366`), así que no sirve para reconstruir un fichero perdido a
partir de filas ya marcadas. Es una función nueva del módulo escritor (no de P1, que no se ve afectada), y el hecho 7
garantiza que reconstruye **los nueve tipos** byte a byte, no sólo los tombstones.

### 7. Validación de un diario importado, y negarse ante un volcado más nuevo que el código **[DECISIÓN]**

El checkpoint firmado vive en el volumen `keyring` y **no viaja** (D-383), pero el escenario 3 de la especificación
(máquina limpia con sólo la copia y el llavero) **no tiene** volumen `instance`, así que pasa por S4 y por la
importación. Es el camino principal, no una esquina. Con qué se valida una exportación aportada por el operador:

1. **Forma y cadena**, sin ningún secreto: `parse_line` y `validate_chain` (hash propio por línea, `prev` encadenado,
   generaciones consecutivas, `instance_id` constante, regla del sujeto).
2. **Pertenencia:** el `instance_id` de la exportación debe ser el de `security_journal_state` de la base restaurada.
3. **Fusión por generación** (§8.4 paso 1): dos registros distintos con la misma generación, o dos seudónimos
   distintos para el mismo `subject_digest` ⇒ **fallo cerrado**.
4. **Cruce con el espejo restaurado:** para toda generación `≤ H_b`, la línea importada debe **recomputarse byte a
   byte** desde su fila del espejo (hecho 7). Es un amarre real contra el volcado y no necesita el llavero.
5. **MAC de exportación en el manifiesto** **[DECISIÓN]**: cada copia firma, dentro de su manifiesto,
   `(instance_id, key_version, last_generation, last_sha256, número de líneas)` con una subclave del llavero y una
   **etiqueta congelada propia** (`melora.security_journal.export.v1`, distinta de la del checkpoint vivo, para que
   una exportación no pueda pasar por checkpoint ni al contrario). Así la exportación **viaja con su propio
   checkpoint**, y el llavero que el owner custodia aparte (D-383) la verifica: detecta el truncamiento de la cola de
   la exportación, que es lo único que la cadena de hashes no ve (D-90), y no la puede forjar quien no tenga el
   llavero.

   > **CORRECCIÓN (2026-11-26, al implementar la importación en P9). La cláusula de la ETIQUETA PROPIA está
   > SUPERADA por el punto 8 de esta misma decisión, y nunca se implementó.**
   >
   > **Medido:** en todo el código existe **una sola** etiqueta de MAC, `melora.security_journal.checkpoint.v1`
   > (`platform/security_journal/checkpoint.py`). `export.export_journal` firma con `checkpoint_mac`, o sea con la
   > del punto de control vivo, y sin el número de líneas. `m25-backup.md` §4 documentó ese atajo como si fuera el
   > diseño.
   >
   > **Y separar los dominios NO es el arreglo: el punto 8 de esta decisión ya lo litigó y lo rechazó**, con estas
   > palabras: *«"El MAC de la exportación hace de checkpoint" sigue en pie y es DELIBERADO […] separarlos rompería
   > esta salida»*. El motivo es **estructural, no provisional**: en el escenario 3 —máquina limpia, sólo la copia y
   > el llavero— **nunca hay punto de control vivo**, así que el MAC de la exportación es lo único que puede hacer de
   > ancla, y al terminar la reconciliación el punto de control vivo se **resiembra**. Con etiquetas separadas ese
   > escenario se queda **sin salida**.
   >
   > Así que **el código es el correcto y esta cláusula es la que cede.** Lo que de verdad protegía —el truncamiento
   > de la cola, que la cadena no ve— **lo sigue detectando** el MAC con la etiqueta única, y hay una prueba que lo
   > demuestra: una cadena truncada **valida** y el MAC la caza.
   >
   > **Y el «número de líneas» sale del debate por una medición aparte:** la importación exige generaciones
   > consecutivas desde 1, así que el número de líneas **equivale a `last_generation`**, que sí va firmada.
   >
   > **Lo que el punto 8 nombraba como defecto abierto YA ESTÁ CERRADO** (medido hoy): decía que la copia *«hoy
   > exporta»* un diario que la guarda del punto de control acababa de rechazar. `verify_exported_journal`
   > (`backup/database_dump.py`) **se niega** con `BackupError`, y si no hay punto de control **contrasta el diario
   > entero contra las filas del espejo** en vez de firmar sin contraste — su propio docstring dice que así *«evita
   > que "no hay checkpoint" sea la puerta por la que se firma una cadena recalculada»*. Esa frase del punto 8 es la
   > que ahora está desfasada, no el código.
6. **Límite honesto:** eso prueba que la exportación es **auténtica y completa hasta el momento de esa copia**; **no**
   prueba que sea la más reciente. Los borrados posteriores a la exportación más nueva que exista siguen siendo
   incognoscibles, y es exactamente la situación que §8.7 obliga a reconocer con `--accept-journal-loss`.
7. **Sin el llavero no se finge nada** (escenario 4 de aceptación): si hay reconciliación pendiente y falta la
   `digest_key_version` que usan los tombstones vigentes, S5 ⇒ **fallo cerrado**, con un mensaje que dice qué falta y
   por qué no se puede continuar.
8. **Los tres estados del checkpoint vivo al arrancar (P5)**, y cómo no bloquean el escenario 3
   **[SUPOSICIÓN pendiente de la medición 1]**. **PARCIALMENTE SUSTITUIDO por la decisión 8 (2026-11-22);
   leer las dos juntas, y lo que sigue es lo que P5 implementó de verdad y lo que no:**
   - **«Ausente ⇒ fallo cerrado si no hay MAC válido» NO se implementó así:** ausente o inverificable **se
     registra como `error` y el arranque sigue**, porque negarlo no tendría salida hasta que exista P9. Ver la
     decisión 8.
   - **«El MAC de la exportación hace de checkpoint» sigue en pie y es DELIBERADO.** Conviene decirlo porque una
     auditoría lo leyó como una confusión de dominio accidental: no lo es, sin esa regla el escenario 3 (máquina
     limpia, sólo copia y llavero) no tendría salida. **Consecuencia que sí es un defecto:** por eso importa que
     la copia de seguridad **no exporte** un diario que la guarda del checkpoint acaba de rechazar — y hoy lo
     exporta, porque la negativa sólo se registra. El arreglo es **negarse a exportarlo**, no separar los dominios
     del MAC: separarlos rompería esta salida.
   - **«Por detrás ⇒ se tolera si el tramo que falta verifica contra filas del espejo» es lo que había que
     implementar, y P5 implementó algo más débil:** sólo compara el sha de la línea de G. La comparación contra
     filas del espejo es justo el discriminador que la decisión 8 recupera, y cierra la escalada de propiedad del
     break-glass. O sea que **el ADR ya lo había decidido** y la implementación se quedó corta; no es una idea
     nueva.
   - **Ausente**, o de otra instancia, o con `key_version` que el llavero no tiene: si **hay** una exportación
     importada con su **MAC válido**, ese MAC **hace de checkpoint** y, al terminar la reconciliación, el checkpoint
     vivo se **resiembra** con la cola resultante. Sólo si no hay ni checkpoint ni MAC válido se falla cerrado. Sin
     esta regla, el escenario 3 (máquina limpia) no tendría salida, porque nunca tiene checkpoint vivo.
   - **Por detrás** de la cola: se tolera si el tramo que falta verifica contra filas del espejo con `journaled_at`
     no nulo, y entonces se reescribe hacia delante.
   - **Por delante** de la cola: es el truncamiento contra el que existe ⇒ **fallo cerrado**, y la salida explícita
     es `--accept-journal-loss` (auditado), que reconoce que hay borrados que no se pueden conocer. No se abre por
     tiempo ni por reintentos.
9. **Volcado más nuevo que la imagen ⇒ la restauración se niega** **[DECISIÓN]**: el manifiesto lleva la revisión de
   Alembic; si esa revisión **no está** en el historial que la imagen conoce, el contenedor `restore` se niega antes
   de tocar nada y dice que hace falta una imagen igual o posterior. El arranque sólo migra **hacia delante**, así
   que una base más nueva que el código no es recuperable, y descubrirlo después de sobrescribir los volúmenes sería
   lo peor posible. **[SUPOSICIÓN pendiente de la medición 2]**: que un volcado con `alembic_version` antiguo llega a
   `head` sin intervención. El orden del arranque lo hace plausible (hecho 4), pero hay que verlo.

### 9. La línea `tombstones_overridden` **nace en el fichero**, no en el espejo **[DECISIÓN, 2026-11-25]**

**Contradice el escritor único tal como lo describe ADR-0039 §6**, y por eso está aquí y no sólo en la ficha de P9.
No es una preferencia: es que por el espejo **no se puede**, y está medido.

**Lo medido** (pieza M1 de P9, sobre la fixture de `test_restore_scenario_end_to_end.py`):

1. El borrado **elimina** la fila de `app_user` (`0064:219`), así que un candidato a resucitar —una fila que **existe**
   en la base restaurada y casa con un `user_deleted` del diario— tiene su borrado **necesariamente posterior a la
   copia**, y **su tombstone no está** en esa base: lo inserta el paso 3.
2. Con la base restaurada el contador va **por detrás** de la cola del fichero: **195 contra 197**.
3. Tras el paso 3, `stage` sí acepta la línea, **pero `flush` falla con las dos políticas**: el override ocupa la
   generación H+1 de la base y **esa generación ya existe en el fichero con otra línea**. `ServiceFlush` dice «el
   diario va por delante del espejo»; `ReconciliationFlush`, «la línea del diario de una pendiente no coincide con la
   fila». Con la base por detrás, **cualquier** anexo por el espejo colisiona.

**Por qué el fichero sí vale, y por qué el diseño ya lo contemplaba:** `_replayed_tombstone_id`
(`reconcile._replayed_tombstone_id`) devuelve el identificador **sólo** para `user_deleted`. Para cualquier otro tipo devuelve
`None`, así que la reproducción del **paso 8** inserta el override en el espejo con `tombstone_id` NULL y **la clave
ajena de `0056:78-83` no estorba por ese camino**. Lo mismo explica que `ReconciliationFlush` tolere «fichero por
delante del espejo».

**El alcance de la excepción, dicho estrecho:** **dos** tipos —`tombstones_overridden` y el `user_disabled` que lo
acompaña—, **sólo** desde la orden de consola `restore-historical`, con `api` y `worker` parados y bajo el **cerrojo
exclusivo** del fichero. Todo lo demás sigue naciendo en el espejo con `stage`.

**Lo que NO es una excepción a esto, aunque también escriba el fichero (añadido el 2026-11-26):** la reconstrucción de
`melora journal rebuild-from-db`. Reescribe el fichero **entero** desde el espejo cuando se pierde el volumen de
instancia, pero **no crea ninguna línea**: las recompone **byte a byte** desde las filas del espejo, que sigue siendo
la autoridad. Y se **verifica** contra el punto de control, que **sobrevive** a ese escenario porque vive en el volumen
`keyring` (`platform/config.security_journal_checkpoint_directory`); si no cuadra, **fallo cerrado sin escribir nada**.

La diferencia que conviene no aplanar: una línea que **nace** en el fichero existe sin pasar por el espejo; una línea
**reconstruida** ya estaba en el espejo y vuelve al fichero. La primera necesita la excepción; la segunda no.

**Y no es un agujero de autoridad:** el digest que se supera tiene que ser el de un `user_deleted` que devuelve
`read_effective_records`, o sea del diario cuya **cadena de hashes** se valida en ese mismo camino, que para este
propósito es una autoridad más fuerte que una tabla de la base restaurada —ella no tiene esos tombstones—.

> **TRES CORRECCIONES de esta decisión (2026-11-25, auditoría de P9). Las tres frases las escribí yo el mismo día y
> las tres prometían más que el código:**
>
> 1. **Decía «sólo `tombstones_overridden`» y son DOS tipos.** El `user_disabled` que impone D-93 va por la misma vía,
>    y lo añadió el mismo diff que escribió esta decisión.
> 2. **Decía «el diario verificado —encadenado por hash **y con su punto de control**—», y el punto de control NO se
>    verifica en el camino de la orden**: `read_effective_records` sólo llama a `validate_chain`. La firma se
>    comprueba después, al arrancar `api`. Consecuencia medida: un diario manipulado —la cadena de hashes la
>    recalcula cualquiera con escritura en el fichero— le presentaría a la orden `user_deleted` falsos, y `api`
>    rechazaría arrancar luego. O sea **confusión y arranque denegado, no resurrección autorizada**. La frase se
>    acota a la cadena, que es lo que de verdad se comprueba ahí.
> 3. **«Sólo desde la orden de consola» era convención, no mecanismo.** `stage` aceptaba ese tipo —sólo validaba la
>    pertenencia al catálogo—, así que cualquier código del proceso podía anular un borrado sin bandera, sin
>    `instance_id` y sin servicios parados. **No había ningún llamador, medido**, pero el invariante lo crea esta
>    decisión. Se cierra con un fallo cerrado en `stage` para ese tipo y una prueba de arquitectura que fija quiénes
>    pueden llamar a las dos funciones que escriben el fichero. **Ahora la frase es un mecanismo.**

**El coste que se acepta:** ADR-0039 §6 deja de ser «todo nace en el espejo» y pasa a tener **una** excepción
enumerada. Se acepta porque la alternativa no existe: no hay ningún punto del orden de la reconciliación en que el
espejo y el fichero estén al día **antes** del paso 1, que es cuando el override tiene que estar.

### 8. La cola **no autenticada** del diario: se detecta en el blanqueo, **no** en el arranque **[DECISIÓN, 2026-11-22]**

Sale de la auditoría de P5. El checkpoint firmado autentica el diario **hasta una generación G**. Sobre eso, dos
manipulaciones distintas, y la decisión no es la misma para las dos:

**a) Reescribir lo que ya está por debajo o en G: se cierra, y en el camino de escritura.** El defecto era que
`write_checkpoint` sólo se negaba si el checkpoint iba *por delante* de la cola, así que una cola reescrita con la
misma generación —o una reescritura por debajo de G seguida de un anexado legítimo— **se re-firmaba sola en menos
de 60 s** y el arranque siguiente la veía correcta. Ahora, antes de avanzar o sobrescribir, se comprueba que la
línea de la generación que el checkpoint vigente firmó **sigue teniendo su sha**; si no, no se escribe nada y se
registra como `error`. Implementado.

> **CORRECCIÓN (2026-11-22, misma jornada), de la auditoría de P5, que atacó este razonamiento en vez de
> revisarlo.** Lo escrito en (a) y (b) era **demasiado fuerte en (a) y demasiado general en (b)**, y las dos
> correcciones salen de hechos medidos:
>
> - **(a) promete una detección más temprana de la que hay.** El vaciado ata **sólo** la línea de G. Una línea
>   `k < G` reescrita con **su propio hash recalculado pero sin recalcular la cadena** rompe el `prev` de `k+1` y
>   **no** cambia el sha de G, así que el checkpoint avanza igual. No se acepta ninguna falsificación —
>   `validate_chain` la detecta en la exportación y en la reconciliación, que fallan cerradas— pero la detección
>   llega **en el uso**, no en la escritura. La frase correcta es: **se cierra para cadenas recalculadas; una
>   cadena rota se detecta al validarla.**
> - **(b) mezclaba dos ataques distintos, y uno SÍ se puede cerrar sin falso positivo.** Hay que separarlos:
>   - **Reescribir una línea de (G, cola] que TIENE fila en el espejo: se puede cerrar, y hay que cerrarlo.** El
>     discriminador no es por generaciones sino **por filas**: se reconstruye la línea desde su fila del espejo
>     —`_build_pending_line`, como ya hace `_require_row_is_in_file`— y se compara. Una base restaurada
>     **no tiene** esas filas y por tanto **no se comparan**: el falso positivo que motivó (b) **no existe** por
>     esta vía. Y las filas del espejo **nunca se borran** (medido: no hay ningún `DELETE FROM
>     security_journal_entry` en `src`).
>     **Y la ventana no es rara: la abren dos caminos legítimos de forma rutinaria.** Medido:
>     `owner_break_glass.py` y `user_deletion.py` llaman a `flush(...)` **sin callback**, así que anexan líneas
>     **sin** actualizar el checkpoint. El ataque concreto que esto deja abierto es **escalada de propiedad**, no
>     denegación de servicio: se reescribe la línea del break-glass para que el `owner_transferred` apunte al
>     digest del atacante, el arranque la ve `CORRECT` porque G no cambió, el vaciado la firma, y una restauración
>     posterior **reaplica el traspaso**.
>   - **Añadir una línea NUEVA por encima de G, sin fila en el espejo: sigue sin cerrarse**, y para ésta el
>     razonamiento de abajo **se mantiene entero**: es indistinguible de las líneas que una restauración legítima
>     deja por encima de su contador restaurado.
>
> O sea que la decisión original acertó para la mitad de «línea nueva» y era falsa para la mitad de «línea
> reescrita». Se implementa la segunda.

**b) Añadir líneas encadenadas POR ENCIMA de G: NO se convierte en negativa de arranque.** Con los servicios
parados, un atacante con escritura en el volumen `instance` puede anexar líneas forjadas tras G. El arranque no
rechaza un fichero por delante del espejo —a propósito: es la señal S2— y la compuerta lanza la reconciliación, que
las reaplica. El checkpoint **sabe** que lo autenticado acaba en G y hoy no usa ese dato.

Se descarta convertirlo en un veredicto que niegue el arranque, y el motivo es un **falso positivo sin salida**:
una base restaurada de una copia antigua **con el checkpoint legítimamente atrasado** (fichero en 100, checkpoint
en 98, espejo restaurado a 50) cumpliría la condición. Saltaría en la **fase 1**, o sea **tapando la compuerta de
restauración**, que es exactamente lo que el docstring de S4 prohíbe («no volver a meter ese rechazo»); y no
tendría arreglo desde dentro, porque el único que pone el checkpoint al día es el vaciado, que corre después.

La magnitud correcta, si se retoma, es `última_del_fichero > max(G, contador_del_espejo)` —las líneas que **no
autentica nadie**—, que cierra el falso negativo pero **no** el solape «retraso + restauración». Así que el
intercambio real es *bloquear una restauración legítima* frente a *reaplicar líneas sin autenticar*, y mientras no
se decida ese intercambio el riesgo queda **dentro de H7**, cuya barrera declarada ya es el acceso de escritura al
volumen `instance`. Si algún día se implementa, el sitio es **donde ya se trata S2** —la compuerta o la
reconciliación, que tienen `failed_step` y auditoría— y no una negativa muda en el arranque.

**Y la política de un checkpoint ausente o inverificable: se registra como `error`, no niega el arranque.** El
argumento con el que se justificó primero era **falso** y queda corregido: no hace falta la clave maestra para
plantar uno, porque la clave puede venir en línea o de un fichero de cualquier ruta mientras el checkpoint va
siempre al directorio que fija `security_journal_checkpoint_directory`, que entonces puede contener **sólo** el
checkpoint. La barrera real es el acceso de escritura a ese volumen. El motivo válido es otro: negar el arranque
**no tendría salida**, porque la orden que reconstruiría el diario desde el espejo es de **P9**. El fichero
inverificable **se aparta en vez de pisarse**, para no destruir la prueba.
~~**Revisit trigger:** al cerrar **P9**, esta decisión y la de (b) se vuelven a mirar con la orden de recuperación ya
disponible.~~

> **REVISIÓN CUMPLIDA (2026-11-30).** Las dos mitades se miraron con las órdenes de P9 ya escritas, y el resultado
> no es el que el trigger esperaba:
>
> - **El punto de control ausente o inverificable sigue sin negar el arranque (D-405, cerrada).** El motivo original
>   —«no habría salida»— caducó al existir la orden, pero al medirla **no cubre este caso**: `journal
>   rebuild-from-db` y `journal import-from-backup` **exigen que el diario esté perdido**
>   (`require_journal_is_lost`), y aquí el diario está bueno y lo que falta es el punto de control. Y hay un motivo
>   nuevo más contundente: negar el arranque sería un **bloqueo circular**, porque el único que repone el punto de
>   control es el **vaciado**, que sólo corre con `api` arriba. No es un intercambio, es un interbloqueo. La
>   política se mantiene **con otro fundamento**, y la barrera declarada sigue siendo el acceso de escritura a ese
>   volumen.
> - **La cola que nadie firma, (b): se mide antes de decidir (D-406).** El intercambio es *bloquear una restauración
>   legítima* frente a *reaplicar líneas sin firmar*, y el lado del falso positivo **no está medido**. Queda por
>   medir en qué casos legítimos el diario va por delante **tanto** del punto de control **como** del contador del
>   espejo. El sitio, si se cierra, ya está decidido arriba y no se vuelve a discutir: **la reconciliación**, nunca
>   el arranque.

## Registros que esta decisión obliga a tocar

No se implementan aquí; se nombran para que ninguna pieza los olvide.

- **`docs/specifications/advisory-lock-keys.md`:** entra la **clave 15**, «Pasada de copia de seguridad», `objid` 0
  (global), *lock de sesión* no bloqueante, propietario `api`. Excepción justificada a la regla 2 por el mismo motivo
  que la clave 6 (dura minutos). La reconciliación **no** necesita clave nueva: §8.4 paso 0 se reclama con
  `SELECT … FOR UPDATE` sobre la fila única de `restore_reconciliation`.
- **Guardianes de enums (mejoras §59):** los eventos de auditoría nuevos (copia iniciada, completada y fallida;
  reconciliación de restauración; reconstrucción del diario; restauración histórica) y el tipo de diario nuevo
  `external_account_unlinked`, cuya migración amplía el `CHECK` de 0056 y debe declararlo como **tupla literal** con
  el nombre que busca la prueba de arquitectura (`.claude/rules/server.md`).
- **Permiso:** no se añade uno nuevo. «Back up now» y la ficha de Almacenamiento usan el permiso de administración de
  instancia que ya existe. Si al implementar P7/P8 resulta que hace falta uno propio, pasa por los guardianes.
- **`MeloraServer/tests/integration/test_owner_bootstrap.py`:** `restore_reconciliation` y la tabla de pasadas de
  copia se diseñan **sin** FK hacia `app_user` (quién pidió la copia vive en `audit_event`), así que no entran en el
  `TRUNCATE`. Si alguna pieza acaba añadiendo esa FK, **tiene que entrar**, porque esa prueba falla a propósito
  cuando falta.
- **Variables nuevas de compose/`.env`:** `MELORA_DB_BACKUP_PASSWORD` y `MELORA_BACKUP_HOST_PATH`.

## Lo que este ADR reporta a ADR-0004

No se reabre nada de §6.1 ni §8; se señalan incoherencias con lo que **se construyó**, para enmendarlas cuando M25
esté cerrado:

1. **§8.4 dice que la reconciliación corre con `melora_app`**, y lo medido (hecho 8) demuestra que con ese rol **no
   puede** ejecutar sus pasos 3 y 5. Corre con `melora_owner` en la fase de preparación (punto 6.1).
2. **§8.1 con D-253 deja los avatares fuera de la copia** (hecho 14), y son `UserPrivateState`. La regla de copia
   pasa a ser `artwork/**/original.*` **más** `artwork/avatars/**`.
3. **§8.2 dice que una restauración sustituye «exactamente dos cosas»** (la base y `/data/media`), pero §8.1 incluye
   los originales de `artwork`, que viven en su propio volumen. Son **tres**.
4. **§8.7 dice que el truncamiento de la cola del diario «no es detectable»**, y el checkpoint firmado de D-90 lo
   detecta desde M24a. La fila debe pasar a «detectable por el checkpoint; indetectable si se pierden los dos».
5. **D-94 pone la revocación de sesiones en la fase 4, antes de la reconciliación; §8.4 la pone en el paso 4, dentro
   de la fase A.** Este ADR asume §8.4 (dentro de la fase A, transaccional con la contención) y lo anota como
   divergencia a resolver.
6. **D-94 paso 7 exige «exactamente un Owner» dentro de la reconciliación**, y el punto 5.7 lo mueve a **después del
   bootstrap del Owner**, que es el único mecanismo capaz de restablecerlo.
7. **RESUELTO (2026-11-21).** ADR-0004 §8 abre con una tabla de mapeo entre su vocabulario y el de la
   implementación, en vez de reescribir el texto de la decisión. La auditoría de P4 volvió a encontrar esta misma
   deriva por su cuenta (BAJA-6), lo que confirma que un catálogo de divergencias sin cerrar se vuelve a descubrir.
   **Vocabulario y rutas obsoletas:** §8.x y §7.1 siguen hablando de `deletion_generation` y
   `tombstone_journal_entry`, renombrados por ADR-0039 §6 a `journal_generation` y `security_journal_entry`; y §8.2
   da la ruta `/data/instance/security-journal/journal.jsonl`, que **no existe**: la real es
   `/data/instance/journal.jsonl` (hecho 13).
8. **§8.7 describe `rebuild-from-db` como reconstrucción «desde `user_tombstone` y `tombstone_journal_entry`».** El
   espejo real reconstruye **los nueve tipos** byte a byte (hecho 7), así que la orden es más potente de lo que
   ADR-0004 promete. A cambio necesita un camino de anexado nuevo en el escritor (punto 6.4).
9. **§8.2 justifica que el diario no caduque «porque con copias delegadas Melora no sabe cuál es la copia más
   antigua».** Con D-382 ya lo sabe; este ADR **mantiene** la no caducidad por prudencia, no por desconocimiento. El
   motivo escrito en §8.2 ha dejado de ser cierto.
10. **§8.8 dice que la reconciliación no borra artwork.** Sigue valiendo para el artwork de la pool, pero los
    avatares son privados y la purga de un usuario **sí** debe eliminar su fichero de `artwork/avatars/`; conviene
    que §8.8 lo diga para que no se lea como una exención.
11. **§8.1 dice que entra en la copia «todo `UserPrivateState`» y nombra «invitaciones como hash».** D-389
    (2026-11-20) **excluye los datos** de `session`, `refresh_token`, `credential_reset` e `invitation`: la
    estructura se mantiene, las filas no. §8.1 debe recoger la excepción, con su motivo — una restauración
    detectada ya revoca sesiones (D-89) e invitaciones (D-385), y excluirlas cubre además el caso en que la
    restauración pase **inadvertida** (límite honesto de §8.3), que ninguna de las dos fichas cubre.
12. **§6.1 regla 5 se tradujo a un manifiesto con dos escalares, y tiene que ser dos conjuntos.** La regla habla de
    *«qué versiones del llavero debe conservar»* el operador, y la regla 6 prohíbe destruir una versión que una
    copia retenida necesite: en cuanto una rotación deja filas en **dos** versiones, un escalar no puede expresarlo.
    Corregido en `m25-backup.md` antes de escribir P2b, con `manifest_version` **todavía en 1** porque no se ha
    escrito ningún manifiesto. No es una incoherencia de ADR-0004: es que el esquema derivado de él estaba mal.

## Rationale

La decisión que arrastra a las demás es **quién ejecuta la copia**, y lo que la cierra no es una preferencia de
diseño: es que ningún contenedor tiene el socket de Docker y que `api` es el único proceso que ve a la vez `artwork`,
`instance` en escritura, el llavero y el escritor único del diario. Elegir `api` elimina de golpe el disparador entre
procesos, el vaciado remoto del diario y un contenedor más. Lo único que añade es un cliente de `pg_dump` en la
imagen y una credencial de lectura total, que es el precio honesto de D-382: una copia que Melora gestiona tiene que
poder leerlo todo.

La segunda es que **la mitad de §8.4 no se podía ejecutar con el rol que §8.4 nombra**. Mirar los `REVOKE` y no sólo
los `GRANT` cambió dos decisiones: la reconciliación corre como `melora_owner` en la fase de preparación, y no hace
falta inventar ninguna función privilegiada. Y el choque entre R-1 y el paso 8 se deshace al ver la forma del
espejo: **reproducir** el diario fila a fila cumple R-1 literalmente y convierte el paso 8 en una aserción, con lo
que no se abre, en el camino de restauración, el agujero que P1 existe para cerrar. Como P1 es la primera pieza,
saberlo ahora es la diferencia entre escribir su disparador bien a la primera o reescribirlo.

La tercera es que la reaplicación del diario **no es una secuencia de entradas sino un pliegue por dimensiones**, y
que **dos de esas dimensiones no son estados sino hechos**: aplicar `credential_changed` sin acotarlo a lo posterior
al volcado habría forzado un cambio de contraseña a media instancia en cada restauración. ADR-0039 §6 preparó el
terreno guardando el estado completo; lo que faltaba era distinguir qué dimensiones son estado y cuáles no.

## Consequences

### Positivas

- D-382 queda implementable sin añadir ningún servicio: una imagen con un binario más y un volumen más.
- P1 se puede escribir ya, sabiendo qué patrón tiene que admitir, sin excepciones por rol ni funciones privilegiadas
  nuevas.
- El desfase de §8.4 queda cerrado **antes** de encargar P4, que es lo que pedía el riesgo 3 de la especificación, e
  incluye un bloqueo real que la especificación no había visto (el rol).
- Una exportación del diario pasa a ser verificable con el llavero del owner aunque el checkpoint no viaje, y el
  escenario 3 deja de ser un acto de fe.
- `rebuild-from-db` resulta más potente de lo prometido: recupera los nueve tipos sin pérdida.
- Los avatares dejan de perderse en cada restauración (hoy no hay ninguno, así que es prevención, no reparación).

### Trade-offs

- **`api` tiene una credencial de lectura total de la base.** Mitigado: sin escritura, sin `TRIGGER`, sin `ALTER`,
  contraseña propia, invisible para el worker. No mitigado: quien comprometa `api` lee todo.
- **La imagen de `api` crece** con `postgresql-client` 16, y una pasada de ~1,26 GB consume CPU, disco y tiempo en el
  mismo contenedor que sirve tráfico. La clave 15 evita que dos réplicas coincidan, no que una pasada moleste. Si
  molesta, la salida es el servicio propio que aquí se descartó.
- **El destino lleva datos personales en claro.** Es inherente a un volcado lógico; cifrarlo queda fuera de M25.
- **Restaurar sigue siendo cosa del anfitrión**: ni API ni pantalla, porque el prototipo no las dibuja y porque la
  autoridad es de quien controla el `.env` y el llavero.
- **Si el diario deja la instancia sin Owner, el Owner que sobrevive es una cuenta nueva del `.env`**, no la que el
  diario señalaba (punto 5.7). Es una pérdida de fidelidad asumida, no un fallo.
- **La prueba de verdad exige parar sus servicios.** Se planifica con él; el viaje de ida y vuelta se ensaya en un
  proyecto de compose aparte con volúmenes propios.

## Qué queda abierto

1. **Permisos del destino en un *bind* de Windows** (punto 3). Suposición, no decisión.
2. **`pg_dump --snapshot` con `melora_backup`** (punto 4). Si no vale, se leen H_b y la revisión del propio volcado.
3. **El disparador de P1 y el `UPDATE` de `journaled_at` en la misma transacción** (punto 6.3). Se mide con la propia
   migración de P1.
4. **Los tres estados del checkpoint al arrancar** (punto 7.8), pendientes de la medición 1.
5. **Retención de copias** (cuántas se guardan y con qué política): la fija P7.
6. **Cifrado del artefacto y destino remoto**: fuera de M25, sin decisión tomada.

Cerradas durante la redacción de este ADR, y por eso **no** están arriba: la ruta real del diario (hecho 13), si el
bootstrap promueve o crea (hecho 15), qué puede escribir de verdad `melora_app` (hecho 8) y si los avatares entran en
la copia (hecho 14).

## Validation / revisit trigger

**Nota del orquestador (2026-11-19):** las mediciones 1 a 4 de esta tabla **ya están hechas**. Este ADR se redactó
en paralelo con un encargo que decía que estaban pendientes, así que las dejó abiertas; se cierran aquí con el
resultado medido, y el detalle está en `m25-backup.md` §4. **Todas se hicieron en bases de usar y tirar, nunca en
`melora`**, con guarda del nombre de la base antes de cada escritura, y los volcados borrados al terminar.

| # | Qué medir | Qué decisión desbloquea | estado |
|---|---|---|---|
| 1 | Si el arranque tolera un checkpoint más antiguo o más nuevo que la cola, y qué hace | punto 7.8 | **MEDIDO: al arrancar no se lee.** `_read_valid_checkpoint` sólo lo usa `write_checkpoint` para no retroceder, y un checkpoint adelantado deja un `warning` cada 60 s. O sea que hoy el truncado de la cola es indetectable, tal como dice este ADR |
| 2 | Que un volcado con `alembic_version` antiguo llega a `head` sin intervención | punto 7.9 | **MEDIDO: sí.** Una copia bajada a `0071`, volcada y restaurada en otra base llegó a `0074` en 0,2 s sin intervención |
| 3 | Cuánto tarda de verdad un volcado y una restauración (~213 MB de base, ~972 MB de ficheros) | ventana nocturna y plazo de la pasada (P7) | **MEDIDO a medias.** Volcado de `melora`: **1 s y 1,48 MB**; restauración en limpio: 3-4 s, cero avisos. **Los ~972 MB de ficheros siguen sin medir**, y son el 99,8 % del peso: la ventana nocturna la decide eso, no el volcado |
| 4 | Que hoy restaurar deja el servidor sin arrancar (hecho 5, medido por lectura; falta verlo ocurrir) | línea base de P4 | **VISTO.** Con el espejo real (generación 45) arranca; con el espejo una generación por detrás, `verify_journal_against_mirror` lanza «el diario va por delante del espejo (base restaurada de una copia anterior); no se arranca» |
| 5 | Que el disparador de P1 admite bump → insert `NULL` → update en la misma transacción | punto 6.3, y con él la forma de P1 | **MEDIDO: sí**, tres generaciones seguidas en una sola transacción con los tres disparadores puestos, **sin ninguna excepción por rol**. Por eso el paso 8 de ADR-0004 §8.4 pasa de asignación a **aserción**. P1 entregada como migración 0075 (`33f032fe`, `a1566b60`), batería de integración completa **3142 verdes, salida 0**. **Repetida tras la enmienda `6f27aafc`: los mismos 3142 verdes, 1 saltada, salida 0, en 2 h 12 min 43 s** — recuento idéntico, que era la comprobación buscada, porque ninguna prueba se añadió ni se quitó |
| 6 | Que los modos `0700`/`0600` se cumplen en el destino del anfitrión del owner | punto 3 | **parcialmente resuelto por diseño, y el resto sigue pendiente.** La imagen crea `/backups` con `0700` y propiedad de `melora`, lo que **manda en el volumen gestionado por Docker**; en un destino del anfitrión los permisos son los de esa carpeta y el `chmod` de la imagen es inerte. El `0600` de los ficheros **no** lo da el despliegue: es requisito de P2b. Lo que queda por **medir** es sólo el caso del *bind* en Windows. **La mitad del volumen gestionado pasa de diseño a medición (2026-11-20):** con la imagen ya horneada, `docker compose run --rm --no-deps --entrypoint bash api` creó el volumen `meloraserver_backups` **vacío en ese instante** y dentro `stat` dio `melora:melora 700`, o sea que heredó propiedad y modo del directorio de la imagen tal como se suponía. En la misma ejecución: `pg_dump` **17.12** (≥ 16.15 del servidor) e `id` = `uid=999(melora) gid=999(melora)` |
| 7 | Qué hace la restauración con un volcado **más nuevo** que el código de la imagen | el mensaje de la negativa del punto 7.9 | **pendiente** (añadida al medir la 2: lo comprobado es sólo hacia delante) |
| 8 | Que `pg_dump` 16 acepta `--snapshot` con nuestra invocación y otra sesión manteniendo la transacción exportadora (suposición del punto 4) | el manifiesto coherente con el volcado, pieza P2b | **MEDIDO: aceptado.** `pg_dump -Fc --snapshot=0000000A-0001BCC0-1` escribió 469 033 bytes de `melora_ci` con la instantánea exportada por otra sesión. Y la mitad del privilegio también: un rol **sin** superusuario (`SET ROLE melora_app`, `is_superuser=off`) **puede** ejecutar `pg_export_snapshot()`. O sea que la alternativa de leer los dos valores del propio volcado **no hace falta** |
| 9 | Que el DDL del rol de copia del punto 1 es válido y da exactamente lo que dice | pieza P2a | **MEDIDO en una transacción deshecha** (los roles son globales al clúster, así que no se creó nada en la instancia del owner; tras el `ROLLBACK`, 0 filas): `GRANT pg_read_all_data` da `SELECT` sobre `app_user` y sobre `security_journal_entry`, **y nada de `INSERT` ni `UPDATE`**; el rol queda `rolsuper=false`, `rolcreaterole=false`, `rolbypassrls=false`. **Y no hay ninguna tabla con RLS** en `melora` (0 de 0), así que `pg_read_all_data` basta: la preocupación de que RLS no se salta no aplica. **Esta fila describe lo que se midió entonces, no la decisión vigente: `pg_read_all_data` quedó descartado ese mismo día (punto 1 y medición 12) por alcanzar `pg_authid.rolpassword`.** Lo que sigue siendo válido de ella es la mitad de abajo: el rol no escribe, y no hay RLS |
| 11 | Qué versión de cliente de PostgreSQL ofrece de verdad la imagen base | punto 1, pieza P2a | **MEDIDO: el 17, y el 16 no está.** `python:3.12-slim` es ya Debian **trixie** (13.7) y su `postgresql-client` es **17+278**; `postgresql-client-16` no existe en sus repositorios. Como `pg_dump` debe ser **≥** el servidor, 17 contra 16.15 vale y es mejor que forzar el 16 añadiendo PGDG a la imagen expuesta a la red. La decisión pasa a «cliente ≥ servidor» |
| 10 | Quién puede crear el rol, dado que la migración no puede | pieza P2a | **MEDIDO contra el clúster: `melora_owner` tiene `rolsuper=false` y `rolcreaterole=false`**, así que **ninguna migración puede crear el rol**. El camino es el script de inicialización, que corre como `postgres` (superusuario) y **es idempotente a propósito**: `docker compose exec postgres bash /docker-entrypoint-initdb.d/01-init-roles.sh`. P2a es por tanto **un paso de operador**, no una migración, y el owner tendrá que añadir `MELORA_DB_BACKUP_PASSWORD` a su `.env` |
| 12 | Cuál es la superficie real que tiene que cubrir el `GRANT`, ahora que `pg_read_all_data` está descartado | la lista exacta de la migración 0076 | **MEDIDO contra `melora_ci` (2026-11-20): 78 tablas y 3 secuencias en `public`, ninguna vista ni vista materializada, y las 81 son propiedad de `melora_owner`** — cero objetos de otro propietario. Por eso `GRANT SELECT ON ALL TABLES/SEQUENCES IN SCHEMA public`, emitido por `melora_owner`, cubre **todo** lo que hay, y `ALTER DEFAULT PRIVILEGES FOR ROLE melora_owner` cubre lo que llegue. **Y ninguna tabla tiene `relrowsecurity`**, así que un `pg_dump` con rol no superusuario y sin `BYPASSRLS` no tropieza |
| 13 | Si el rol se puede crear antes de que el owner ponga la contraseña, usando una temporal | **el orden de los pasos**, y resultó que no | **MEDIDO leyendo el helper: no, y habría plantado una trampa.** `create_role` crea con `WHERE NOT EXISTS`, o sea que es idempotente **para la existencia pero no rota la contraseña**: un rol creado con una contraseña temporal se quedaría con ella para siempre, el valor del `.env` del owner nunca coincidiría, y el fallo saldría mucho después como error de autenticación durante la copia, lejos de la causa. **Consecuencia: el rol no se crea hasta que la línea del `.env` exista.** La rotación de la contraseña de un rol es trabajo aparte (anotado en mejoras) |
| 14 | Que la lista de `GRANT` del punto 1 **baste** para volcar, ahora que no hay `pg_read_all_data` | pieza P2b: si faltara algo, se descubriría al escribir el volcado | **MEDIDO por ejecución con la 0076 aplicada (2026-11-20). `pg_dump -U melora_backup -d melora_ci -Fc`: salida 0, 475 983 bytes, cero avisos.** Es la comprobación que `has_table_privilege` **no** da: que no falte ningún objeto. Además, de las **78 tablas y 3 secuencias**, **0 sin `SELECT`**; `USAGE` sobre `public` presente (lo tiene `PUBLIC` desde siempre, no hizo falta concederlo); `INSERT`/`UPDATE` siguen en `false`. Hecho con el cliente 16 del contenedor de `postgres` por el socket local, que es lo que permitió probarlo **sin manejar la contraseña del owner**; la suficiencia de privilegios es del servidor, así que no depende de la versión del cliente, y la del camino real (el 17 de `api`) está en la medición 6 |
| 15 | Que los `ALTER DEFAULT PRIVILEGES` alcanzan de verdad a una tabla **futura**, que es la mitad del valor de la 0076 | el riesgo de que la copia se degrade en silencio al crecer el esquema | **MEDIDO en una transacción deshecha:** una tabla y una secuencia creadas como `melora_owner` dieron `SELECT` = `true` e `INSERT` = `false` para `melora_backup` **desde su creación**, sin conceder nada; tras el `ROLLBACK`, 0 objetos. Sin esto, la primera tabla de una migración futura nacería ilegible y la copia quedaría incompleta **sin que nada fallara a la vista** |
| 16 | Si `melora_backup` puede **ejecutar** alguna función, que sería la vía de escalada clásica de un rol de sólo lectura | el apartado de escalada de la auditoría | **MEDIDO, y el resultado no es el que la auditoría predijo.** Ella esperaba **0** funciones ejecutables por lectura de las migraciones; el catálogo dice **38**. Pero la conclusión se sostiene: **`SECURITY DEFINER` ejecutables = 0**, que es lo único que escala. De las 38, **35 son de extensión** (`pg_trgm`, `unaccent`, que la 0001 instala en `public`), ejecutables por `PUBLIC` en cualquier instalación de PostgreSQL; las otras tres son `audit_event_stamp_on_insert` (devuelve `trigger`, no se puede invocar), `confidence_rank` e `immutable_unaccent`, funciones puras. **Corolario para quien vigile esto:** la aserción correcta es «**0 `SECURITY DEFINER` ejecutables**», no «0 ejecutables» — esta última daría 38 para siempre y empujaría a revocar permisos de extensión, que rompería la aplicación |
| 17 | Qué imprimía de verdad la contraseña en el script: `\gexec` o el `;` | la exactitud del comentario de `01-init-roles.sh`, y cuál es el arreglo estrecho | **MEDIDO: el `;`, no `\gexec`.** Con `SELECT format(…);` seguido de `\gexec`, psql imprime el resultado del `SELECT` —la sentencia entera con la clave— **y además la ejecuta** (o sea que la consulta corre **dos veces**). **Sin** el `;`, sólo con `\gexec`, no se imprime la sentencia generada. Así que el arreglo del 2026-11-19 (`\o /dev/null`) funciona, pero su comentario atribuía la fuga al mecanismo equivocado, y un comentario que señala la causa falsa es lo que hace que el próximo quite la protección creyéndola innecesaria. El arreglo estrecho es **quitar el `;`** |
| 18 | Que la rama de **creación** de `create_role` con `\getenv` fija la contraseña de verdad | el endurecimiento del script, cuya rama de creación no se ejecuta nunca en este clúster porque los cuatro roles ya existen | **MEDIDO de punta a punta con un rol de pega (creado y borrado; 0 restantes).** El bloque exacto del script creó el rol con **salida 0 y sin imprimir nada**, y `pg_authid.rolpassword` quedó con un verificador `SCRAM-SHA-256$`. **Y la prueba que de verdad cuenta, la autenticación:** desde un contenedor de la imagen nueva, por red, la clave buena **autentica** y la equivocada se **rechaza** (`password authentication failed`). **Primer intento fallido y por qué importa:** probé la autenticación *dentro* del contenedor de `postgres` y la clave equivocada **también entraba** — `pg_hba.conf` tiene `trust` para el socket local y `127.0.0.1`, y sólo `scram-sha-256` para el resto. Una prueba de autenticación contra el socket local de este clúster **no prueba nada**: tiene que ir por red |
| 19 | Que la 0076 no rompe nada, con el recuento de pruebas cuadrado | `.claude/rules/server.md` exige la batería completa para toda pieza con migración, y un verde sin cuadrar el recuento no distingue «nada roto» de «pruebas perdidas» | **MEDIDO: 3152 pasan, 1 saltada, salida 0**, en **2 h 11 min 49 s** (2026-11-20), cero `FAILED` y cero `ERROR`. **3152 = 3142 + las 10 pruebas nuevas**, contadas aparte con `--collect-only`: cero regresiones y ninguna prueba perdida. **Dos límites de esta medición, por si alguien la cita como más amplia de lo que es:** se lanzó **antes** del endurecimiento del script (`d8405cba`) y de la prueba de arquitectura (`1d4fc3c0`), ninguno de los dos en `tests/integration`; y `melora_ci` **ya estaba en `head`**, así que lo que la batería mide es el **estado del clúster**, no el fichero de migración — una 0076 vaciada la pasaría igual, y de ahí que la prueba de arquitectura no sea un extra sino la que cubre ese hueco |
| 20 | La mecánica de la consulta endurecida de §67 puntos 1-3, antes de encargarla | un encargo con una consulta inventada vuelve con la consulta reventada, y el agente gasta sus turnos descubriendo lo que yo puedo medir en tres minutos | **MEDIDO, y mató mi propio atajo.** (a) `ALTER DEFAULT PRIVILEGES … ON TABLES` **sí alcanza** a vistas (`'v'`) y vistas materializadas (`'m'`): las dos nacieron con `SELECT` = `true` sin conceder nada, en transacción deshecha, 0 objetos restantes — eso cierra la pregunta abierta del punto 2. (b) `has_any_column_privilege` acepta **sólo** `SELECT, INSERT, UPDATE, REFERENCES`; con `DELETE`, `TRUNCATE` o `TRIGGER` da `unrecognized privilege type`, **no `false`**. (c) **Las secuencias necesitan rama propia:** `has_table_privilege(secuencia,'USAGE')` da error, y `has_sequence_privilege(tabla,…)` también (`WrongObjectType`), así que el `CASE` por `relkind` es obligatorio **en las dos direcciones** y no vale confiar en el cortocircuito del `OR`. Yo había concluido que un solo recorrido valía porque `has_table_privilege(secuencia,'INSERT')` devuelve `false` sin error — cierto, pero **vacuo**: en una secuencia escribir es `USAGE`/`UPDATE`. (d) Las tres funciones **aceptan listas separadas por comas**, o sea una llamada y no seis. (e) La consulta candidata completa devuelve **0 filas** hoy, sin error |
| 21 | Qué migraciones lleva de verdad la imagen de `api` ya horneada | el paso 7 del relevo, que es lo que se le dice al owner que va a entrar en su base | **MEDIDO mirando dentro de la imagen: 75 migraciones, la última la 0075. La 0076 NO está.** El documento de relevo afirmaba que «la imagen ya está horneada con las dos» y **era falso**: se horneó antes de que la 0076 existiera. La 0075 de dentro **sí** es la enmendada (`BEFORE UPDATE ON`, cero `BEFORE UPDATE OF`, idéntica al árbol). **Lección general:** un «ya está hecho» sobre un artefacto **construido** caduca en cuanto se escribe código nuevo, y la comprobación barata es listar las migraciones dentro de la imagen con `docker compose run --rm --no-deps`, que no recrea el contenedor en marcha |
| 22 | Que las aserciones de §67 puntos 8, 9 y 14 **discriminan**, probado con mutaciones de superusuario | son aserciones sobre el **rol**, que es un objeto **global al clúster** donde también vive `melora`: una mutación mal deshecha dejaría el rol de copia real elevado | **MEDIDO por mí, no delegado, y por ese motivo exacto.** Las tres mutaciones fueron dentro de un `BEGIN … ROLLBACK` como `postgres`, y las tres se deshicieron limpias. (a) **Punto 8:** `has_column_privilege('melora_backup','pg_authid','rolpassword','SELECT')` da `f`; con `GRANT SELECT ON pg_authid` pasa a `t`; tras el `ROLLBACK`, `f`. Así que la aserción ata el hallazgo **real** de 2026-11-19, no el proxy de la pertenencia a `pg_read_all_data`. (b) **Punto 9:** `login=t, super=f, createrole=f, bypassrls=f`; con `ALTER ROLE … BYPASSRLS CREATEROLE` los dos pasan a `t`; tras el `ROLLBACK`, a `f`. **De paso queda medido que `ALTER ROLE` es transaccional**, que es lo que hace segura esta forma de probar. (c) **Punto 14, mitad de ida:** las entradas de `pg_default_acl` para `melora_backup` son exactamente **dos** —`(public, 'S', melora_owner, SELECT)` y `(public, 'r', melora_owner, SELECT)`, leídas con `aclexplode` y filtradas **por rol**, no con un `count(*)` sobre la tabla entera—; con un `ALTER DEFAULT PRIVILEGES … GRANT UPDATE ON TABLES` aparece una tercera, `('r','UPDATE')`, y tras el `ROLLBACK` vuelven a ser dos. **Aviso de método:** mi primer guarda era `CASE WHEN current_database() <> 'melora_ci' THEN 1/0 END` y **abortó con «division by zero» estando en la base correcta**, porque PostgreSQL **pliega la constante en planificación** aunque el `CASE` no tome esa rama. La forma que sí funciona es `SELECT 1/(current_database() = 'melora_ci')::int`, porque `current_database()` es *stable* y no se pliega |
| 23 | Que **el fichero** `01-init-roles.sh` funciona entero, no una réplica de su bloque `psql` | **ninguna prueba ejecuta ese script**, y desde su endurecimiento no se había ejecutado completo ni una vez: lo verificado el 2026-11-20 por la mañana fue una **copia** del bloque, con el `psql` en la columna 0 mientras el real va indentado con espacios dentro de un `<<-` y dentro de un `$( … )` | **MEDIDO sobre un clúster desechable** (contenedor `postgres:16-alpine` **fuera del compose**, sin puerto publicado, con valores de pega y el directorio de init montado en sólo lectura; borrado después con `docker rm -f -v`, 0 restantes). **Primer arranque:** las cuatro líneas «creado», **cero contraseñas en `docker logs`** (`grep -c` = 0), los cuatro roles con verificador `SCRAM-SHA-256$` y `super=false`, la base creada, `CONNECT` concedido a `melora_backup` y los dos `timeout` del worker puestos. **Reejecución por `exec` con contraseñas DISTINTAS:** las cuatro líneas «ya existía (contraseña sin cambios)» y **cero** apariciones de las claves nuevas — o sea que la señal dice la verdad y concuerda con la medición 13. **Fragilidad encontrada de paso:** la reejecución **depende de que `POSTGRES_USER` esté en el entorno del contenedor**, y la imagen no lo garantiza (su *entrypoint* lo asume sólo dentro de su propio proceso); con el compose sí está, porque lo fija explícitamente desde `MELORA_DB_SUPERUSER_USER`. Mi primer intento falló con `POSTGRES_USER: unbound variable`, y era **mi montaje**, no el script |
| 24 | Que la prueba de los `GRANT` convive con las que hacen `downgrade`, en vez de suponerlo | la prueba de lectura ahora recorre **todos** los esquemas, y un rojo por interferencia aparecería **dos horas** dentro de la próxima batería | **MEDIDO por ejecución, no razonado:** los **16** ficheros de `tests/integration` que usan `downgrade` corridos **junto** al de los `GRANT` en una sola invocación de pytest → **129 pasan, salida 0**, en 3 min 51 s. Y con `grep -i` (el primero que hice era sensible a mayúsculas y se habría dejado `create_all` y las vistas): **ninguna** otra prueba hace `CREATE SCHEMA`, `CREATE TABLE`, `CREATE VIEW`, `CREATE MATERIALIZED VIEW` ni `create_all`. El *fixture* `autouse` del fichero hace `apply_migrations()` antes de cada prueba, así que se recupera de cualquier `downgrade` ajeno |
| 25 | Si el `melora_owner` **literal** de la 0076 falla ruidosamente o es un no-op silencioso, que es lo que decide su gravedad | la auditoría de cierre de P2a lo reportó (B6) afirmando que «no fallan, simplemente no hacen nada», y eso sería copias incompletas sin aviso | **MEDIDO en una transacción deshecha sobre `melora_ci`, y la auditoría se equivoca: FALLA RUIDOSAMENTE.** `ALTER DEFAULT PRIVILEGES FOR ROLE <rol que no existe>` da `UndefinedObjectError: role "…" does not exist`, o sea *fail-closed*: `api` no arrancaría. El no-op silencioso sólo ocurriría si existiera un rol llamado `melora_owner` que **no** fuera el que migra, que no es una configuración plausible. **Y la segunda medición cambia el arreglo:** `melora_app` está **literal dentro de SQL ejecutado** en las migraciones 0067, 0068 y 0069 (`GRANT … TO melora_app`), así que el literal de la 0076 es **coherente con el resto del proyecto**, no una excepción. La incoherencia real es otra y es anterior a M25: `README.md` y `load_settings` presentan `MELORA_DB_OWNER_USER`/`APP`/`WORKER` como configurables cuando el SQL los fija. **Decisión: la 0076 no se toca**; los pendientes de esta zona (el `GRANT USAGE ON SCHEMA public` de improvements §67.4 y la mitigación de §65.1) se agrupan en la migración que M25 **ya tiene planificada** para el tipo `external_account_unlinked`, que la 0056 dejó fuera a propósito. Eso ahorra una batería completa de 2 h 12 min |
| 26 | Qué `EXECUTE` tiene de verdad `melora_backup`, que es el agujero en el que coincidieron la revisión (M1) y la auditoría (B9) de forma independiente | la prueba se llama «cannot write anything» y recorría sólo `pg_class`; en este proyecto el camino de escritura canónico para un rol sin `INSERT`/`DELETE` es una función `SECURITY DEFINER` propiedad de `melora_owner`, y PostgreSQL concede `EXECUTE` a `PUBLIC` al crearla | **MEDIDO sobre `melora_ci` (sólo lectura), y corrige a los dos revisores.** `melora_backup` tiene `EXECUTE` sobre **38 de las 67** funciones, así que la aserción del revisor («ninguna función ejecutable») **estaría roja hoy**; filtrando por `p.prosecdef`, el valor es **0 de 23**, que es la versión del auditor y la única a la vez cierta y significativa — las 38 son de disparador e `IMMUTABLE`, que no dan escritura. **Control positivo medido en la misma pasada, que es lo que faltaba:** `melora_app` da **7** `SECURITY DEFINER` ejecutables y **59** objetos escribibles, donde el rol de copia da 0 y 0; o sea que los predicados saben decir «sí» y las aserciones no son vacuas. Esto se demuestra **sin mutar ningún rol**, que era la limitación de la batería anterior. Y `pg_auth_members` está **vacía** para los tres roles, lo que subsume la prueba de `pg_read_all_data` y cierra de paso el B5 de la auditoría (una instancia creada con el script viejo conservaría la pertenencia; en este clúster no hay ninguna) |

| 27 | Si la **rama de error** del script filtra la contraseña por el log del servidor, que la auditoría reportó (B1) marcándolo como **inferido** | el canal es `docker logs`, el mismo que `\getenv` y `\o /dev/null` existen para proteger, y encima persiste; un residuo reconocido en un comentario del propio fichero no es un residuo cerrado | **MEDIDO, y la auditoría acierta: la fuga es real.** Clúster desechable (`postgres:16-alpine` fuera del compose, sin puerto publicado, init montado en sólo lectura, `--rm`; 0 contenedores restantes) con la versión **anterior** del script extraída a un directorio del *scratchpad* con `git show`, y un `CREATE ROLE` forzado a fallar poniendo `MELORA_DB_APP_USER=pg_rol_reservado` (los nombres con prefijo `pg_` están reservados). Resultado: de las cuatro contraseñas de pega, la del rol que falla aparece **1 vez** y las otras tres **0**, en la línea `STATEMENT: CREATE ROLE pg_rol_reservado LOGIN PASSWORD '<clave>'` que PostgreSQL emite porque `log_min_error_statement` vale `error` por omisión. **Éste es el rojo del arreglo**; el verde se mide igual tras el cambio. Forzar el fallo con un nombre reservado tiene un efecto de paso útil: demuestra que **sin la validación de nombres del hallazgo B4 el init aborta**, o sea que el modo de fallo hoy es ruidoso |

| 28 | El **verde** del endurecimiento del script, y sobre todo si `\getenv role_password :password_env` interpola de verdad — porque si no, los roles nacerían con contraseña **vacía** | el agente que lo escribió lo dejó marcado como inferido, y es la clase de defecto que un verificador `SCRAM-SHA-256$` **no** detecta: una contraseña vacía también produce verificador | **MEDIDO sobre un clúster desechable, y las cuatro ramas en verde.** (1) **Arranque limpio:** cuatro «creado», **cero apariciones** de las cuatro contraseñas de pega, cuatro verificadores `SCRAM-SHA-256$`. (2) **La interpolación funciona**, y aquí está el detalle que importa: la primera versión de mi prueba fue **vacua** y lo detecté porque incluí el caso negativo — por `127.0.0.1` el `pg_hba` de la imagen pone `trust`, así que *la clave incorrecta también «autenticaba»*. Repetida por la IP del contenedor (`172.17.0.2`), que cae en `host all all all scram-sha-256`: clave **correcta** → autenticado en los cuatro roles; clave **incorrecta** → rechazada; clave **vacía** → rechazada. O sea que psql sí interpola `:var` como argumento de metacomando. (3) **Rama de error, que es el verde de la medición 27:** mismo fallo forzado con el nombre reservado, mismo `ERROR: role name … is reserved` visible, y **0 apariciones de las cuatro claves y 0 líneas `STATEMENT`** — el `SET log_min_error_statement = 'panic'` cumple. (4) **Reejecución con contraseñas distintas:** cuatro «ya existía (contraseña sin cambios)», 0 apariciones de las claves nuevas, y **la clave vieja sigue autenticando**, que es lo que demuestra que la señal dice la verdad y no sólo que no se imprimió nada. (5) **Validación de nombres:** con `MELORA_DB_APP_USER=melora_backup` aborta con salida 1, el mensaje nombrando variables y roles, y **0 roles creados antes de abortar**, o sea que falla antes de cualquier efecto. Todos los contenedores con `--rm` o borrados con `docker rm -f -v`; 0 restantes. **Y un hallazgo del agente que yo no le había dado:** `: "${VAR:?…}"` **también** expande el valor con `-x`, así que la traza filtraba por dos sitios, no uno |

| 29 | Que P2b-3 funciona **con el binario real**, que es lo que ninguna prueba de este proyecto puede ejecutar | `pg_dump` **no está en la máquina del owner** (medido: no está en PATH; vive sólo dentro de las imágenes). Las unitarias sustituyen el lanzador del subproceso, así que el fichero del volcado **nunca llega a existir** en ellas | **MEDIDO ejecutando `create_database_backup` de verdad dentro de un contenedor de un solo uso de `api`** (`docker compose run --rm --no-deps`, con el `src` del árbol montado sobre el paquete instalado y `MELORA_DB_NAME=melora_ci`; los `api`/`worker`/`postgres` del owner no se tocaron y 0 contenedores restantes). **Funciona de punta a punta:** directorio `/backups/<instance_id>/20261120T192554Z` **sin `.partial`**, o sea renombrado; `database.dump` de 458 874 bytes con su `sha256`; `manifest.json` de 684 bytes escrito el último; `alembic_revision = 0076_…`; `pg_dump` **17.12** contra servidor **16.15**, que es el caso «el cliente puede ser más nuevo» que el esquema previó; `uid=999`; **0 procesos `pg_dump` huérfanos**. **La exclusión de D-389 cuadra al dígito:** `pg_restore -l` da **78** tablas con estructura y **74** con datos (78 − 4), y las cuatro excluidas **conservan estructura y pierden las filas**. Se confirman de paso tres cosas que el agente dejó marcadas como inferidas: `execution_options(isolation_level=…)` antes de `begin()` funciona con asyncpg real, `pg_export_snapshot()` seguido de los cuatro lectores produce un volcado coherente, y `pg_dump --version` corre en un entorno mínimo **sin** `PGPASSWORD`. **Y encontró un DEFECTO que ninguna prueba local podía ver:** `database.dump` nacía con modo **0644** en vez de `0600` (el `manifest.json` sí era `0600`), porque lo crea `pg_dump` con el *umask* del proceso. Arreglado precreando el fichero con `O_CREAT\|O_EXCL` y `0600`, **elegido tras medir las dos vías posibles**: `pg_dump -f` sobre un fichero preexistente **conserva** su modo, y con `umask 077` uno nuevo nace `0600`; se prefiere precrear porque no deja ventana de carrera, no necesita rama por plataforma (`subprocess(umask=…)` es sólo POSIX) y el `O_EXCL` impide además sobrescribir un volcado viejo de un `.partial` anterior. **Y el arreglo levantó un segundo hueco que también medí en vez de inferirlo:** el agente supuso que `<instance_id>` nacía `0755` porque `mkdir(parents=True, mode=…)` aplica el modo **sólo al último componente**, y al medir la copia real resultó cierto (`755`). Hoy era inocuo —`/backups` es `0700` y nadie lo atraviesa—, pero ADR-0044 §3 permite un *bind* del anfitrión, donde la raíz tiene los permisos de la carpeta del anfitrión: allí filtraría la **existencia y las marcas de tiempo** de las copias, aunque no su contenido. Cerrado creando ese directorio con `0700` explícito. **Verde final medido con el binario real, con la cadena entera: `700 / 700 / 700 / 600 / 600`** (raíz, instancia, copia, volcado, manifiesto), y el volumen dejado vacío al barrer mi artefacto de prueba. Nota de operación: un `<instance_id>` que ya exista **conserva su modo**, así que una instancia creada antes de este arreglo se queda en `0755` hasta que alguien lo cambie a mano |
| 30 | Que el `CREATE ROLE` del script de init **no filtra la contraseña al log ni cuando no falla**, que es el hueco que la auditoría del re-cierre (§68.7) encontró en la tapadera existente | `SET log_min_error_statement = 'panic'` sólo tapa la sentencia **cuando falla**. Un operador con `log_statement = 'all'` o `log_min_duration_statement = 0` la registraría en el caso normal. Hoy `MeloraServer` no configura ninguno de los dos en ningún sitio, así que **no se manifiesta**: era un hueco latente, no una fuga activa | **MEDIDO con dos clústeres desechables `postgres:16-alpine`**, los dos arrancados con `-c log_statement=all -c log_min_duration_statement=0` y una contraseña marcada, montando el script **antes** y **después** del arreglo (ni `api`/`worker`/`postgres` del owner se tocaron; los dos contenedores barridos al terminar, comprobado con `docker ps`). **Sin el arreglo: 8 apariciones de la contraseña en claro** en `docker logs`, y la fuga ocurre **sin que nada falle**, que es justo lo que la tapadera previa no cubría. Dato que la medición añade al hallazgo: se filtraba **dos veces por rol**, porque el log registra tanto el `CREATE ROLE … PASSWORD '…'` generado como el `SELECT format(…)` que lo construye — o sea que tapar sólo la sentencia generada no habría bastado. **Con el arreglo (dos `SET` de ámbito de sesión): 0 apariciones y 0 `CREATE ROLE` registrados**, y **los cuatro roles se crean igual** (`melora_backup`, `probe_app`, `probe_owner`, `probe_worker`), así que la tapadera no rompe la función |
| 31 | Si el **registro por muestreo** filtra la clave pese a los `SET` de la medición 30. Las dos revisiones del re-cierre lo levantaron por separado **como hipótesis documental**, sin medirlo | El muestreo (`log_min_duration_sample` + `log_statement_sample_rate`, y `log_transaction_sample_rate`) tiene **umbral propio e independiente** de `log_min_duration_statement`, así que los tres `SET` anteriores no lo cubrían. Nada del repositorio lo activa, o sea que era latente | **MEDIDO con dos clústeres desechables más**, arrancados con `-c log_min_duration_sample=0 -c log_statement_sample_rate=1 -c log_transaction_sample_rate=1` y dejando `log_statement` y `log_min_duration_statement` **en sus valores por omisión**, para aislar el muestreo como única vía. **La hipótesis era una fuga real: 8 apariciones de la clave en claro** con sólo los tres `SET` de la medición 30, **0** con los seis. **El control que lo hace concluyente:** en el clúster arreglado el muestreo **siguió registrando 48 sentencias** (`duration:`), frente a 44 en el otro, así que el 0 no es «el log estaba apagado» — es que esa sesión concreta calla mientras el resto del clúster sigue registrando. Los cuatro roles se crean igual en los dos. Lección de método, porque es la segunda vez el mismo día: **el diagnóstico de un hallazgo acierta en la clase y se queda corto en la extensión** — la medición 30 encontró que la fuga era doble por rol, y esta que había una vía entera independiente. Las dos veces, medir en vez de inferir cambió el tamaño del arreglo. Los contenedores se barrieron al terminar, comprobado con `docker ps`; los del owner no se tocaron |
| 32 | Que la **puerta nueva del camino feliz** —exigir la cabecera `PGDMP`— no rompe todas las copias con el binario real. La medición 29 es de un árbol **anterior** a esa puerta, y su única prueba usa un doble que escribe `PGDMP-fake`: si la cabecera real no coincidiera, **fallarían todas las copias** y ninguna prueba local lo vería | Riesgo de forma clásica: una comprobación nueva en el único camino que importa, validada sólo contra un doble escrito por nosotros | **MEDIDO repitiendo la ejecución real** en un contenedor de un solo uso de `api` (`docker compose run --rm --no-deps`, `src` del árbol montado sobre el paquete instalado, `MELORA_DB_NAME=melora_ci`; los `api`/`worker`/`postgres` del owner intactos). **La cabecera real coincide: la copia se completa.** `database.dump` de 469 284 bytes, `pg_dump` **17.12** contra servidor **16.15**, `alembic_revision = 0076_…`, manifiesto de 684 bytes con `key_versions_required = [1]`, **0 procesos huérfanos**, `uid=999`. La exclusión de D-389 vuelve a cuadrar al dígito: **74** tablas con datos y **78** con estructura, con las cuatro excluidas conservando estructura. **Cadena de modos remedida sobre el árbol actual: `700 / 700 / 700 / 600 / 600`**, sin ningún `.partial` suelto — lo cual importa porque la prueba del `0700` de la raíz lleva `skipif` de Windows y **nunca se ejecuta en esta máquina**. Artefacto barrido después (volumen `backups` vacío, comprobado) |
| 40 | Que, con el cliente igualado al servidor, **la restauración funciona de punta a punta** — y qué más hace falta para que funcione | La medición 39 encontró que no se podía restaurar y el ADR se enmendó. Una enmienda sin volver a medir no vale nada: había que repetirlo con la imagen reconstruida | **MEDIDO con la imagen reconstruida (cliente `pg_dump`/`pg_restore`/`psql` **16.16-1.pgdg13+1**, igual major que el servidor 16.15) y un `postgres:16-alpine` desechable en la red de compose.** Copia nueva creada y **RESTAURADA EN 3,01 s**. Al otro lado: **78 tablas**, `alembic_version = 0076_backup_role_read_grants`, **55 usuarios**, **19 disparadores** recreados, y **`session`, `refresh_token` y `lastfm_link_pending` vacías pero presentes** — o sea que D-389 y D-390 se cumplen también **al restaurar**, no sólo al copiar. Ficheros devueltos: **184** de medios y **406** de carátulas, **ninguno** con modo distinto de `0600`, y el marcador **S1 puesto en `0600`**. **Dos hallazgos operativos que sólo aparecen restaurando de verdad:** (a) **una restauración exige que los cuatro roles existan ya** — el primer intento murió con `role "melora_app" does not exist`, porque el volcado concede privilegios por nombre; en el despliegue normal los crea el script de inicialización, pero en una **máquina limpia** (el escenario 3) hay que ejecutarlo **antes** de restaurar, y eso tiene que estar en el procedimiento; (b) ese fallo **demostró de paso que `--single-transaction` hace su trabajo**: el mensaje dice «la base queda como estaba» y así fue. De paso, la imagen reconstruida **ya lleva las 76 migraciones**, incluida la 0076, que era otro pendiente. Clúster desechable y artefacto barridos; los tres contenedores del owner intactos |
| 39 | Que una copia de M25 **se puede restaurar de verdad**, con el binario real y contra un clúster desechable. Es la promesa central del milestone | Hasta aquí todo lo medido era **escritura**: que la copia se crea, con sus modos y sus recuentos. Que se pueda **leer** era una suposición apoyada en «cliente ≥ servidor es la dirección soportada», que es cierta **para volcar** | **MEDIDO, y la suposición era FALSA: con el toolchain elegido en P2a, la copia NO se podía restaurar por ninguna de las dos vías.** Creada una copia real de `melora_ci` y restaurada contra un `postgres:16-alpine` desechable en la red de compose (nunca contra `melora` ni `melora_ci`): **(a) con el cliente 17 de la imagen** → `pg_restore: error: could not execute query: ERROR: unrecognized configuration parameter "transaction_timeout"`, porque **el preámbulo lo emite el cliente**, no el volcado (comprobado con `pg_restore -f -`: la sentencia aparece 1 vez, más 2 `\restrict`, todas de la época de la 17), y el servidor 16 la rechaza; la restauración murió entera. **(b) con el cliente 16** → `pg_restore: error: unsupported version (1.16) in file header`, porque `pg_dump` 17 escribe **formato de archivo 1.16** y el 16 no sabe leerlo. O sea que el 17 escribe algo que sólo él lee, y lo que él emite al leerlo el servidor no lo entiende. **Lo que salva la situación, también medido:** `apt.postgresql.org` **sí** ofrece `postgresql-client-16` para trixie (**16.16-1.pgdg13+1**), así que se puede igualar el cliente al servidor sin tocar la base del owner. **Y el momento importa:** hoy el volumen de copias está **vacío**, así que no hay ninguna copia retenida que quede ilegible al cambiar de cliente. Encontrarlo **antes** de P7 (retención) es la diferencia entre un cambio de imagen y un archivo de copias inservible |
| 38 | Que un volcado *custom* **completo** crea los disparadores **después** de los datos, que es la afirmación en la que se apoya la decisión del modo de restauración de P3 | La especificación avisaba de que una restauración de **sólo datos** sobre un esquema ya migrado dispara **R-2** en cada fila del diario que venga con `journaled_at` no nulo (`ME015`). Si el orden del índice no fuera el que supongo, la decisión sería falsa y la restauración moriría a mitad | **MEDIDO con `pg_restore -l` sobre un volcado real de `melora_ci`** hecho con el binario del contenedor: las entradas `TABLE DATA` ocupan las líneas **393-470** del índice y las **19** entradas `TRIGGER` las **666-684**, o sea **todas después de todos los datos** (hay además 199 entradas de restricciones). Así que una restauración completa **no puede** disparar R-2, y `--data-only` sí: la decisión queda sostenida por una medición y no por una inferencia |
| 37 | Que P2d funciona con el diario **real**, y qué pasa al ejecutar una copia contra una base que **no** es la de la instancia | El directorio del diario y el del checkpoint están **fijos en el código a propósito** (`config.py:1350,1360`: una ruta configurable permitiría apuntar el diario fuera del volumen que el arranque vigila). Eso significa que un vaciado real contra `melora_ci` escribiría en el diario y el checkpoint **del owner** con la cola de otra base, así que **no se podía verificar a lo bruto** | **MEDIDO en tres pasadas dentro de un contenedor de un solo uso, sin escribir en ninguna base ni tocar `/data/instance`.** **(a) El fallo cerrado del diario vacío funciona con el código real:** con `melora_ci` (0 entradas pendientes) el vaciado anexó 0 líneas y la exportación se negó — «el diario de seguridad esta vacio» —, que es la decisión escrita. **(b) Y el riesgo que me preocupaba resultó ser una propiedad de seguridad, no un peligro: el propio diario se niega.** Al intentarlo con el diario real y el espejo de `melora_ci`, `flush` abortó con `JournalCorrupt: el diario pertenece a otra instancia que el espejo; no se marca nada`. O sea que **una copia contra otra base del mismo anfitrión es estructuralmente imposible**, no sólo mala idea. **(c) El camino bueno, sobre una copia de sólo lectura del diario real:** 45 líneas, **cadena VÁLIDA**, 8 de los 9 tipos presentes (`credential_changed`, `journal_initialized`, `owner_transferred`, `permissions_changed`, `role_changed`, `user_deleted`, `user_disabled`, `user_enabled`); exportación con los siete campos, `last_generation = 45`, fichero copiado **idéntico byte a byte** y en modo **`0600`**. Y una línea alterada a mitad da `BackupError: la cadena del diario de seguridad no es valida: linea 23: sha256 no coincide con el contenido`. **Dato de operación que esto deja:** el diario del owner está íntegro a día de hoy, y `instance_id = 44bf3347-…`, distinto del de `melora_ci` |
| 36 | Que **P2c completa funciona con los volúmenes reales**: el volcado, la copia de los tres conjuntos, los modos de todo lo creado y el bloque `files` del manifiesto | Ninguna prueba local toca los volúmenes ni el binario real, y los dos defectos de permisos de P2b sólo aparecieron ejecutando de verdad. La disciplina de modos de P2c es más ancha que la de P2b: aquí se crean **cientos** de directorios | **MEDIDO ejecutando `create_database_backup` de verdad en un contenedor de un solo uso de `api`**, con los volúmenes reales y `MELORA_DB_NAME=melora_ci` (los `api`/`worker`/`postgres` del owner intactos). **Copia completa —volcado + 963 MB de ficheros— en 1,49 s**, directorio **renombrado** (sin `.partial`). Bloque `files`: `media` 184 ficheros / 871 304 290 B, `artwork` **406** ficheros / 132 353 439 B, `avatars` 0, los tres `vanished` vacíos y **`missing_available_assets` vacío**. **Y la comprobación que más valía: de los 592 ficheros copiados, NINGUNO tiene modo distinto de `0600`, y de los 932 directorios creados, NINGUNO tiene modo distinto de `0700`** — incluidos todos los intermedios, que es donde la trampa del `mkdir` (medición 34) habría dejado `0755`. `uid=999`. Artefacto barrido después (963 MB → volumen vacío, comprobado). **Un desajuste que persiguí en vez de aceptarlo:** el manifiesto dijo 406 carátulas y la medición 34 había contado **407**. Remedido: el sistema de ficheros dice ahora **406**, los mismos que copió. O sea que el 407 era cierto **cuando se midió** y una carátula cambió entre las dos medidas — la instancia del owner está viva. No era un fallo de la copia: era exactamente la ventana que este diseño contempla, observada sin buscarla |
| 35 | Si la prueba de modos de P2c **pasa de verdad**, siendo que lleva `skipif` de Windows y por tanto **nunca se ha ejecutado en esta máquina** | Es el único guarda automático sobre el defecto más probable de la pieza (los `0600`/`0700`), y una prueba que nunca corre no guarda nada. El agente la verificó con una **réplica** del cálculo en un script, que prueba el comportamiento pero no el código de la prueba | **MEDIDO ejecutando el fichero de pruebas real en Linux**, en un contenedor desechable de la imagen de `api` con `src` y `tests` montados de sólo lectura: **12 pasadas**, frente a 11 pasadas + 1 saltada en Windows. O sea que la saltada **es exactamente la de modos** y **pasa**. Detalle de método, porque es reutilizable y costó tres intentos: la imagen **no trae `pytest`** y su entorno virtual **no trae `pip`**, así que la vía que funciona es `pip install --target /tmp/pt pytest pytest-asyncio` con el `pip` del sistema y luego `PYTHONPATH=/tmp/pt` sobre el Python del entorno virtual. Sirve para cualquier prueba que Windows salte |
| 34 | Lo que P2c necesita saber **antes** de implementarse: cuánto tardan de verdad los ~972 MB (es la **medición 3**, pendiente desde el principio y la que decide la ventana nocturna), si `shutil` arrastra los modos del origen, y a qué componentes aplica el modo un `mkdir(parents=True)` | Las dos clases de defecto ya cerradas en P2b —el volcado naciendo `0644` y el directorio de instancia naciendo `0755`— vienen las dos de **heredar un modo en vez de fijarlo**. P2c copia **591 ficheros** en árboles **profundos**, así que es donde más fácil es repetirlas | **MEDIDO dentro del contenedor de `api`, sobre los datos reales, borrando el banco al terminar.** **(a) Tiempo: 957,6 MB en 3,10 s** (media 830,9 MB en 2,25 s a 370 MB/s; artwork 126,7 MB en 0,85 s a 148 MB/s), mismo sistema de ficheros, con 808 GB libres. **La ventana nocturna no es un problema con los datos de hoy**, y la medición 3 queda cerrada **para el volumen gestionado por Docker**; un *bind* a un disco externo es otra medida y sigue sin hacer. **(b) `shutil` arrastra el modo del ORIGEN:** `copy` y `copy2` de un fichero `0644` lo dejan en **`0644`**, y `copytree` deja los directorios en **`0755`**; crear el fichero a mano con `O_WRONLY\|O_CREAT\|O_EXCL` y `0600` lo deja en **`0600`**. O sea que **usar `shutil` reproduciría el defecto del `0644` ya cerrado**. **(c) Y la trampa del `mkdir`, confirmada al dígito en una tercera aparición:** con `parents=True` y `mode=0o700`, los componentes intermedios nacen **`0755`** y **sólo el último** queda `0700`; creando nivel a nivel con modo explícito, los tres quedan `0700`. Como `artwork` tiene la forma `<2 primeros>/<hash>/original.jpg`, P2c **tiene que crear cada nivel con su modo**, no con `parents=True`. **Dato de paso que corrige el hecho 14:** hoy hay **407** ficheros `original.*`, no 409, y `artwork/avatars` sigue **vacío** (0) |
| 33 | Que la quinta exclusión de **D-390** (`lastfm_link_pending`) es real **en el volcado**, y no sólo en la lista y en una prueba | Una lista de exclusión que crece sin que el volcado cambie sería una prueba que miente: `EXCLUDED_TABLE_DATA` sólo vale si llega al `argv` y `pg_dump` lo obedece | **MEDIDO repitiendo la ejecución real** tras el cambio: **73** tablas con datos y **78** con estructura, frente a 74/78 antes (medición 32). La resta cuadra al dígito con la tabla añadida, y las excluidas siguen conservando estructura. 0 huérfanos; artefacto barrido |

**Se revisa este ADR si:** la pasada de copia dentro de `api` degrada el tráfico de forma medible (entonces, el
servicio propio); el owner pide copias remotas o cifradas; la lista de `GRANT` de la 0076 resulta
insuficiente para volcar o excesiva para un rol de sólo lectura (**este disparador decía `pg_read_all_data`, que
se descartó el 2026-11-19**: quedarse con el nombre del rol viejo habría dejado el disparador apuntando a algo que
ya no existe); la medición 3 muestra que la ventana nocturna no basta; o alguna de las suposiciones 1-7 sale distinta de lo supuesto,
caso en el que se corrige **la decisión afectada y nada más**.
