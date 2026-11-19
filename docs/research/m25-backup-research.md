# M25 — Cómo resuelven las copias de seguridad las aplicaciones self-hosted comparables

**Fecha de verificación: 2026-11-19.** Investigación previa a cualquier decisión de alcance de M25, según
`.claude/rules/look-at-spotify-first.md`: primero se mira cómo lo hace el sector, y lo propio se dice como propio.

## 0. Método y sus límites (leer antes de citar este documento)

- Las páginas se leyeron con la herramienta de fetch, que devuelve **un resumen generado por un modelo pequeño**,
  no el texto íntegro de la página. Lo que aquí va **entre comillas** es una cadena que el fetch devolvió como
  literal; todo lo demás es **paráfrasis** del resumen. Antes de convertir una cita en requisito, conviene reabrir
  el enlace.
- Las búsquedas web devolvieron **digestos de búsqueda**, no las páginas. Lo que venga de ahí se marca como
  *tercero / digesto*.
- Se distingue en cada punto: **[oficial]** documentación del propio proyecto, **[tercero]** blog/foro/artículo,
  **[inferido]** conclusión mía.
- No se leyó ningún código de estos proyectos: solo documentación.

---

## 1. Jellyfin [oficial]

Fuente: <https://jellyfin.org/docs/general/administration/backup-and-restore/>

- Tiene **copia de seguridad incorporada** con cuatro opciones: *Database* (`"Always enabled"`, es decir, no se
  puede desactivar), *Metadata*, *Subtitles* y *Trickplay*. Trickplay cubre solo lo que no está guardado junto al
  medio (`"stored not alongside media"`).
- La copia **manual** consiste en copiar los directorios `data` y `config` enteros.
- **Restauración:** botón en la interfaz web (reinicia el servidor y lo deja indisponible mientras dura), o arrancar
  con `--restore-archive PATH_TO_BACKUP_ZIP`. La manual: parar el servidor, apartar `data` y `config` con sufijo
  `.bak`, **copiar** (no mover) la copia en su sitio, y **bajar de versión si hace falta** para igualar la de la
  copia.
- **Avisos relevantes:** Jellyfin no tiene mecanismo de *downgrade*, así que la copia es la única vía de volver atrás
  una vez corridas las migraciones. Recomienda copiar **antes de actualizar**. La copia incorporada comprueba que
  haya al menos **5 GB libres**. Y para la copia manual: **parar el servidor**, porque una base bloqueada puede no
  ser recuperable.
- **La biblioteca de medios no aparece en ninguna de las opciones.** La página **no dice** explícitamente que se
  excluya. → **[inferido]** Jellyfin respalda *el estado del servidor* y deja *los medios* fuera, al cuidado del
  operador.
- **Motor de base de datos y versión que añadió la copia incorporada: no encontrado** en lo que devolvió el fetch.
- **Probar la restauración: no documentado.** Solo recomienda copiar más a menudo si se usan versiones *Unstable*.

## 2. Navidrome [oficial]

Fuente: <https://www.navidrome.org/docs/usage/admin/backup/>

- Copia incorporada **desde 0.54.x**, y es **solo de la base de datos**, incluidos usuarios y contadores de
  reproducción. La página dice explícitamente que **no** respalda la música ni la configuración
  (`"NOT back up the music or the config"`).
- Configuración: sección `[Backup]` con `Path`, `Count` (cuántos ficheros se conservan) y `Schedule` (sintaxis cron;
  el ejemplo `0 0 * * *` es diario a medianoche). Equivalentes: `ND_BACKUP_PATH`, `ND_BACKUP_COUNT`,
  `ND_BACKUP_SCHEDULE`.
- Órdenes manuales: `navidrome backup create` (no poda) y `navidrome backup prune`. En Compose,
  `docker compose run <servicio> backup create`.
- **Restauración:** `navidrome backup restore` **borra la base existente** y la sustituye. Aviso en mayúsculas:
  `"YOU MUST BE SURE TO RUN THIS COMMAND WHILE THE NAVIDROME APP IS NOT RUNNING/LIVE"`, repetido.
- **Qué se puede regenerar con un escaneo: no documentado** en esa página.
- **Probar la restauración: no documentado.**

**Lo que estos dos tienen en común y que importa:** los dos separan **el estado del servidor** (lo que respaldan) de
**la biblioteca en disco** (lo que no), y los dos piden **parar el servicio** para la copia de fichero o para la
restauración. **[inferido]** Ese «parar y copiar el fichero» transfiere mal a Melora: ninguno de los dos documenta
un Postgres externo; su base es un fichero local del propio proceso.

## 3. Immich — el caso estructuralmente más parecido [oficial]

Fuente: <https://docs.immich.app/administration/backup-and-restore/> (**el proceso cambió en v2.5.0**; para copias
anteriores la propia página remite al selector de versión de la documentación).

**Qué hay que respaldar.** Immich guarda las rutas de fichero en Postgres y **no escanea la carpeta de biblioteca**
para reconstruirlas, así que hacen falta **las dos cosas**:

1. **La base de datos.** La página es explícita: las copias de base `"do not contain photos or videos — only
   metadata"`.
2. **Los ficheros**, y nombra tres carpetas de `UPLOAD_LOCATION` como críticas: `library`, `upload`, `profile`.
   Recomienda copiar `UPLOAD_LOCATION` **entero**; si se copian solo esas tres, **hay que relanzar los trabajos de
   transcodificación y de miniaturas** para todos los assets tras restaurar. → **[inferido]** `thumbs` y
   `encoded-video` son regenerables; la página no lo dice con esa palabra.

**Copias automáticas incorporadas.** Diarias a las **02:00** por defecto, configurables en
*Administration > Settings > Database Dump Settings*; retención por defecto **las últimas 14** (las manuales cuentan
para el límite); se escriben en **`UPLOAD_LOCATION/backups`**.

**El volcado manual dentro de Compose** (versión actual; usa `pg_dump`, no `pg_dumpall`):

```
docker exec -t immich_postgres pg_dump --clean --if-exists --dbname=<DB_DATABASE_NAME> --username=<DB_USERNAME> | gzip > "/path/to/backup/dump.sql.gz"
```

Nota de atribución: un digesto de búsqueda sobre **páginas archivadas** (v1.1xx) daba `pg_dumpall` y la exigencia de
restaurar sobre una instalación **completamente nueva** (borrando `DB_DATA_LOCATION`). Eso corresponde a **versiones
antiguas**, no a la actual; no se deben mezclar.
Enlaces archivados: <https://v1.119.0.archive.immich.app/docs/administration/backup-and-restore>.

**Orden de la copia, que es el hallazgo operativo más fino.** Lo ideal es **parar el contenedor del servidor**
mientras se copia, para que base y ficheros queden sincronizados. Si no se puede parar: **primero la base, después
el sistema de ficheros**. Al revés, la base restaurada puede referenciar ficheros que no están en la copia de
ficheros.

**Avisos.** Restaurar una copia de **otra versión** de Immich puede exigir migraciones. Y la página aclara que solo
cubre **cómo prepararse**: el transporte y la custodia de la copia los hace **otra herramienta**.

**No discute** copiar el directorio de datos de Postgres en crudo como método.

## 4. Postgres en Docker: volcado lógico frente a copia del volumen [oficial]

Fuentes: <https://www.postgresql.org/docs/17/backup-file.html> y <https://www.postgresql.org/docs/17/backup-dump.html>
(**se leyó la documentación de la 17; Melora corre `postgres:16-alpine`** — `MeloraServer/docker-compose.yml:44`).

**Por qué copiar el directorio de datos en caliente no vale.** Literal de la página:

> `the database server must be shut down in order to get a usable backup. Half-way measures such as disallowing all
> connections will not work (in part because tar and similar tools do not take an atomic snapshot of the state of the
> file system, but also because of internal buffering within the server).`

Y una segunda restricción: **no se puede respaldar ni restaurar una tabla o una base sueltas** desde sus ficheros,
porque dependen de `pg_xact/*`; la copia a nivel de ficheros vale **solo para el clúster entero**. Para restaurar
también hay que parar el servidor.

**Las dos salidas que sí valen a nivel de ficheros:** una **instantánea consistente** del sistema de ficheros (se
comporta como una caída; al arrancar se reproduce el WAL, así que **el WAL tiene que ir en la copia**; conviene un
`CHECKPOINT` antes), o el truco de **`rsync` en dos pasadas** con el servidor parado en la segunda
(`rsync --checksum`, porque `rsync` solo distingue segundos). Si datos, WAL y tablespaces están en sistemas de
ficheros distintos, puede no haber instantánea simultánea posible.

**Qué garantiza `pg_dump`.** `"a snapshot of the database at the time pg_dump began running"`, y **no bloquea** otras
operaciones (salvo las que piden lock exclusivo, como la mayoría de `ALTER TABLE`). Es internamente consistente para
**una** base. Formatos: texto plano, `-Fc` (custom, restaurable con `pg_restore` y selectivo), `-F d` (directorio, el
único que permite volcado en paralelo con `-j`). **No incluye roles ni tablespaces**: eso es `pg_dumpall`, o
`pg_dumpall --globals-only` para solo lo global. La salida de `pg_dump` `"can generally be re-loaded into newer
versions of PostgreSQL"`, mientras que la copia de ficheros es **específica de versión**; `pg_dump` es también la
única vía entre arquitecturas distintas. Tras restaurar, **ejecutar `ANALYZE`**.

**[tercero / digesto]** Para una instancia pequeña, las guías de Docker recomiendan programar
`pg_dump -Fc` como copia rutinaria, y reservar la copia del volumen (con el contenedor parado) o la instantánea de
sistema de ficheros para cuando además se quiera una copia física; avisan de que el `pg_dump` debe ser de la **misma
versión mayor o anterior** al servidor. Enlaces:
<https://simplebackups.com/blog/docker-postgres-backup-restore-guide-with-examples>,
<https://dev.to/piteradyson/postgresql-docker-backup-strategies-how-to-backup-postgresql-running-in-docker-containers-1bla>,
<https://teletype.in/@rostislav_dugin/how-to-set-up-postgresql-backups-with-docker>.

## 5. Probar la restauración — lo que el sector documenta y lo que no

- **De los tres proyectos, ninguno documenta un procedimiento de prueba de restauración.** Jellyfin y Navidrome: no
  encontrado. Immich: no lo recomienda explícitamente.
- **Immich es el único con verificación automática**, y es la pieza más interesante para M25 [oficial]: antes de
  empezar una restauración `"A restore point is automatically created before the operation begins"`; al terminar
  `"Perform a health check to verify the restore succeeded"`; y si falla, **vuelve sola al punto de restauración**
  (la página pone como ejemplos de fallo una copia corrupta o la falta de usuario administrador). Además, durante el
  *onboarding* con restauración, Immich muestra **comprobaciones de integridad** de las carpetas de almacenamiento
  (que son legibles y escribibles).
- **[tercero / digesto, no leído en la página original]** La práctica que repiten las guías de self-hosting:
  restaurar a una ubicación de usar y tirar, verificar sumas de control (SHA-256 generada tras la copia y verificada
  antes de restaurar) y **arrancar la aplicación contra los datos restaurados**, no solo comprobar ficheros. Cadencia
  sugerida: al menos trimestral, preferible mensual (p. ej. mensual un fichero, trimestral la base en un entorno de
  prueba). Verificación automatizable sin restauración completa: `restic check --read-data-subset=10%`, o
  `snapshot verify` de Kopia. Un ensayo fallido se trata **como una caída de la copia**. La formulación
  **3-2-1-1-0** (el `0` = cero errores tras una prueba de restauración verificada) viene de material de fabricante y
  su redacción varía. Enlaces: <https://aicybr.com/blog/self-hosted-backup-architecture-restore-guide>,
  <https://hometechops.com/self-hosting/home-server-backup-restore-tested>,
  <https://dev.to/byte-guard/the-3-2-1-backup-setup-for-self-hosters-restic-backblaze-b2-2mpb>.

## 6. Secretos: qué hace el sector

- **Jellyfin:** la copia manual incluye `config` entero, así que **los secretos de configuración entran**. No hay
  aviso sobre custodiarlos aparte: no encontrado.
- **Navidrome:** la configuración queda **fuera** de la copia por diseño (es solo la base). Si hay secretos en
  `navidrome.toml`, los respalda el operador.
- **Immich:** **no encontrado.** La documentación de copia no habla del `.env`. Que perder `DB_USERNAME`/
  `DB_PASSWORD`/`DB_DATABASE_NAME` bloquearía la restauración era **inferencia del modelo de búsqueda**, no una
  afirmación de Immich; no se usa aquí como hecho.
- Conclusión honesta: **ninguna de las tres documenta una política deliberada de exclusión de secretos de la copia.**
  Melora, en esto, va por delante de sus referentes (§7).

## 7. Lo que Melora ya tiene decidido — no reabrir [repositorio, medido]

Esto no es investigación externa, pero delimita qué preguntas quedan realmente abiertas:

- **ADR-0004 §8.1** ya fija el contenido de la copia: **tres artefactos más un manifiesto** — volcado lógico de
  Postgres, copia de `/data/media` más los `original.*` persistentes de `/data/artwork`, y **exportación del Security
  Reconciliation Journal** — y la lista explícita de lo que **no** entra: caché de proveedor, artwork
  `temporary_ttl`, derivados por tamaño, mosaicos regenerables, `/data/cache`, `/data/tmp`, `/data/toolchain` **y el
  llavero**.
- **El llavero se excluye a propósito** y vive en su propio volumen fuera de `/data`
  (`docker-compose.yml:277-283`, ADR-0006 §10, D-91), precisamente para que *«un backup ingenuo de `/data`, o una
  restauración que lo sobrescriba, no debe llevárselo ni pisarlo»*. ADR-0006 §10 añade que al generarla el servidor
  **avisa en el log de que debe respaldarse** aparte.
- **El volcado lleva texto cifrado cuya clave está fuera del volcado** (credenciales de proveedor, API key y shared
  secret de Last.fm, sesiones de Last.fm: ADR-0004 §2/§6.1, D-29, D-42). Perder la clave pierde esas credenciales
  —y **la capacidad de reaplicar la seudonimización tras restaurar**, que entonces *falla cerrada*
  (ADR-0006 §10, ADR-0004 §8.7). → **Volcado y llavero son un par**, custodiado por separado a propósito. Es el
  hecho que más distingue a Melora de sus referentes.
- **ADR-0004 §8.2-§8.7** ya resuelve la restauración de un volcado anterior a un borrado de usuario (D-86), y el
  volumen `instance` **no es destino de ninguna restauración**.
- **Lo que sigue abierto es quién ejecuta la copia:** **UI-Q66** (`docs/discovery/open-questions.md:1148`),
  *no bloqueante*, pregunta si las copias nocturnas a disco externo y el botón «Back up now» del prototipo son una
  función del servidor Melora o se dejan al anfitrión. El prototipo ya dibuja **«Nightly backup — 03:00, external
  disk»**, última copia, «Back up now» y una barra de disco con Music / Artwork / Backups
  (`docs/discovery/feature-matrix.md:195`, CAP-115, M:L1316-1328). ADR-0004 §535 y ADR-0010 §546 lo listan como
  residuo vivo; varias decisiones (retención/compactación del diario, opción C de §6.1, marcador S1 automático)
  **dependen de esta respuesta**.

---

## 8. Preguntas de alcance que esto abre para el owner

No las respondo: las decide el owner.

1. **¿Gestiona Melora las copias o se delegan al anfitrión (UI-Q66)?** Es la bifurcación que arrastra todo lo demás.
   El prototipo promete lo primero; ADR-0004 asume que puede ser cualquiera de las dos. Referentes: Jellyfin,
   Navidrome e Immich **todos** llevan copia incorporada *de su estado*, y los tres dejan **el transporte y la
   custodia** fuera.
2. **¿Entra el audio de `/data/media` en la copia gestionada, o solo el estado del servidor?** Los tres referentes
   respaldan estado y dejan los medios al operador; ADR-0004 §8.1 sí incluye `/data/media`. Son posturas distintas y
   conviene que la decisión sea consciente: una biblioteca grande cambia por completo la frecuencia viable.
3. **¿Con qué frecuencia y cuánta retención?** Puntos de referencia: Immich diario a las 02:00, 14 copias;
   Navidrome cron configurable con `Count`; el prototipo de Melora dice 03:00 nocturna.
4. **¿Dónde se guarda?** El prototipo dice «external disk». Immich escribe dentro del propio `UPLOAD_LOCATION`, lo
   que **no** protege contra pérdida del volumen; hacerlo así en Melora sería una decisión, no un descuido.
5. **¿Se para el servicio durante la copia, o se acepta el orden «base primero, ficheros después»?** Es la
   recomendación explícita de Immich, y determina si la copia nocturna interrumpe la reproducción.
6. **¿Se prueba la restauración, y la prueba la hace Melora o el owner?** Ninguno de los tres referentes la
   documenta; solo Immich **verifica** la restauración (punto de restauración + health check + rollback automático).
   Decisión real: ¿Melora copia ese patrón, se queda en «documentar el procedimiento», o va más allá con un ensayo
   periódico automático?
7. **¿Qué se considera «copia buena»?** Suma de control del artefacto, manifiesto verificable (ADR-0004 §8.1 ya
   define el manifiesto), aviso al terminar — y **qué pasa si una noche falla**: ¿alarma de salud en Administración?
8. **¿El llavero sigue fuera de la copia incluso si Melora gestiona las copias?** ADR-0004 §6.1 dejó la opción C
   (llavero cifrado con frase de paso) *rechazada en v1, revisitable si Melora gestiona backups*. Si el owner elige
   gestionadas, esta decisión se reabre sola.
9. **¿Y los secretos de `.env`?** No están en ningún artefacto y no hay `.env.example` en el repositorio por
   decisión previa (P7). Si se pierden, ¿queda documentado qué hay que reconstruir a mano? Ninguno de los tres
   referentes resuelve esto, así que aquí no hay sector que copiar.
10. **¿Restaurar en otra versión del servidor es un caso soportado?** Jellyfin obliga a bajar de versión hasta la de
    la copia; Immich avisa de que puede exigir migraciones. Melora migra al arrancar `api`, lo que sugiere que
    restaurar una copia **vieja** en un servidor **nuevo** funciona — pero eso es **[inferido]**, no está medido.

## 9. Lo inferido por mí, aislado aquí para que no se cite como hecho

- `pg_dump` **no incluye roles**. Melora crea `melora_owner` / `melora_app` / `melora_worker` en
  `docker/postgres-init/01-init-roles.sh`, que solo corre en la **inicialización** del contenedor
  (`docker-compose.yml:61`). → Una restauración sobre un `pgdata` vacío necesitaría que ese script corra antes, o un
  `pg_dumpall --globals-only` aparte. **No verificado contra el código de restauración de Melora, que no existe aún.**
- Jellyfin excluye los medios (la página no lo afirma).
- `thumbs`/`encoded-video` de Immich son regenerables (la página lo implica, no lo dice).
- Restaurar una copia vieja en un Melora más nuevo funciona por las migraciones de arranque.
