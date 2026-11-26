# M25 · Copias de seguridad, restauración y recuperación — especificación

Estado: **borrador de planificación** (2026-11-19). Entrada: `m25-backup-inventory.md` (lo medido),
`docs/research/m25-backup-research.md` (el sector), ADR-0004 §6.1 y §8, ADR-0006 §13, ADR-0010 §3.3, ADR-0039 §6.
Decisiones del owner que fijan el alcance: **D-381** (M25 es el siguiente), **D-382** (las copias las gestiona
Melora), **D-383** (el llavero nunca viaja), **D-384** (se entrega de una vez, un solo paquete), **D-385** (una
restauración detectada invalida también las invitaciones pendientes).

## 0. Qué ya está decidido y no se vuelve a discutir aquí

| cosa | dónde |
|---|---|
| Qué entra y qué no entra en la copia: tres artefactos más manifiesto, con su lista de exclusiones | ADR-0004 §8.1 |
| El llavero **no viaja** con ningún artefacto; lo custodia el owner por otro canal | §6.1, **D-383** |
| El diario de seguridad vive en el volumen `instance`, que **ninguna restauración sobrescribe** | §8.2 |
| El checkpoint firmado vive en el volumen `keyring`, separado del diario a propósito | §8.2, D-90 |
| Señales de la compuerta S1-S5 y qué casos fallan cerrados | §8.3 |
| Secuencia de reconciliación, paso a paso, y su alcance tabla por tabla | §8.4, §8.5 |
| Tras restaurar se revocan **todas** las sesiones y se invalidan **todas** las invitaciones pendientes | D-89, **D-385** |
| La restauración histórica es una orden aparte, peligrosa, sólo por línea de órdenes | §8.6, D-93 |
| Las cuentas resucitadas por esa orden vuelven **desactivadas** | D-93 |
| Qué pasa si se pierde el diario o el llavero, caso por caso | §8.7 |

**Lo que esta especificación añade** es el reparto en piezas, las decisiones de implementación que el ADR de M25
tiene que cerrar, y las mediciones que faltan antes de escribir código.

## 1. Las nueve piezas, en orden

El owner recibe **un solo paquete de prueba al final** (D-384). El orden de abajo es el orden de los encargos, y
cada fila es **un encargo** (`.claude/rules/agent-boundaries.md`: una pieza por encargo; las pruebas de
integración son pieza aparte).

### P1 · La migración que endurece el espejo del diario

**Requisito previo, no opcional.** Aceptado con el APROBADO de M24a-1a (D-335, matiz 1); detalle en mejoras §48.1,
origen en `docs/quality/m24a-review-audit.md` (R-1, R-2, R-3). Hoy el espejo sólo está protegido por permisos de
columna y por 0057, donde el contador únicamente sube. Antes de que exista un lector que **actúe** sobre el diario:

- el contador `journal_generation` debe subir **exactamente +1**;
- un disparador `BEFORE INSERT` en `security_journal_entry` debe exigir `generation = journal_generation` y
  `journaled_at IS NULL`;
- el `UPDATE` debe permitir sólo el paso de `journaled_at` de NULL a un valor.

**Por qué va primera:** sin esto, quien tenga el SQL de `melora_app` puede forjar líneas que `flush` anexa con una
cadena de hashes válida, y el reconciliador las creería. Endurecer después de construir el lector es construir
sobre arena.

**Toca la base del owner.** Medición antes/después al estilo D-379, y la migración se aplica al reconstruir `api`
(el arranque migra solo, `api_entrypoint.py:220`).

> **Estado: entregada el 2026-11-19** como migración **0075**, commits `33f032fe` y `a1566b60`.
> - La suposición que la bloqueaba **está cerrada**: el patrón de reproducción (bump +1 → insert con `journaled_at
>   NULL` → update a valor) funciona, tres generaciones en una sola transacción, **sin ninguna excepción por rol**.
>   Verificado por mí de forma independiente, y por eso el paso 8 de ADR-0004 §8.4 pasa de asignación a aserción.
> - `tests/unit` + `tests/architecture`: **7724 verdes, 3 saltadas, salida 0**.
> - **Batería de integración completa, exigida por `.claude/rules/server.md` para una pieza con migración:
>   3142 verdes, 1 saltada, salida 0**, en 2 h 09 min (lanzada por el orquestador el 2026-11-19, porque no cabía
>   en el presupuesto de turnos del agente; él corrió los 43 ficheros del diario, 660 verdes). Cero regresiones:
>   los tres disparadores no rompen ningún camino existente.
> - **Batería de integración completa repetida tras la enmienda** (`6f27aafc`, el disparador ensanchado a
>   `BEFORE UPDATE` con comparación de fila entera): **3142 verdes, 1 saltada, salida 0**, en **2 h 12 min 43 s**
>   (2026-11-19, 21:09 → 23:22). **El recuento es idéntico al de antes de la enmienda, que era la comprobación que
>   importaba**: no se añadió ni se quitó ninguna prueba, así que un número distinto habría sido un hallazgo
>   aunque saliera verde. Ensanchar el disparador no rompe ningún camino existente — el escrutinio pasa de una
>   columna a todas las de la tabla y **ninguna prueba de integración actualiza otra columna de una línea ya
>   volcada**, que es exactamente lo que la enmienda prohíbe.
> - Consecuencia nueva, anotada en mejoras §65: **un hueco en el espejo es ahora permanente**. Ningún camino de
>   producción puede abrirlo, pero si ocurre, el vaciado se detiene para siempre y hace falta intervención. **Qué
>   hace el operador en ese caso es trabajo de P9.**
> - **La base del owner sigue en 0074**: la 0075 no entra hasta que reconstruya la imagen, y eso se le avisa.

### P2 · El artefacto de copia y su manifiesto

> **P2 se encarga en cuatro trozos (decidido el 2026-11-19).** Tal como está escrita abajo lleva **siete** cosas:
> cliente de PostgreSQL en la imagen, volumen de destino, rol de base, volcado coordinado por instantánea,
> copia de audio, copia de carátulas, exportación del diario, y un manifiesto que las describe todas. Eso es
> exactamente el error que `.claude/rules/agent-boundaries.md` documenta y que ya me costó tres encargos agotados
> en M17 y otros tres en M18. D-384 dice que el **paquete de prueba** es uno solo; no dice nada sobre los encargos.
>
> | trozo | qué | por qué va solo |
> |---|---|---|
> | **P2a** | fontanería: `postgresql-client` en la imagen de `api`, volumen `backups` en `/backups`, rol `melora_backup` en el script de inicialización, ajustes y `.env.example` | sin lógica y sin pruebas de integración; **no es una migración**, así que no arrastra la batería de 3 h |
> | **P2b** | el volcado: `pg_dump -Fc` con `pg_export_snapshot()`, H_b y la revisión de Alembic leídas de **esa** instantánea, disciplina `.partial`, manifiesto escrito el último con `os.replace` | es el núcleo, y el manifiesto **se fija aquí** con los campos de ficheros y diario marcados «ausentes hasta P2c/P2d», para que dos agentes no inventen dos esquemas |
> | **P2c** | la copia de ficheros: `media`, `artwork/**/original.*` y `artwork/avatars/**` completo | el volumen de trabajo está en recorrer y contar, no en decidir |
> | **P2d** | la exportación del diario: vaciado previo, cadena, recuento de líneas y su MAC | toca el escritor único y material del llavero; su coste está en las pruebas, que es la lección de M18 |
>
> Las pruebas de **integración** de cada trozo son encargos aparte de `test-verifier`, después, con el código ya
> puesto: quien implementa escribe las unitarias.

> **Estado de P2a: entregada el 2026-11-20.** La tabla de arriba dice que P2a «no es una migración, así que no
> arrastra la batería». **Eso resultó ser falso, y el motivo conviene retenerlo:** crear el rol no puede ir en una
> migración (`melora_owner` no tiene `CREATEROLE`), pero **concederle `SELECT` sí**, y es la única forma de que el
> permiso llegue a las 78 tablas sin una lista escrita a mano que envejece. Así que P2a terminó partida en dos: el
> rol lo crea el script de inicialización, y sus `GRANT` los trae la **migración 0076** — que sí arrastra la
> batería completa.
> - **Se retiró `GRANT pg_read_all_data`** del script antes de ejecutarlo en el clúster del owner (`547fa868`,
>   ADR-0044 §1): ese rol predefinido es global al clúster y alcanza `pg_authid.rolpassword`, o sea los
>   verificadores SCRAM de todos los roles. Medido, no supuesto.
> - **El script imprimía la contraseña del rol nuevo en claro.** La causa medida es el `;` del `SELECT format(…);`,
>   no `\gexec` como yo dije primero (ADR-0044 medición 17). Arreglado en `ef858665`, y en `d8405cba` la
>   contraseña además sale de `argv` con `\getenv`. La de desarrollo **no se rota**, por decisión del owner (D-388).
> - **Orden corregido: el rol antes que la migración.** Al revés es imposible — `GRANT … TO melora_backup` falla con
>   «role does not exist» — y una migración tolerante habría dejado la batería de 2 h **vacua**.
> - `pg_dump -Fc` real **como el rol de copia**: salida 0, **475 983 bytes**, cero avisos. `has_table_privilege` no
>   demuestra que la lista de permisos **baste**; el volcado sí.
> - **Batería de integración completa, exigida por `.claude/rules/server.md`: 3152 verdes, 1 saltada, salida 0**, en
>   **2 h 11 min 49 s** (2026-11-20). **3152 = 3142 + las 10 pruebas nuevas**, o sea cero regresiones y ninguna
>   prueba perdida: el recuento cuadra exactamente, que es la comprobación que importaba.
> - Además, una prueba de **arquitectura** (`1d4fc3c0`, 0,16 s) que lee la 0076 con `importlib` y comprueba sus
>   cuatro sentencias y que no emite ninguna escritura. Hace falta porque `melora_ci` **ya está en `head`**: la
>   prueba de integración mide el estado del clúster, así que no vería una migración vaciada.

#### El manifiesto se fija aquí, entero, antes de encargar nada

Tres trozos distintos escriben en él, así que si no está fijado de antemano **cada agente inventará su esquema** y
el tercero reescribirá el del primero. Los campos que un trozo todavía no produce van **presentes y a `null`**, no
ausentes: es la misma lección de `aditivo-no-basta-si-el-parser-discrimina`, que ya rompió un cliente instalado por
elegir el tipo según la presencia de una clave.

```jsonc
{
  "manifest_version": 1,            // entero. Lo primero que lee el lector; si no lo entiende, se niega
  "instance_id": "…",               // UUID de la instancia (ADR-0044 §4)
  "started_at": "…", "finished_at": "…",   // ISO-8601 UTC
  "database": {                            // P2b
    "file": "database.dump",          // corregido 2026-11-20: decia `dump.pgcustom`; manda lo que P2b escribe
    "format": "custom",               // corregido 2026-11-20: decia `pgcustom`
    "sha256": "…", "bytes": 0,
    "alembic_revision": "…",               // leida de LA MISMA instantanea que el volcado
    "journal_generation": 0,               // H_b, de la misma instantanea
    "pg_dump_version": "…", "server_version": "…"   // el cliente puede ser mas nuevo que el servidor
  },
  "keyring": {                             // nunca una clave: solo QUE VERSIONES hacen falta (ADR-0004 §6.1 regla 5)
    "key_versions_required": [0],          // conjunto ordenado, NO escalar. Corregido el 2026-11-20, ver abajo
    "digest_key_versions_required": [0]
  },
  "files": null,                           // P2C lo rellena: por conjunto (media, artwork, avatars),
                                           // con recuento, bytes y la raiz relativa de cada uno
  "journal_export": null                   // P2D lo rellena: generacion, sha256, numero de lineas y su MAC
}
```

**Reglas que valen para los tres trozos:**
- **El manifiesto se escribe el último**, a un temporal del mismo directorio, `fsync`, y `os.replace` sobre el
  nombre final — la mecánica ya probada de `checkpoint.py:110-117`. Es **la prueba de que la copia está completa**.
- **Nunca una clave, ni un secreto, ni una contraseña.** Sólo **qué versiones** del llavero harían falta.
- **`manifest_version` es obligatorio y se comprueba antes que nada.** Un lector que no entiende la versión se
  niega en vez de adivinar.
- Las **rutas son relativas** al directorio de la copia, para que mover la copia no la invalide.

##### Corrección del esquema del manifiesto (2026-11-20, antes de encargar P2b)

Las dos versiones del llavero estaban escritas como **escalares**, y es un defecto del esquema, no una
simplificación. **ADR-0004 §6.1 regla 5** dice que el manifiesto registra *«qué `key_version` y qué
`digest_key_version` necesita … para que el operador sepa qué **versiones** del llavero debe conservar»*, y la
**regla 6** que *«ninguna versión del llavero se destruye mientras un backup retenido la necesite»*. La prueba que
discrimina: en cuanto haya filas en **dos** versiones —que es exactamente lo que deja una rotación— un escalar no
puede expresar lo que hay que conservar, y la regla 6 se incumple destruyendo una versión que la copia necesita.

`manifest_version` **sigue siendo 1**: ningún manifiesto se ha escrito nunca, así que esto es fijar el formato
antes del primer uso, no una migración de formato.

##### El orden entre el volcado y los ficheros, y el bloque `files` (2026-11-21, antes de encargar P2c)

Ni el ADR ni esta especificación lo fijaban. Se fija aquí, porque si no cada trozo de P2c lo inventaría distinto.

**1. La copia de ficheros va FUERA de la transacción de la instantánea, y DESPUÉS del volcado.**

*Fuera*, porque los ficheros no están en la instantánea de PostgreSQL de ninguna manera: mantener abierta una
transacción `REPEATABLE READ` mientras se copian **~972 MB** —cuyo tiempo real sigue **sin medir**— sólo serviría
para frenar el `vacuum` del clúster sin ganar ninguna coherencia.

*Después*, y este es el argumento que decide, porque **las dos direcciones de incoherencia no son simétricas**:

- un **fichero en la copia sin su fila** es basura inocua, que una restauración puede ignorar;
- una **fila `audio_asset.state = 'available'` sin su fichero** rompe un invariante **documentado** del proyecto
  (`acquisition/publication.py:33`) y del que depende qué se considera reproducible
  (`media/playable_assets.py:21`).

Con *copiar primero*, **toda descarga** de la ventana cae en la dirección mala, y el worker descarga continuamente.
Con *volcar primero*, sólo caen los **borrados** de la ventana, que son mucho más raros. Se elige la que minimiza la
dirección dañina, y se dice que **no es atomicidad**: es una ventana acotada y una dirección preferida.

**2. La ventana que queda no se tapa: se registra.** Un borrado durante la copia aún puede dejar una fila
`available` sin fichero, así que la copia **anota lo que copió** y cualquier activo que el volcado dé por
disponible y cuyo fichero no se copió. **Qué hace la restauración con esa lista es trabajo de P3**, no de P2c. Para
poder compararlo hace falta leer los activos disponibles **dentro de la misma instantánea** que el volcado, o sea
un **quinto lector** junto a los cuatro de P2b; va en su propio trozo.

**3. Esquema concreto del bloque `files`**, para que P2c no lo invente:

```jsonc
"files": {
  "sets": {                      // una entrada por conjunto; las claves son fijas
    "media":   { "root": "media",   "files": 0, "bytes": 0, "vanished": [] },
    "artwork": { "root": "artwork", "files": 0, "bytes": 0, "vanished": [] },
    "avatars": { "root": "avatars", "files": 0, "bytes": 0, "vanished": [] }
  },
  "missing_available_assets": []  // claves de activos que el volcado da por 'available' y no se copiaron
}
```

- `root` es **relativo al directorio de la copia**, como el resto de rutas del manifiesto.
- `files` y `bytes` son recuentos de lo **realmente copiado**, no de lo que se esperaba.
- Los tres conjuntos van **siempre presentes**, aunque estén vacíos — `avatars` hoy lo está (medido: 0 ficheros
  frente a 409 `original.*`), y una clave ausente volvería a ser el defecto del discriminador por presencia.
- `vanished` (añadido el 2026-11-21, al implementar la copia) son las rutas **relativas al conjunto** de los
  ficheros que **desaparecieron entre el recorrido y la apertura**: la ventana de borrado que se decidió registrar y
  no tapar. Va siempre presente y vacío es lo normal. **No es lo mismo que `missing_available_assets`**: éste es la
  evidencia directa de lo que la copia vio desaparecer, y aquél el resultado de **comparar** con los activos que el
  volcado da por disponibles, que es una comprobación más fuerte y necesita el quinto lector.
- `missing_available_assets` va **siempre presente**, y vacío es lo normal.

##### El bloque `journal_export` y dónde cae el vaciado (2026-11-21, antes de encargar P2d)

**1. El vaciado va ANTES del volcado, y necesita otro motor.** `flush_and_checkpoint` **escribe** (marca
`journaled_at`), y el rol de la copia, `melora_backup`, es de **sólo lectura**: no puede vaciar. Así que P2d
recibe un motor con permiso de escritura, aparte del de la copia, y el orden completo de una copia queda:

> vaciar el diario → volcar (en la instantánea) → copiar ficheros → exportar el diario → manifiesto

*Antes* del volcado, para que el volcado contenga el espejo **ya marcado** y no filas pendientes que el fichero
exportado sí tiene. No se finge atomicidad: entre el vaciado y la exportación pueden anexarse líneas nuevas, así
que el manifiesto registra **las dos** generaciones —la que el volcado vio (`database.journal_generation`, leída
de la instantánea) y la punta del fichero exportado (`journal_export.last_generation`)— y reconciliarlas es
trabajo de P4.

**2. Un vaciado que falla hace fallar la copia.** Es *fail closed*, y el motivo es que una copia que omite en
silencio entradas del diario de seguridad es peor que una copia que no existe: el diario es el registro
inviolable, y su valor entero está en que no le falte nada sin avisar.

**3. Sin diario no hay copia.** Una instancia en marcha **siempre** tiene diario con al menos una línea
(`initialize_journal` escribe `journal_initialized` al arrancar), así que un `journal.jsonl` ausente o vacío
significa que algo va mal: **fallo cerrado**, no un bloque con campos nulos. Eso evita además volver a meter
campos anulables en el manifiesto.

**4. Esquema concreto:**

```jsonc
"journal_export": {
  "file": "journal.jsonl",   // relativo al directorio de la copia
  "sha256": "…",             // del FICHERO exportado, integridad de bytes
  "lines": 0,                // numero de lineas; con la cadena, detecta truncamiento
  "last_generation": 0,      // punta del fichero exportado
  "last_sha256": "…",        // hash de la ultima linea: punta de la CADENA
  "key_version": 1,          // version del llavero con la que se calculo el MAC
  "mac": "…"                 // `checkpoint_mac` sobre {instance_id, key_version, last_generation, last_sha256}
}
```

El MAC **reutiliza `checkpoint_mac`** en vez de inventar otro: es la misma primitiva ya verificada que firma el
checkpoint, con la misma semántica (la punta de la cadena, atada a la instancia), y así una restauración puede
comprobar que la exportación es íntegra **y de esta instancia**. `key_version` entra en el manifiesto y por tanto
en `keyring.key_versions_required`, que es lo que la regla 6 de ADR-0004 §6.1 necesita para no destruir una
versión que una copia retenida aún usa.

De dónde sale cada conjunto, y **los dos tienen que leerse en la conexión de la instantánea**, no con un motor
propio:
- `key_versions_required`: la consulta de `read_key_versions_in_use` (`data/keyring_check.py:81`), que es una
  `UNION` sobre las tablas con ciphertext y con digests.
- `digest_key_versions_required`: las versiones de `k_tombstone` ya referenciadas,
  `read_tombstone_key_versions` (`audit/tombstone.py:139`).

**Las dos funciones existentes reciben un `database_url` y abren su propio motor**, o sea su propia transacción:
llamarlas tal cual daría un manifiesto que **no describe el volcado**. P2b necesita variantes que reciban una
`AsyncConnection`.

##### Qué NO lleva el volcado (D-389, decidido por el owner el 2026-11-20; ampliado por D-390)

`pg_dump --exclude-table-data` para **`session`, `refresh_token`, `credential_reset`, `invitation` y
`lastfm_link_pending`** (la quinta la añade **D-390**: guarda `token_hash` y `token_ciphertext` de un enlace de
Last.fm a medias, de un solo uso): la estructura se mantiene, las filas no. **`lastfm_link` SÍ entra**: su
`session_key_ciphertext` es una credencial duradera de una cuenta ya enlazada. La prueba
`tests/integration/test_backup_table_classification.py` clasifica de forma cerrada todas las tablas de `public` y
falla si aparece una sin clasificar, para que una tabla futura con material de sesión no entre sola. Una restauración detectada ya revoca las sesiones (D-89) y las invitaciones
(D-385), así que no se pierde nada que el diseño prometa, y se gana que una sesión revocada **no resucite si la
restauración pasa inadvertida** (§8.3 admite que la detección tiene un límite honesto). Medido antes de preguntar:
las cuatro tablas de D-389 guardan **hashes** (`access_token_hash`, `token_hash`), no tokens usables, así que lo que se
retira del artefacto son los **metadatos de dispositivo** (`device_name`, `platform`, `device_id`) y la posibilidad
de resurrección, no credenciales en claro.

Obliga a **enmendar ADR-0004 §8.1**, que dice «todo `UserPrivateState`» y nombra «invitaciones como hash» como
contenido de la copia.

##### P2b se encarga en TRES piezas (2026-11-20)

La tabla de arriba partió P2 en cuatro para no repetir el error de M17 y M18, y **P2b sigue siendo demasiado para
un encargo**: lleva el modelo del manifiesto, la escritura atómica, dos lectores nuevos, un subproceso externo y la
disciplina de `.partial`. Se parte así, en este orden:

| pieza | qué | por qué va sola |
|---|---|---|
| **P2b-1** | el modelo del manifiesto y su escritor atómico, con pruebas **unitarias** | es **puro**: no toca la base ni `pg_dump`, así que se prueba entero sin infraestructura |
| **P2b-2** | los lectores que reciben una `AsyncConnection`: H_b, revisión de Alembic y los dos conjuntos de versiones | el trabajo está en **dónde** pueden vivir, no en la consulta (ver la restricción de abajo) |
| **P2b-3** | la orquestación: `REPEATABLE READ` + `pg_export_snapshot()`, `pg_dump -Fc --snapshot=`, `.partial`, `fsync` del directorio y renombrado | es el único trozo con un proceso externo y rutas del sistema de ficheros |

Las pruebas de **integración** de las tres van a `test-verifier` después, con el código ya puesto.

###### La restricción que decide dónde vive P2b-2

`tests/architecture/test_security_journal_single_writer.py` falla si **cualquier** fichero de `src/melora/` fuera
de `platform/security_journal/` contiene la cadena `security_journal_state`, `security_journal_entry` o
`journal.jsonl`. La lista de migraciones exentas es explícita y cerrada. O sea: **el módulo de copia no puede leer
H_b por su cuenta**; la función que lo lea tiene que vivir dentro del paquete del diario.

Y `read_mirror_state` (`security_journal/startup.py:63`) **recibe un `engine`**, no una conexión: abre su propia
transacción, así que tal cual daría un valor de **fuera** de la instantánea. Hace falta una variante que reciba la
`AsyncConnection` de la instantánea. Lo mismo vale para `read_key_versions_in_use` y
`read_tombstone_key_versions`, que también abren su propio motor.

**Dato ya medido que ahorra una duda:** `melora_backup` **sí** tiene `SELECT` sobre `alembic_version` y sobre las
tablas del espejo — lo demuestra `test_no_user_object_lacks_select`, que recorre `pg_class` y exige que **ningún**
objeto de usuario le falte, y pasó en la batería del 2026-11-20.

**Y un aviso que sale de la revisión de P1, para P2b y P3:** una restauración de **sólo datos** sobre un esquema ya
migrado **dispara R-2 en cada fila del diario que venga ya marcada** (`journaled_at` no nulo ⇒ `ME015`). Un
`pg_restore` completo no tiene el problema, porque crea los disparadores **después** de los datos. Hay que elegir
el modo de restauración a sabiendas y dejarlo escrito, no descubrirlo con un fallo.

Cuatro cosas, y el manifiesto **se escribe el último y de forma atómica**, porque es la prueba de que la copia está
completa (§3, «qué es una copia buena»):

1. volcado lógico de **`melora` sola** — no del volumen, que se llevaría también `melora_ci`;
2. `/data/media` (el audio por sha256);
3. los originales persistentes de `artwork` (`**/original.*`, sin los `<perfil>.webp`; D-253);
4. exportación del diario de seguridad, **vaciado antes** para que la exportación incluya lo pendiente.

El manifiesto registra `instance_id`, la generación de borrado máxima contenida en el volcado, las `key_version` y
`digest_key_version` requeridas (§8.1) y —añadido aquí— **la revisión de Alembic del volcado**.

**Orden, tomado del sector:** Immich documenta hacer **la base primero y los ficheros después** cuando no se puede
parar el servidor; al revés, la base restaurada apunta a ficheros que la copia no tiene
(`m25-backup-research.md`). Melora copia en ese orden.

### P3 · La orden de restauración en el anfitrión y el marcador S1

#### El modo de restauración, decidido antes de encargarlo (2026-11-21)

La propia especificación avisaba de esto sin resolverlo: **una restauración de sólo datos sobre un esquema ya
migrado dispara R-2 en cada fila del diario que venga ya marcada** (`journaled_at` no nulo ⇒ `ME015`). Hay que
elegir a sabiendas, no descubrirlo con un fallo.

**Decisión: restauración completa con `pg_restore --clean --if-exists`, nunca `--data-only`.** Los motivos, en
orden de peso:

1. Un volcado *custom* completo **crea los disparadores después de los datos**, así que R-2 no ve ninguna de las
   filas restauradas. Con `--data-only` los disparadores ya existen y la restauración muere a mitad.
2. El volcado lleva **el esquema de su propia revisión de Alembic**, así que restaurarlo completo deja la base
   exactamente en el estado del volcado — que es lo que una restauración promete. Con sólo datos, el esquema
   sería el de hoy y los datos de ayer: una mezcla que nadie ha probado.
3. `--clean --if-exists` no necesita borrar la base, que `melora_owner` **no puede** hacer (no es superusuario ni
   tiene `CREATEDB`, medido en P2a) y que además no se puede hacer estando conectado a ella.

**Y la restauración se niega si el volcado es más nuevo que el código**, que ya estaba decidido (punto 9 de las
decisiones de ADR-0044): si la revisión de Alembic del manifiesto **no está** en el historial que la imagen
conoce, se para **antes de tocar nada**. El arranque sólo migra hacia delante, así que una base más nueva que el
código no es recuperable, y descubrirlo después de haber sobrescrito los volúmenes sería lo peor posible.

**El orden de la restauración, que es el inverso del de la copia:**

> escribir el marcador **S1** → validar el manifiesto → restaurar la base → restaurar los ficheros → dejar el
> diario en su sitio

**S1 va primero y antes de tocar la base** porque es lo único que hace detectable una restauración de un volcado
**sin** borrados posteriores (ADR-0004 §8.3, «límite honesto de la detección»). Si el proceso muere a mitad, el
marcador ya está puesto y la compuerta sigue cerrada: el fallo seguro es «reconciliación pendiente», no «todo en
orden».

#### Tres decisiones más de la restauración, con lo medido delante

**1. La base se restaura en UNA transacción** (`--single-transaction`). Si falla a mitad, la base se queda **como
estaba** en vez de medio restaurada, que es el peor estado posible: ni el de antes ni el del volcado. Se puede
porque la restauración corre con los servicios **parados**, así que no hay nadie peleando por los bloqueos, y
porque no se usa `--jobs` (incompatible con una sola transacción y sin sentido aquí: el volcado de esta instancia
tarda segundos).

**2. Los ficheros se sobrescriben, pero NO se borra nada.** Un fichero que sobre tras la restauración es
**basura invisible**: el audio y las carátulas sólo se alcanzan desde filas de la base, así que un fichero sin
fila no se sirve a nadie. Borrar, en cambio, es irreversible, y hacerlo a partir de un listado que acaba de
restaurarse es exactamente el momento de menos confianza. **El barrido de huérfanos es trabajo de P7**, junto con
la retención. Esto además deja intactos los derivados de carátulas (`<perfil>.webp`), que no viajan en la copia
(D-253) y se regeneran.

**3. Los ficheros restaurados quedan en `0600` y sus directorios en `0700`.** Esto **endurece** lo que hay hoy, y
conviene decirlo en vez de que aparezca como sorpresa. Medido dentro del contenedor: los 184 ficheros de medios
están en **644**, las 406 carátulas en **640**, y los 663 + 325 directorios en **755**, todo de `uid 999:999`.
Como `api` y `worker` corren con **ese mismo uid**, restaurar en `0600/0700` no cambia nada funcional, y no hay
ninguna razón para que los ficheros de los usuarios sean legibles por «otros» dentro del contenedor. Si algún día
un despliegue necesita lectura por grupo —por ejemplo un *bind* del anfitrión leído por otro usuario—, eso es una
decisión de despliegue que habrá que plantear entonces, no un supuesto que se arrastra.

`melora restore`, con `api` y `worker` **parados**. Escribe `/data/instance/restore-pending` (señal **S1**) como
primer paso, **antes** de tocar la base: es lo que hace detectable una restauración de un volcado sin borrados
posteriores (§8.3, «límite honesto de la detección»).

El prototipo **no dibuja ninguna restauración** (medido: la tarjeta de Almacenamiento sólo tiene copia nocturna,
última copia y «Back up now»), así que restaurar **no** tiene API ni pantalla. Es coherente con §8.6: la autoridad
sobre una restauración es de quien controla el anfitrión, el `.env` y el llavero.

### P4 · La compuerta S1-S5 y la reconciliación

#### Reparto del paso 1 entre P4 y P9 (decidido el 2026-11-21, antes de implementarlo)

El paso 1 de §8.4 dice dos cosas en una frase: *«leer y validar el diario (S4) y comprobar el llavero (S5)»* y
*«fusionar con cualquier exportación aportada por el operador: unión por `generation`…»*.

**Lo primero es de P4. Lo segundo es de P9.** Motivo: una exportación **aportada por el operador** sólo existe en
los caminos de pérdida —el diario se perdió y el operador trae el de una copia—, que es precisamente el enunciado
de P9 (*«los caminos de pérdida y la restauración histórica»*), y necesita la mecánica de **importar** una
exportación, que P4 no tiene. Implementar media fusión en P4 sería peor que no tenerla: parecería que el caso está
cubierto.

P4 deja por tanto la reconciliación completa **para el caso normal** —el diario está y es el de esta instancia— y
P9 añade la fusión con sus dos fallos cerrados (dos registros distintos con la misma generación, o dos seudónimos
distintos para el mismo `subject_digest`). Queda escrito aquí para que no se lea como un olvido.

#### Tres decisiones de la ronda dos de P4 (2026-11-21, antes de implementarlas)

Las tres salen de las dos puertas de cierre, que bloquearon P4, y de lo medido al verificar sus hallazgos. Están
aquí y no sólo en `improvements.md` porque condicionan **cómo** se implementa lo que queda.

**1. El rol: la reconciliación corre como `melora_owner`.** Enmienda a ADR-0004 §8.4, ya aplicada (commit
`e6e72f25`). El motivo es que la guarda «sólo con la reconciliación reclamada» no impone nada mientras `melora_app`
tenga `UPDATE` sobre la reclamación: puede ponerse en `running` y llamar a las tres funciones privilegiadas en la
misma transacción, que leen la fila sin confirmar.

**2. El orden del arranque, no una bandera.** La preparación del diario se parte en
**verificar (sólo S4) → compuerta → reconciliar → inicializar y vaciar**. Dos razones, y la segunda es la que
descarta la alternativa:

- El rechazo de hoy convierte **S2 en fallo cerrado**, y la tabla de señales de ADR-0010 §3.3.3 dice que S2 es
  «pendiente». El mensaje del rechazo **nombra el escenario de la restauración**, así que el código identifica el
  caso para el que P4 existe y aborta antes de que la compuerta lo vea.
- Y condicionar el arreglo a la señal «el diario va por delante» **no basta**: con `J_max == H_db` y filas
  pendientes de un vaciado interrumpido, el vaciado se ejecuta, la fila pendiente no es la última línea y el
  arranque la declara corrupta. La compuerta tampoco se evalúa. Con el orden partido, da igual qué señal cerró la
  compuerta.

`_require_tail_matches_mirror` **se queda intacta** para el vaciado de servicio: ahí la guarda sí debe ser
estricta, porque fuera de una restauración el fichero no puede ir por delante del espejo.

**3. El paso 2 en una restauración no anexa: marca.** `append_missing_tombstones` es hoy una llamada directa a
`flush_and_checkpoint`, cuya guarda lanza `JournalCorrupt` justo en la condición del escenario. El acotado viene de
las generaciones: el contador y la fila se confirman en la misma transacción, así que `H_db` es la generación máxima
del espejo y toda fila pendiente cumple `generación ≤ H_db ≤ J_max`. O sea que **todas están ya en el fichero**. El
paso 2 debe contrastar cada pendiente **con la línea de su propia generación** —`read_journal_fields` ya las entrega
indexadas así— y marcar `journaled_at`, con fallo cerrado si la línea no coincide. Que *falten* líneas del fichero
es el caso simétrico, y es el que **P5** convierte en fallo cerrado.

La función vive en `platform/security_journal/` (lo exige la prueba de arquitectura de escritor único) y toma el
cerrojo del diario.

**4. Dónde van las reaplicaciones de estado de seguridad: paso 4b, sin renumerar.** La tabla por `kind` de más
abajo necesita un paso propio, y tiene que ir **antes de la purga**, porque si el Owner A transfirió a B y luego se
borró a A, la base restaurada tiene a A como único Owner y la purga fallaría con `LAST_OWNER` en cada arranque.

Se numera **4b** y **no se renumera la secuencia**, aunque hoy sería barato: los números del 0 al 8 ya están
congelados en sitios que no se pueden editar —los mensajes de commit, el cuerpo SQL de la 0079 («se audita una vez
en el paso 8»), que la 0081 reutiliza, y la propia acta de la revisión—. Tras renumerar, «paso 6» significaría dos
cosas según la fecha. `failed_step` registra **4** con un `error_code` propio, que es lo que esa columna necesita
distinguir.

**Y una advertencia sobre el alcance de la tabla por `kind`:** de los nueve tipos, dos no reaplican nada, uno ya
está, **dos son de P6** —`credential_changed`, cuyo `payload` no basta ni debe bastar (D-88), y
`external_account_unlinked`, **cuyo tipo todavía no existe** y que una prueba de arquitectura afirma hoy que no
existe— y **cinco son el hueco de P4**.

#### Pasos 6 y 7: dos decisiones más, con lo medido delante (2026-11-21)

**1. El paso 6 necesita una tercera función `SECURITY DEFINER` con el mismo guarda.** Medido con
`has_function_privilege`: `melora_app` **no** puede ejecutar `audit_purge_expired_batch` y `melora_worker` **sí**
(la migración 0008 se la concedió a él). Y no hay salida más barata: `api` **descarta las credenciales del
propietario** tras migrar (ADR-0010 §3.3.1 paso 1) y **no recibe la contraseña del worker**; y el worker **no
puede hacerlo después**, porque no reclama nada hasta que la compuerta abre. O sea que, o la reconciliación lo
hace, o no se hace antes de servir.

Así que: función `SECURITY DEFINER` propiedad de `melora_owner`, con `EXECUTE` sólo para `melora_app` y **el mismo
guarda que las otras dos** (`restore_reconciliation.state = 'running'`). Es la tercera, y eso **no** es un patrón
que se nos escape: las tres existen por la misma razón —la reconciliación necesita, y sólo mientras dura, tres
capacidades que la aplicación no debe tener el resto del tiempo— y el guarda las ata a la única ventana en que la
instancia no sirve.

**2. `catalog_merge_moved_row` NO se recorre en la verificación, y es correcto.** §8.4 paso 7 dice «la unión de
sus dos listas», y el registro tiene dos: `USER_SCOPED_TABLES` y `CASCADE_DELETED_USER_TABLES`, y la segunda
contiene sólo esa tabla. Pero:

- `melora_app` tiene **cero privilegios** sobre ella por decisión expresa (ADR-0043, D-363), así que leerla exigiría
  **una cuarta** función privilegiada;
- y la comprobación sería **estructuralmente redundante**: su clave foránea es `ON DELETE CASCADE` hacia
  `app_user`, así que **no puede existir una fila suya sin su fila de usuario**, y `app_user.id` **sí** se verifica.

**El invariante no es una creencia: lo vigila una prueba.** `tests/integration/test_user_scoped_tables_registry.py`
exige que la **unión** de las dos listas cubra todas las tablas con columna de usuario (línea 34) y recorre la
segunda comprobando su cascada (línea 49). Si algún día esa cascada deja de ser `CASCADE`, esa prueba se pone roja
**y entonces** hay que revisar esta decisión. Queda dicho aquí para que ese día se sepa por qué.

#### El paso 5 no puede llamar la rutina de borrado tal cual: vuelve a escribir en el diario (2026-11-21)

§8.5 insiste en que la purga use **la misma rutina** que el borrado normal, y con razón: dos rutinas que deban
hacer lo mismo divergen. Pero la rutina que existe —`public.delete_user_account(uuid, text)`, `SECURITY DEFINER`
de la migración 0064— **sube `journal_generation` e inserta una entrada `user_deleted` en el espejo** (líneas
226-243 de esa migración). En una reconciliación esos borrados **ya están en el diario**: llamarla por cada
identidad resucitada **duplicaría entradas y subiría el contador**, y eso rompe de frente la aserción del paso 8
(`journal_generation = max(H_db, J_max)`).

**Decisión: se añade un modo reconciliación a la MISMA rutina** (migración 0079), que **omite el apunte en el
diario y la subida del contador**. Todo lo demás es idéntico, que es lo que §8.5 pide. No se escribe una segunda
rutina «parecida»: el riesgo que §8.5 señala es exactamente ése.

Dos cosas que **ya están bien** y no hay que tocar:
- **La entrada de auditoría `users.delete` la escribe el llamador en Python**, no la función SQL (medido:
  `identity/user_deletion.py` paso 1). Así que en reconciliación basta con **no escribirla**, que es justo lo que
  §8.4 paso 5 pide (*«la reconciliación se audita una sola vez en el paso 8»*).
- **El tombstone ya es idempotente**: la función inserta con `ON CONFLICT DO NOTHING`, así que con el tombstone ya
  restaurado por el paso 3 **se queda el del diario** y no genera un seudónimo nuevo.

Y para no romper a quien ya la llama: la firma de dos argumentos **se conserva** como envoltorio que pasa el modo
normal, de modo que el resto del servidor y la prueba de arquitectura que fija esa firma siguen valiendo.

#### El paso 3 no puede correr como `melora_app`, y la salida NO es concederle el permiso (2026-11-21)

**Medido:** `melora_app` tiene **sólo `SELECT`** sobre `user_tombstone` (`has_table_privilege`: INSERT, UPDATE y
DELETE en `false`; la migración **0009** le quitó el INSERT), y el borrado normal inserta el tombstone desde una
función **`SECURITY DEFINER`** propiedad de `melora_owner` que la migración **0064** describe como *«la única
vía»*. Pero §8.4 dice que la reconciliación corre **con `melora_app`**. O sea que el paso 3, tal como está
especificado, **no se puede ejecutar**.

**Decisión: el paso 3 escribe por una función `SECURITY DEFINER`, como el borrado.** No se le concede `INSERT` a
`melora_app`, porque eso abriría a **toda la aplicación** una capacidad que la 0009 retiró a propósito y que la
0064 canaliza por un único camino auditado. Es el mismo razonamiento por el que P1 decidió no tener **ninguna
rama por rol**.

**Y la función sólo funciona mientras una reconciliación está reclamada.** Comprueba
`restore_reconciliation.state = 'running'` y se niega si no lo está. Esa condición no es decoración: es la que
hace que la capacidad privilegiada exista **únicamente cuando la compuerta está cerrada y la instancia no sirve**.
Fuera de una reconciliación, `melora_app` sigue sin poder escribir tombstones por ninguna vía nueva.

Coste aceptado: una migración más (la 0078). Se paga una sola batería de integración completa al cerrar P4, con
todos los trozos puestos.

#### El vocabulario de ADR-0004 §8.2/§8.4 está DESFASADO: las dos tablas que nombra no existen (2026-11-21)

**Medido en el esquema real** antes de encargar el paso 3, y hay que decirlo porque un agente que lea el ADR al
pie de la letra **crearía una tabla duplicada**:

| ADR-0004 dice | Lo que existe de verdad |
|---|---|
| `tombstone_journal_entry(generation PK, tombstone_id, journaled_at)` | **`security_journal_entry`**`(generation, kind, subject_digest, digest_key_version, tombstone_id, payload, at, journaled_at)` |
| contador `deletion_generation` en una fila única | **`security_journal_state`**`(id, instance_id, journal_generation)` |

`deletion_generation` **no existe en ninguna columna de la base** (comprobado: 0 coincidencias en
`information_schema`). M24a **generalizó** el espejo de tombstones al diario de seguridad con sus nueve tipos, y
el ADR se quedó con los nombres de antes. Así que:

- *«insertar … y su `tombstone_journal_entry`»* (paso 3) significa **la fila del espejo en
  `security_journal_entry`**, y ésa la pone el bucle de reproducción de ADR-0044 §6.3, generación por generación.
  El paso 3 sólo tiene que devolver la fila de **`user_tombstone`**.
- *«`deletion_generation := max(H_db, J_max)`»* (paso 8) significa **`security_journal_state.journal_generation`**,
  y con el bucle de §6.3 pasa de asignación a **aserción**.

Esto **no reabre ninguna decisión**: es la misma cosa con el nombre que de verdad tiene.

#### AVISO para quien escriba `tombstones_overridden`: la forma del `payload` la fijó el LECTOR (2026-11-21)

**Nadie escribe ese tipo todavía** (medido: aparece en la tupla de 0056, en `format.py` y con su `KindClass` en
`writer.py`, pero no hay ningún escritor), y ADR-0004 lo describe sólo como *«lista de `subject_digest`»*, mientras
el formato v:1 obliga además a que **cada línea** lleve un `subject_digest`. Al implementar el paso 1 hubo que
elegir, y la elección es:

> **superados = el `subject_digest` de la línea ∪ `payload["subject_digests"]`** (lista de hex, opcional). Un
> `subject_digests` mal formado es **fallo cerrado**.

**Por qué importa decirlo en voz alta y no dejarlo en el código:** si el escritor futuro —la restauración
histórica de §8.6, o P9— usa otra forma (por ejemplo sólo `payload["digests"]`), el lector **no vería los
superados** y la reconciliación trataría como vigentes borrados que alguien decidió anular: **resucitaría
identidades en silencio**, que es el peor fallo posible de este subsistema. Quien escriba el tipo tiene que
**usar esta forma o cambiar el lector a la vez**, y añadir una prueba que ate las dos mitades.

El cuerpo del milestone, y lo que hoy **no existe**: `api_entrypoint.py:14` lo dice («los pasos 3-5 no existen
todavía: son M25»), y no hay ninguna tabla `restore_reconciliation`. Se implementa tal como está especificado en
§8.3-§8.5 y D-94, con la fase A de contención **por digest** antes de la fase B de purga, y con las sesiones y las
invitaciones revocadas en la fase A (D-89, D-385).

**Va después de las migraciones y antes del bootstrap del Owner**, que es donde el orden actual deja el hueco:
hoy la secuencia es migraciones → relleno de digests → arranque del diario → bootstrap.

**Pero §8.4 no es implementable tal cual, y conviene decirlo antes de encargarlo.** §8.4 se escribió cuando el
diario era **sólo de tombstones**: su secuencia habla de tombstones y nada más. El diario **tal como se
construyó** en M24a tiene **nueve tipos**, cadena de hashes y una ruta distinta, y uno de ellos
(`permissions_changed`) no aparece en la lista de ADR-0004. La tabla de abajo es el hueco que P4 tiene que
rellenar, y sale de los `payload` que fija **ADR-0039 §6**, que ya se diseñaron «con el estado completo y no la
diferencia, para que reaplicar sea idempotente y gane el más reciente por sujeto y dimensión».

| `kind` | `payload` disponible | cómo se reaplica | si el sujeto no existe en la base restaurada |
|---|---|---|---|
| `journal_initialized` | `{}` | nada; marca el origen de la cadena | — |
| `user_deleted` | el tombstone entero | fase A y fase B de §8.4-§8.5 (contención por digest, purga, re-seudonimización) | se omite y se registra |
| `user_disabled` / `user_enabled` | `{}` | el tipo **es** el estado: desactivar o reactivar | se omite y se registra |
| `role_changed` | **medido: `{"from": …, "to": …}`**, no `{"role": …}` | fijar el rol de `to` | se omite y se registra |
| `permissions_changed` | **medido: `{"revoked": [...], "restored": [...]}`, que es la DIFERENCIA de esa operación**, no el conjunto completo | retirar `revoked` y restituir `restored`, aplicando **todas** las entradas posteriores al contador **en orden**: una sola no determina el estado | se omite y se registra |
| `owner_transferred` | `{"to_digest": …}`, sujeto = Owner saliente | **cuidado**: el paso 7 de D-94 exige **exactamente un Owner**, así que esto no se reaplica por entrada aislada sino resolviendo el estado final | se omite y se registra; si queda sin Owner, fallo cerrado |
| `credential_changed` | `{"via": "self" \| "admin_reset" \| "break_glass"}` | **el `payload` no basta para restaurar la credencial, y no debe bastar** (D-88 prohíbe hashes en el diario). La única reaplicación segura es **exigir un cambio de credencial**, que es exactamente `CREDENTIAL_RESET_REQUIRED` (P6) | se omite y se registra |
| `tombstones_overridden` | lista de `subject_digest` | supera los `user_deleted` anteriores para esos digests hasta esa generación | — |
| `external_account_unlinked` | `{"provider": …}` | *fail safe*: se vuelve a eliminar la credencial restaurada y el usuario reenlaza (ADR-0012). **El tipo todavía no existe**: lo añade P6 | se omite y se registra |

ADR-0039 lo había previsto: su lista de revisiones dice «revisar §6 si M25, al implementar la lectura, encuentra
que algún `payload` no basta para reaplicar». **Encontrado uno:** `credential_changed`. No es un defecto del
diseño del diario — es la razón de ser de `CREDENTIAL_RESET_REQUIRED`.

**P1 y P4 se diseñan juntos aunque P1 se entregue antes.** R-1 exige que `journal_generation` suba **exactamente
+1**, y el paso 8 de §8.4 lo fija a `max(H_db, J_max)`, que es un salto; el paso 3 además inserta filas del espejo
con generaciones del diario. Si el disparador de P1 se escribe sin conocer esos dos pasos, la reconciliación no
podrá cerrar. **Hay que decidir si el disparador admite una excepción acotada para la reconciliación** (por
ejemplo una función con `SECURITY DEFINER` o un rol propio) o si el cierre usa otro camino.

### P5 · Validación del checkpoint firmado al arrancar

`checkpoint.py` lo dice de sí mismo: «aquí sólo se ESCRIBE; su validación completa al arrancar es de M25». Es lo
único que detecta el **truncamiento de la cola** del diario, que la cadena de hashes por sí sola no ve (D-90). Si
la cola no coincide con el checkpoint ⇒ fallo cerrado.

> **Requisito añadido el 2026-11-19, de la auditoría de P1 (mejoras §65 punto 5), y es el que más valor tiene de
> esta pieza.** Hoy el arranque comprueba **una sola dirección**: rechaza que el **fichero vaya por delante** del
> espejo (`startup.py:96`, el mensaje de la base restaurada de una copia anterior). La dirección contraria —**el
> espejo dice que ya se volcó más de lo que el fichero tiene**— no la comprueba nadie, medido. Y esa es
> exactamente la huella que deja suprimir una línea marcándola como anexada antes de escribirla, que es la mitad
> de R-3 que la 0075 no puede cerrar con un disparador.
>
> P5 añade por tanto la comprobación **simétrica**: si `max(generation)` de las filas del espejo con
> `journaled_at NOT NULL` es mayor que la última generación de la cola del fichero ⇒ **el diario perdió líneas**
> ⇒ fallo cerrado, con un mensaje que distinga este caso del de la copia antigua. Sin esto, el endurecimiento de
> P1 deja una vía de **borrado silencioso de pruebas**, que es justo lo contrario de para qué existe el diario.

### P6 · Los dos restos de estado de seguridad

- **`credential_state` / `CREDENTIAL_RESET_REQUIRED`** (D-104, D-105): su escritor es la reconciliación, y
  ADR-0039 §306 dice que M25 lo añade al canje. Hoy el break-glass avisa de ello como consejo y no finge otra cosa
  (`owner_break_glass.py:84`, y la prueba de integración lo fija).
- **El tipo `external_account_unlinked`**: la migración 0056 lo excluyó a propósito — «lo añade M25 con su lector,
  en una migración propia que ampliará el CHECK». Reaplicarlo es *fail safe*: se vuelve a eliminar la credencial
  restaurada y el usuario vuelve a enlazar (ADR-0012).

### P7 · Copia nocturna, retención y API de administración

Lo que D-382 desbloquea. Tres decisiones que estaban aparcadas **esperando precisamente esto** y que ahora sí se
pueden cerrar, porque Melora ya sabe cuál es su copia más antigua:

1. **¿Puede caducar o compactarse el diario?** §8.2 dice que en v1 no, *porque* con copias delegadas Melora no
   sabía cuál era la copia más antigua. Con copias gestionadas, sí lo sabe. **Regla propuesta:** un registro se
   puede compactar sólo si **toda** copia restaurable es posterior a él. A ~300 bytes por registro no hay prisa,
   así que la recomendación es **dejarlo sin caducidad en M25** y anotar la regla; es la opción que no puede
   perder una garantía por un ahorro que no hace falta.
2. **¿Quién pone el marcador S1?** Con copias gestionadas, **lo pone `melora restore`** (P3). El operador a mano
   sigue siendo el camino válido para una restauración hecha por fuera.
3. **¿Qué es una copia buena, y qué pasa cuando una noche falla?** Ver §3.

### P8 · La pantalla de Almacenamiento

Del prototipo móvil (L1318-1327), hoy oculta en el cliente: interruptor «Nightly backup — At 03:00, external
disk», fila «Last backup — today 03:00» y acción «Back up now». Más el segmento «Copias» de la barra de disco
(B06 del inventario de M24b, que dependía de M25). El escritorio **no dibuja copias**, así que no se inventa.

Aplica `.claude/rules/ui-feedback.md`: «Back up now» responde en ≤ 100 ms, una copia en curso **no se puede
parecer a una pausa ni a un fallo**, y un fallo deja marca persistente.

### P9 · Los caminos de pérdida y la restauración histórica

**Esta pieza estaba en el selector que el owner aprobó** («y los caminos de pérdida») y se me cayó al escribir el
reparto; queda repuesta aquí. Son las órdenes de §8.6 y §8.7, todas de línea de órdenes y todas auditadas:

- `melora restore-historical --ignore-tombstones`: con los servicios parados, bandera explícita, el `instance_id`
  escrito a mano y **selección de las cuentas concretas** a resucitar (o `all` con segunda confirmación). Anexa
  primero un `tombstones_overridden` —tipo que **ya existe** en `JOURNAL_KINDS`— y los tombstones **no se borran**.
  Las cuentas vuelven **desactivadas** (D-93).
- `melora journal rebuild-from-db`: reconstruye el diario desde el espejo cuando se pierde el volumen `instance`
  **y la base no se ha restaurado**. Sin pérdida.
- `--accept-journal-loss`: el reconocimiento explícito y auditado de que hay borrados que **no se pueden conocer**
  y que esas cuentas resucitarán con su identidad real en la auditoría. Melora no puede saber cuáles; sólo puede
  obligar a reconocerlo.
- **Importar una exportación del diario** aportada por el operador, con la fusión por generación de §8.4 paso 1:
  dos registros distintos con la misma generación, o dos seudónimos para el mismo digest ⇒ fallo cerrado.

Sin P9 el milestone deja a Melora **fallando cerrada sin salida** en los tres casos de §8.7: el servidor no
arranca y no hay orden con la que desatascarlo.

## 2. Lo que el ADR de M25 tiene que decidir

`.claude/rules/architecture.md` exige ADR antes de tocar el backend, porque esto introduce un modelo operativo y
de despliegue. Las decisiones, con lo medido delante:

| decisión | lo medido | opciones |
|---|---|---|
| **Quién ejecuta `pg_dump` y con qué rol** | no está en la imagen de `api`; sí en el servicio `postgres` (16.15, igual que el servidor). `melora_app` tiene permisos por columna (§7.1) | (a) añadir el cliente 16 a la imagen de `api`; (b) ejecutarlo en el servicio de base de datos; (c) un servicio de copia propio. Hace falta decidir también **con qué rol**: un volcado completo no lo puede hacer un rol con permisos por columna |
| **Dónde cae la copia** | no hay ningún montaje de destino en el compose | montaje nuevo en los dos ficheros de compose. El volcado lleva todo el `UserPrivateState` **en claro**: el destino es una decisión de seguridad |
| **Copiar `/data/media` desde dónde** | `api` monta `media` en **sólo lectura**; el worker con escritura | quien copie necesita lectura; quien **restaure** necesita escritura, y por eso restaurar va con los servicios parados |
| **Atomicidad del manifiesto** | — | el manifiesto se escribe el último, con `fsync` y renombrado atómico. Una copia sin manifiesto **no es una copia** |
| **Volcado más nuevo que la imagen** | el arranque migra sólo **hacia delante** | se registra la revisión de Alembic en el manifiesto y la restauración **se niega** si el volcado es más nuevo que el código |
| **Compactación del diario** | ~300 bytes por registro; 28 KB hoy | la regla de P7.1; recomendación: no caducar en M25 |
| **Validación de un diario importado** | el checkpoint vive en `keyring`, que **no viaja** (D-383) | hay que decir con qué se valida una exportación aportada por el operador cuando su checkpoint no está |
| **Qué proceso hace la copia** | `api` monta `media:ro`, `artwork`, `instance` y `keyring:ro`; el **worker** monta `media` con escritura, `instance:ro` y **no monta `artwork`**; el diario tiene **un solo escritor**, pero el *scheduler* vive en el worker | la copia nocturna la programa el worker y la copia necesita leer `artwork`, que el worker no ve. O se le añade el montaje, o la ejecuta `api`, o un servicio propio. Es la misma decisión que la de `pg_dump` y se decide con ella |

## 2.1 Escenarios de aceptación del paquete único

Con D-384 no hay aprobaciones intermedias, así que el paquete tiene que cubrir de una vez lo que en otros
milestones se habría visto por partes. Mínimo:

1. **Viaje de ida y vuelta en la misma máquina**, con **un borrado, un cambio de contraseña y un cambio de rol
   ocurridos después de la copia**. Es el caso que ejercita las tres mitades: el tombstone (fase A/B), el
   `credential_changed` que no se puede reaplicar (P6) y el `role_changed` que sí. Comprobación: el servidor
   arranca, nadie resucita, las sesiones están cerradas y las invitaciones pendientes invalidadas.
2. **Volumen `instance` perdido con la base intacta**: `journal rebuild-from-db` y arranque sin pérdida.
3. **Máquina limpia con sólo la copia y el llavero del owner**: restauración completa desde cero.
4. **Máquina limpia sin el llavero**: tiene que fallar cerrada y decir por qué, sin fingir que se puede.

**Dónde se ejecuta el viaje de ida y vuelta:** en un proyecto de compose **aparte, con volúmenes propios**, nunca
contra los volúmenes del owner. Sólo la última pasada, si él quiere verla, se hace sobre su instancia y con su
permiso explícito, porque exige parar los servicios.

**Registros obligatorios que no se pueden olvidar:** una clave de advisory lock nueva va a
`docs/specifications/advisory-lock-keys.md`; un permiso nuevo y un evento de auditoría nuevo pasan por los
guardianes de enums (mejoras §59); una tabla nueva que referencie `app_user` **tiene que entrar en el `TRUNCATE`
de `tests/integration/test_owner_bootstrap.py`**, que falla a propósito si falta (`.claude/rules/server.md`).

## 3. Qué es una copia buena, y qué pasa cuando una noche falla

Propuesta, para cerrar en el ADR:

- **Una copia es buena si y sólo si tiene manifiesto.** Es la única definición que no depende de mirar dentro.
- **Una copia que falla a mitad no sustituye a la anterior**: se escribe aparte y se descarta, y la última buena
  sigue siendo la última buena. La fila «Última copia» muestra **la última buena**, no el último intento.
- **Un fallo deja marca persistente** en Administración, no un aviso que se va (regla 3 de `ui-feedback.md`).
- **Melora no promete haber probado que la copia restaura.** El sector tampoco lo hace: de Jellyfin, Navidrome e
  Immich, **ninguno documenta probar la restauración**, e Immich es el único que verifica la restauración sola
  (punto de retorno antes de empezar y marcha atrás automática si falla). Si Melora quiere afirmar «copia
  verificada», tiene que decir **qué** verificó: hoy, como mucho, que el manifiesto cuadra con lo copiado.

## 4. Medido el 2026-11-19 (las cuatro que faltaban)

Hecho sobre la instancia real, con el volcado de `melora` **sólo de lectura**, dos bases de usar y tirar creadas y
**borradas** al terminar, los volcados dentro del contenedor y **borrados**, y una guarda
`assert s.db_name == …` antes de cada escritura. Comprobado al final: sólo quedan `melora`, `melora_ci` y
`postgres`, y ningún volcado en `/tmp`.

| # | pregunta | resultado medido |
|---|---|---|
| 3 | cuánto tarda un volcado y una restauración | **volcado de `melora`: 1 s y 1,48 MB**; restauración en una base limpia: **3-4 s, cero avisos**, con sus 4 usuarios y 622 pistas |
| 2 | ¿un volcado con `alembic_version` antiguo llega a `head` solo? | **Sí.** Bajé una copia a `0071`, la volqué, la restauré en otra base y arranqué las migraciones: llegó a `0074` en **0,2 s**, sin intervención |
| 4 | ¿de verdad hoy se niega a arrancar? | **Visto, ya no inferido.** Con el espejo real (generación **45**) arranca; con el espejo una generación por detrás, `verify_journal_against_mirror` lanza «el diario va por delante del espejo (base restaurada de una copia anterior); no se arranca» |
| 1 | ¿qué hace al arrancar si el checkpoint está desfasado? | **Nada: al arrancar no se lee.** `_read_valid_checkpoint` sólo lo usa `write_checkpoint` para no retroceder, y un checkpoint adelantado se queda en un `warning` cada 60 s. O sea que **hoy el truncamiento de la cola del diario es indetectable**, que es exactamente lo que P5 viene a arreglar |

**La consecuencia que cambia el diseño: la base no es el problema, los ficheros sí.** El volcado lógico es de
**1,48 MB** frente a los **212,9 MB** del volumen `pgdata` —que incluye índices, WAL y la base de pruebas
`melora_ci`—, y tarda **un segundo**. Los **~972 MB** de audio y carátulas son el 99,8 % del peso y todo el coste
de una copia nocturna. Diseñar la programación pensando en el volcado sería optimizar lo que no cuesta; lo que hay
que pensar es **cómo se copian los ficheros sin volver a copiar lo que ya está** y qué pasa si se interrumpe a
mitad.

**Y una corrección a mi propia §4 anterior:** decía que lo de Alembic «hay que comprobarlo, no suponerlo».
Comprobado, y la suposición era correcta — pero sólo hacia delante. Lo que **no** está comprobado es el caso
contrario: un volcado **más nuevo** que el código de la imagen, que es por lo que el manifiesto debe llevar la
revisión y la restauración debe negarse.

## 4.1 Lo que sigue sin medir

Las cuatro de arriba están cerradas. Quedan éstas, que aparecieron al medirlas, y valen las mismas condiciones:
**base de usar y tirar, nunca `melora`**, guarda del nombre de la base antes de escribir, y el volcado de una base
real fuera del árbol y borrado después.

1. **Cuánto tardan de verdad los ~972 MB de ficheros**, que es el 99,8 % del peso. Lo del volcado ya está medido;
   lo de los ficheros, no, y es lo único que puede hacer que una copia nocturna moleste.
2. **Qué hace la restauración con un volcado más nuevo que el código** de la imagen. El arranque sólo migra hacia
   delante, así que la hipótesis es que se queda a medias de forma fea; hay que verlo antes de decidir el mensaje.
3. **Una restauración completa de ficheros con los servicios parados**, incluyendo que `api` ve el audio en sólo
   lectura. Es la mitad del viaje de ida y vuelta que todavía no he ejercitado.
4. **Si los modos `0700`/`0600` se cumplen en un *bind* del anfitrión**, que es Windows. Hay que medirlo antes de
   prometer el permiso; si no se cumple, se documenta que en Windows protege la carpeta del anfitrión y no el modo
   del fichero (ADR-0044 §3).

**Cerradas después, el mismo día, antes de encargar P2** (ADR-0044 mediciones 8-10):

5. ~~Si `pg_dump` acepta `--snapshot`~~ → **sí**, 469 033 bytes de `melora_ci` con la instantánea de otra sesión, y
   un rol sin superusuario **puede** exportarla. La alternativa de leer el manifiesto del volcado ya escrito queda
   descartada por innecesaria.
6. ~~Si hace falta preocuparse por RLS~~ → **no hay ninguna tabla con RLS** en `melora` (0), así que
   `pg_read_all_data` basta aunque no salte RLS.
7. ~~Quién crea el rol de copia~~ → **no puede ser una migración**: `melora_owner` tiene `rolsuper=false` y
   `rolcreaterole=false` medidos en el clúster. Lo crea el script de inicialización, que corre como superusuario y
   **ya es idempotente**. Eso convierte P2a en un paso de operador y **le quita la batería de tres horas**.

## 5. Riesgos que asumo por escrito

- **D-384 quita los puntos de control intermedios.** Nueve piezas sin aprobación del owner entre ellas: la
  verificación entre piezas es entera mía, y el re-cierre de `.claude/rules/milestone-gates.md` se aplica al diff
  acumulado antes del paquete.
- **P4 es la pieza más grande del proyecto hasta ahora** y toca seguridad. No cabe en un encargo: se parte dentro
  (compuerta, fase A, fase B, verificación y cierre), y sus pruebas de integración son encargos aparte.
- **§8.4 se escribió para un diario de tombstones y el diario que existe tiene nueve tipos.** El ADR de M25 tiene
  que cerrar ese desfase antes de encargar P4, no durante.
- **La prueba de verdad es un viaje de ida y vuelta**, y exige parar los servicios del owner. Hay que planificarlo
  con él, no sorprenderle.
- **Un volcado de su base es material sensible.** No entra en el árbol, no entra en el scratchpad más tiempo del
  necesario, y se borra.

## 6. Qué no entra en M25

- Copias a un destino remoto o a la nube: no está decidido y nada lo pide.
- Cifrado del artefacto de copia: §6.1 ya decide que los secretos van cifrados **dentro** del volcado y que el
  llavero no viaja; cifrar el artefacto entero es otra decisión y no está tomada.
- El desglose completo de la barra de disco más allá del segmento «Copias» (B06 sigue con lo acordado en M24b).
