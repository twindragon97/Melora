# ADR-0052: Restaurar una copia en una instancia nueva sin la ceremonia interactiva del diario

- Status: Accepted (2026-12-04, D-439)
- Date: 2026-12-04
- Decisiones del owner: **D-438** (restaurar en otra máquina no debe exigir la ceremonia interactiva) y **D-439**:
  - el reconocimiento es automático, sin bandera ni declaración;
  - `restore --key-file` verifica e instala la clave;
  - un aviso persistente en Administración;
  - la pérdida medida sigue con la ceremonia.
- Relacionado: D-404 (declaraciones sólo desde un TTY), D-403, D-383 (el llavero nunca viaja), D-89/D-385 (revocación
  total de sesiones al restaurar), ADR-0004 §8.2-§8.7, ADR-0006 §10, ADR-0010 §3.3, ADR-0044 decisiones 7 y 8,
  ADR-0051 §3-§4.
- Enmienda: **sólo D-404**, con una excepción enumerada (decisión, punto 7).
  - ADR-0010:376 no cambia. Su frase («las únicas salidas excepcionales son las órdenes explícitas y peligrosas de
    §8.6 y §8.7, que exigen `api` y `worker` parados y quedan auditadas») la cumple un `restore` con los servicios
    parados y auditado.
  - ADR-0004 §8.7 fila 2 y ADR-0044 §7.6 siguen describiendo el riesgo. Lo único que cambia, en este caso acotado, es
    quién deja constancia del reconocimiento.

## Context

### Lo medido en e2e (M26 P9b-2, compose publicado)

**Restauración de la copia de A en B:**

1. A hace una copia al arrancar en `/backups/<instance_id>/<AAAAMMDDTHHMMSSZ>/`; `restore` recibe esa ruta.
2. Copiada a B con `docker cp`, `restore` falla con `Permission denied: .../manifest.json` hasta devolver el
   propietario a UID 1000.
3. `restore` termina bien en B.
4. `api` de B no arranca:
   - (a) sin la clave de A en `/keyring/secret.key`: «hay estado guardado que depende de las versiones de clave [1]»
     (`keyring.py:390-400`). Con la clave en `0755` la rechaza; con `0600` pasa.
   - (b) después: «Falta el diario de seguridad … y el espejo dice que ya se anexó contenido»
     (`security_journal/startup.py:163-168`, señal S4).
5. La salida es `melora journal import-from-backup <copia> --accept-journal-loss`, que sin terminal sale con 2
   (`entrypoints/cli.py:1412-1422`). Al arrancar después, la reconciliación revoca todas las sesiones.
6. `MeloraServer/deploy/README.md` no menciona 2, 4 ni 5.

**Primer arranque completo de B** (`up -d` de todo, como en ZimaOS):

- **`/keyring`:** `secret.key` (`0600`, uid 1000) **y** `journal.checkpoint` (`0600`; `instance_id`,
  `key_version` 1, `last_generation` 1, `last_sha256`, `mac`, `v` 1).
- **`/data/instance`:**
  - `journal.jsonl`, con una sola línea: `journal_initialized`, generación 1;
  - `backup-attempt`.
- **Base:**
  - `security_journal_state`: `instance_id` de B, `journal_generation` 1;
  - `security_journal_entry`: 1 fila;
  - `app_user`: 1 fila, el Owner;
  - `audit_event`: 3 filas;
  - `restore_reconciliation`: `idle`.
- **`/backups/<instance_id de B>/<marca>/`:** B hace **su propia copia** al arrancar.
- Un `restart` de `api` y un login del Owner **no cambian nada** de lo anterior.
- El `instance_id` vive en tres sitios coherentes: `security_journal_state`, el diario y el punto de control.

**Qué hace avanzar la generación** (leído del código, no medido en e2e). Sólo los tipos de `format.py:47-58`:

| tipo | quién lo escribe |
|---|---|
| `journal_initialized` | primer arranque (`startup.py:298-307`) |
| `credential_changed` | cambio de contraseña (`identity/password_change.py:59`), canje de restablecimiento (`identity/credential_reset_redeem.py:55`) y break-glass (`identity/owner_break_glass.py:397`) |
| `owner_transferred` | traspaso de propiedad (`identity/owner_transfer.py:201`) |
| `user_disabled`, `user_enabled`, `role_changed`, `permissions_changed` | administración de usuarios (ADR-0039 §6) |
| `user_deleted` | borrado de cuenta |
| `external_account_unlinked` | desvincular una cuenta externa |
| `tombstones_overridden` | `restore-historical` |

Iniciar sesión, reiniciar, crear contenido o hacer copias **no** avanzan la generación.

### Por qué existe la ceremonia, y qué protege

- **El riesgo:** una cuenta **eliminada después** de la copia **resucita**, con su identidad real en la auditoría, si
  el diario importado no conoce ese borrado (ADR-0004 §8.2 y §8.7 fila 2, `0004-persistence.md:514`).
- **Lo que Melora prueba de la exportación:** que es **auténtica y completa hasta su copia**. Lo comprueban la cadena,
  la pertenencia, el cruce byte a byte con el espejo y el MAC del manifiesto (ADR-0044 §7.1-§7.5).
- **Lo que no prueba:** que sea la **más reciente** (ADR-0044 §7.6, `0044:553-555`). Esa incertidumbre es lo que el
  humano reconoce hoy al teclear (`cli.py:1380-1385`).
- **La única prueba de frescura es el punto de control firmado.** Vive en el volumen `keyring`, junto a la clave
  (`config.py:1556-1563`). Al importar, el código distingue:
  - `records_lost > 0`: el punto de control va **por delante** de la exportación, así que la pérdida está **medida**;
  - punto de control `USABLE` con `records_lost == 0`: frescura **atestiguada**;
  - ausente o de otra instancia (`checkpoint.py:58-71`): frescura **no probada**.

  El apartado y la resiembra del punto de control viven en `journal_import.py`
  (`set_aside_superseded_checkpoint`).
- **Por qué tecleado y en TTY:** D-404 hizo mecánica la premisa «sólo tú puedes afirmarla» (ADR-0044 decisión 9).
- **Lo que la ceremonia NO protege:** la revocación de sesiones e invitaciones. La hace la reconciliación tras
  cualquier restauración (D-89, D-385, `0004:450`).

### Lo que hace especial a una instancia nueva

- ADR-0044 §7 la llama «escenario 3, máquina limpia» y dice que es **el camino principal**: siempre cae en S4 y en la
  importación.
- Tras el primer arranque, B tiene clave, punto de control, diario y copia **propios**, con el `instance_id` de B.
  Tras restaurar, la base lleva el de A (`cli.py:1515`).
- **Precedencia de la clave** (`keyring.py:342-375`):
  1. `MELORA_SECRET_KEY_FILE`, si el fichero existe;
  2. si no, `MELORA_SECRET_KEY`;
  3. y sólo sin ninguna de las dos, `/keyring/secret.key`.

  El servicio `restore` recibe las dos variables (`deploy/docker-compose.yml:154-155`) y monta `keyring:ro`, `instance`
  con escritura y `/backups:ro` (`:156-163`).
- `Keyring` admite varias versiones (`keys_by_version`, `keyring.py:160-177`), pero hoy carga **una** clave como
  versión 1 (`keyring.py:329`). La herramienta de rotación sigue pendiente (ADR-0006 §10, punto 9).

## Options considered

- **A. Automático (elegida, D-439).** `restore` reconoce por sí solo la instancia nueva con comprobaciones mecánicas e
  importa la exportación de su copia.
- **B. Confirmación no interactiva general**, por ejemplo `--confirm-instance-id` o una variable de entorno.
  - Rechazada: deshace D-404 para **todas** las instancias, también con pérdida medida.
- **C. Bandera declarada `--new-instance=<instance_id>`** con las mismas comprobaciones que A.
  - No elegida. Lo que la declaración añadía sobre A se analiza en la decisión, punto 6.

## Decision

`restore <copia> --yes` reconoce **por sí solo** una restauración en una instancia nueva y, si el reconocimiento se
sostiene, importa el diario de la copia sin ceremonia. No hay bandera ni declaración. Si una comprobación falla, nunca se
importa sin ceremonia: la orden **se niega**, o **deja la base restaurada** con un código propio y remite a la ceremonia
tecleada.

### 1. Comprobaciones antes de tocar nada

Si falla alguna de las comprobaciones de **destino** (2 a 4), `restore` restaura igual que hoy, **sin** importar, y la
salida remite a `import-from-backup` con ceremonia. Si falla la de **lectura** o la de **clave** (5 y 6), se niega sin
cambios.

1. Se lee el manifiesto de la copia, que da el `instance_id` de A.
2. **El destino no tiene historia de seguridad:**
   - en la base, `security_journal_state.journal_generation ≤ 1` (o la tabla no existe todavía);
   - su `instance_id` es **distinto** del de la copia;
   - el diario está ausente o tiene sólo `journal_initialized` del `instance_id` del destino.

   Lo medido muestra que un primer arranque deja exactamente eso, y que cualquier acción de la tabla de tipos, salvo
   la inicialización, lo descarta.
3. **No hay una copia más reciente de la misma instancia.** Si en `/backups/<instance_id de la copia>/` existe una copia
   completa (sin `.partial` ni `.purging`) con marca posterior a la elegida, no se importa sin ceremonia y la salida la
   nombra.
   - Sólo se mira la carpeta del `instance_id` de la copia. Las copias de B, en `/backups/<instance_id de B>/`, no
     cuentan aquí y no se tocan.
4. **El punto de control presente en `/keyring`** se clasifica:
   - **De B** (`OTHER_INSTANCE`): es lo esperado. Se aparta en la secuencia, paso 2.
   - **De A**: ocurre cuando se trasladó el volumen `keyring` entero. Se decide en la secuencia, paso 4.
   - **Ausente**: se sigue adelante; la frescura no queda probada.
   - **De A pero ilegible o con MAC inválido**: no se importa sin ceremonia.
5. **La copia se puede leer entera**: manifiesto, volcado, exportación y medios. Si no, la orden se niega con las dos
   órdenes de arreglo de ADR-0051 §4. `restore` no hace `chown`, porque `/backups` es `:ro` y puede ser una carpeta del
   anfitrión (ADR-0051 §3).
6. **La clave es la que va a usar `api`.** Se carga con `load_keyring`, con la misma precedencia que `api`
   (`keyring.py:342-375`), o desde `--key-file`, y se verifica **en memoria** el MAC del manifiesto. La orden se niega
   si:
   - se aporta `--key-file` **y** además está definida `MELORA_SECRET_KEY` o `MELORA_SECRET_KEY_FILE`, porque `api`
     ignoraría la clave instalada;
   - el `key_version` del manifiesto no lo cubre la clave aportada; hoy, cualquier versión distinta de 1.

### 2. Secuencia

1. `pg_restore` (`--single-transaction`) y los ficheros, como hoy.

   **Si falla, no se ha tocado nada de B**: su clave, su diario y su punto de control siguen en su sitio, y B sigue
   arrancando.
2. Sólo con `pg_restore` terminado bien, se aparta lo de B, **renombrado y nunca borrado**:
   - su diario de una línea;
   - su punto de control;
   - su clave, si se aporta `--key-file`.

   Después se instala la clave aportada (punto 4).
3. Se valida la exportación con la base ya restaurada (ADR-0044 §7.4, cruce con el espejo) y se calcula
   `records_lost`.
4. Decisión:
   - **`records_lost == 0`**, con el punto de control de A `USABLE` o sin punto de control: se importa sin ceremonia
     y el punto de control se resiembra como hoy.
   - **`records_lost > 0`**, o falla la validación del paso 3: **no** se importa. La base queda restaurada, `restore`
     sale con un **código propio** («base restaurada; el diario exige la ceremonia») y se sigue con
     `import-from-backup --accept-journal-loss` en TTY. La pérdida medida queda fuera de D-438 y D-404 manda.
5. Se escribe una **fila de auditoría propia**, distinta de la de `import-from-backup`. El nombre se fija al
   implementar, siguiendo `dominio.accion`, por ejemplo `journal.imported_new_instance`. Registra:
   - el `instance_id` de la copia y la marca de la copia;
   - la última generación;
   - el estado del punto de control (`USABLE` o ausente);
   - «frescura no probada» cuando no hay punto de control de A.

### 3. Aviso en Administración (D-439)

Si se importa **sin** el punto de control de A, el Owner ve en Administración un aviso persistente **hasta que lo
descarte**: «restaurada en una instancia nueva; los borrados de cuentas posteriores a la copia del <fecha> no se conocen
y esas cuentas pueden haber vuelto». Si la frescura quedó atestiguada por el punto de control de A, no hay aviso.

### 4. La clave maestra: `restore --key-file` (D-439)

D-383 no cambia: la clave nunca va en la copia. El servicio `restore` pasa a montar `keyring` **con escritura**. La
escritura:

- abre el origen sin seguir enlaces (`O_NOFOLLOW`), exige un **fichero regular** de tamaño acotado y exige que se
  decodifique a 32 bytes, como en `_decode_key`;
- crea el temporal en `/keyring` con `O_CREAT|O_EXCL|O_NOFOLLOW`, modo `0600` **desde la creación** y propietario
  `PUID:PGID`;
- hace `fsync` del temporal, aparta la clave de B renombrándola, hace `rename` del temporal sobre `secret.key` y
  `fsync` del directorio;
- nunca pone bytes de la clave en un mensaje ni en un registro: sólo el nombre del tipo de error, como ya hace
  `keyring.py:433-438`.

Sin `--key-file`, la clave o el volumen `keyring` entero tiene que estar en su sitio **antes** de `restore`, y la
comprobación 6 lo verifica igual.

### 5. Cómo el criterio del destino frena al «servidor existente que perdió su volumen de instancia»

Es el caso de ADR-0004 §8.7, fila 2: la base de ese servidor **no** es nueva, y pierde por **dos** comprobaciones
independientes de la 2:

- su `instance_id` es el **mismo** que el de la copia, porque es la misma instancia;
- su `journal_generation` es mayor que 1 en cuanto haya habido cualquier acción de seguridad (tabla de tipos), y un
  borrado de cuenta, que es justo lo que podría resucitar, es una de ellas.

Además, en esa máquina `/backups/<instance_id>/` suele conservar copias más recientes que la elegida, y la
comprobación 3 también lo frena. En los tres casos se restaura sin importar y se remite a la ceremonia.

### 6. Lo que se pierde respecto de una declaración, y el residual aceptado

**Sin declaración se pierden dos cosas:**

- que el operador nombre **qué** copia restaura. Lo cubre en parte la salida actual de `restore`, que enseña
  `instance_id` y fecha antes de pedir `--yes` (`cli.py:368-377`), y la comprobación 3;
- que un humano afirme que la máquina es nueva. Ahora lo infiere Melora. **Ninguna de las comprobaciones mecánicas
  dependía de la declaración**, así que el criterio se sostiene igual. Lo que cambia es que el caso residual de abajo ya
  no queda además firmado por el operador.

**Lo que se pierde, dicho llano:** sin el punto de control de A, una cuenta **borrada después** de la copia **puede
volver**, y Melora no sabe si la copia es la más reciente. Queda escrito en la auditoría y en el aviso del punto 3.
Trasladar el volumen `keyring` entero cierra el hueco, porque el punto de control de A atestigua la frescura, y por eso
el README lo recomienda.

**Residual aceptado por escrito: base y llavero recreados a la vez.** Si un servidor existente pierde o recrea **a la
vez** la base y el llavero, por ejemplo con `down -v` o reinstalando, arranca como uno nuevo: otro `instance_id`,
generación 1 y sin punto de control de A. Es indistinguible de una máquina nueva. Si además `/backups` no conserva
copias más recientes, se importa sin ceremonia y los borrados posteriores a la copia elegida pueden volver. Se acepta:
distinguirlo exigiría una prueba de frescura **fuera** de la máquina, y esa prueba es justo el punto de control que se
perdió. Lo mitigan la comprobación 3, la auditoría propia y el aviso persistente.

### 7. Enmienda a D-404

Las declaraciones tecleadas siguen exigiendo TTY, con **una** excepción: la importación que hace `restore` cuando pasa
todas las comprobaciones del punto 1 y `records_lost == 0`. Todo lo demás no cambia: `restore-historical`,
`rebuild-from-db --database-was-restored` e `import-from-backup`.

### 8. Documentación (`MeloraServer/deploy/README.md`)

El procedimiento completo de traslado:

- llevar el volumen `keyring` entero (recomendado) o usar `--key-file`;
- dejar la copia en `MELORA_BACKUP_HOST_PATH` o en el volumen, con el propietario ajustado;
- parar `api` y `worker`;
- ejecutar `docker compose run --rm restore <copia> --yes [--key-file <ruta>]`;
- arrancar con `up -d`;
- avisar a los usuarios de que tendrán que volver a entrar;
- saber qué significa el código propio de «el diario exige la ceremonia».

Las copias propias de B en `/backups/<instance_id de B>/` dejan de ser de esta instancia tras restaurar y **la
retención no las borra** (`backup/retention.py:24`). El README dice que se pueden borrar a mano.

## Consequences

- Restaurar en otra máquina pasa a ser parar, una orden de `restore` y `up -d`, sin terminal interactivo.
- La ceremonia sigue con pérdida medida, en una máquina existente y ante una copia que no es la más reciente.
- `restore` gana privilegio de escritura sobre el llavero.
- Sesiones e invitaciones: revocación total tras cualquier restauración, sin cambios (D-89/D-385).
- Riesgo residual aceptado: base y llavero recreados a la vez (punto 6).

## Validation / revisit trigger

Un e2e sobre el escenario medido —B tras su primer arranque completo, con su copia, su clave y su punto de control—
debe comprobar:

- con el volumen `keyring` de A trasladado, sin TTY, `api` de B sirve y no hay aviso;
- con `--key-file`, sirve y aparece el aviso;
- la fila de auditoría propia queda escrita;
- lo de B queda apartado, no borrado;
- todas las sesiones de A quedan revocadas;
- con `records_lost > 0`, se sale con el código propio y se exige la ceremonia;
- en el destino con generación > 1 o con el mismo `instance_id`, la restauración se hace sin importar;
- con una copia más reciente en `/backups/<id de A>/`, no se importa;
- con `MELORA_SECRET_KEY` definida y `--key-file`, la orden se niega;
- con un `pg_restore` fallido, B sigue arrancando.

Se revisa cuando exista la rotación de clave (varias versiones en el llavero), y si el diario pasa a conceder algo
más que rol y estado (ADR-0004 §8.4 paso 4b, H7).
