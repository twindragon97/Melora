# M25 · Paquete de prueba: copias de seguridad

Ficha `docs/specifications/m25-p9-plan.md`. M25 son **las copias de seguridad**, P1 a P9.

## Primero, una corrección de alcance, porque la primera versión de este paquete decía lo contrario

La primera versión que te mandé decía *«sólo cambia el servidor, la app no cambia, no hace falta recompilarla»*.
**Era falso, y el error fue mío de medición:** medí el rango del re-cierre de P9 en vez del rango que te llega a ti.

Tú estás en `0074`; lo que recibes es **M25 entero** desde `bc3ee370`. Medido en ese rango:

- **`MeloraClient`: 12 ficheros, 3473 líneas nuevas** — una sección de copias completa en la pantalla de
  administración. **Hay que recompilar e instalar la app.**
- **`Dockerfile` y `docker-compose.yml`** cambian, con un servicio y un volumen nuevos.
- **Las copias nocturnas quedan encendidas** en tu despliegue.

O sea lo contrario de «nada cambia». Lo digo primero porque si no, la lista de abajo no se entiende.

## Tu parte

Hay **trece migraciones** pendientes (`0075` → `0087`). No se aplican a mano: `api` ejecuta `upgrade head` al arrancar
(`api_entrypoint.py:294`, sin ninguna condición), así que **van solas en una sola tanda**.

Lo que sí importa: `api` y `worker` se reconstruyen **juntos**. El servidor se hornea en la imagen y las dos comparten
código; reconstruir una sola deja la otra con el código viejo contra la base nueva.

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
```

```powershell
docker compose build api worker
```

```powershell
docker compose up -d
```

Y mira el registro de `api`, que es donde se ve si las trece pasaron:

```powershell
docker compose logs api --tail 120
```

**Buena señal:** una línea `Running upgrade … -> 0087_credential_state_and_kind` y después el arranque normal.
Comprueba también que el worker quedó vivo, porque las migraciones 0084 y 0086 tocan lo que él puede leer:

```powershell
docker compose ps
```

**Si algo de eso falla, para y dímelo.** Trece migraciones en una tanda es la parte con más riesgo del milestone, y no
hay nada que ganar siguiendo con la app si la base quedó a medias.

Luego la app, que esta vez sí cambia. En escritorio:

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraClient; $env:VCToolsVersion = '14.44.35207'; flutter run -d windows
```

En móvil hace falta la app nueva (`flutter run`).

### Una comprobación de tu `.env`, que yo no puedo hacer

No leo tu `.env`, así que esto lo compruebas tú: que exista **`MELORA_DB_BACKUP_PASSWORD`**, con la contraseña del rol
`melora_backup`.

- Medido: **el rol existe ya en tu clúster**, así que la migración 0076 no va a fallar (lo pregunté desde `melora_ci`,
  sin abrir tu base; los roles son del clúster).
- Medido: la variable **no es obligatoria** (`config.py:554`, `os.environ.get(...) or None`), y el código lo dice en su
  comentario: *«sin ella la copia no funciona, pero el servidor arranca»*.

O sea que si falta, **arranca igual y lo que falla son las copias**, con un error de autenticación. Ninguna variable
nueva del rango es obligatoria, así que tu `.env` de hoy arranca sin tocarlo.

## Qué cambia para ti

**Esto ya no es «nada».** Lo visible:

- **Una sección de copias en Almacenamiento** (administración): cuándo fue la última copia buena, cuántas se guardan
  de cuántas, y los avisos.
- **«Back up now»** hace una copia a mano. Lleva **intervalo mínimo** entre pasadas y **apunte de auditoría** con el
  actor (D-397). Si ya hay una corriendo dice *«Another backup is running»*; si hay una restauración esperando,
  *«A restore is waiting to run»*.
- **La fila «Nightly backup» es de sólo lectura** (D-400), con el texto *«Changed in the server environment, not
  here.»*. Se decide con `MELORA_NIGHTLY_BACKUP_ENABLED` en el entorno, no desde la app.
- **Y en tu servidor sale encendida**, porque `docker-compose.yml` la pone a `:-true`. Por omisión **a las 03:00 UTC**;
  con `MELORA_BACKUP_TIMEZONE` (nombre IANA, p. ej. `Europe/Madrid`) a esa hora local. Mal escrita, **el servidor no
  arranca y dice cuál es**, a propósito: una copia a una hora que nadie pidió es peor que un fallo visible.
- **Dos avisos** cuando toquen (D-401): un borrado de datos de Last.fm pendiente, y carpetas del directorio de copias
  que **no cuentan** como copia buena — que antes paraban la rotación sin decir nada.
- **Las copias van a `/backups`**, un volumen propio **fuera** de `/data`, porque un artefacto dentro del árbol
  respaldado se respaldaría a sí mismo. Para mandarlas a un disco externo, `MELORA_BACKUP_HOST_PATH`.

Lo que conviene que mires **además** de la sección nueva: que el resto de la app siga igual. Home, buscar, una página
de álbum y una de artista, la biblioteca, una playlist, reproducir, la cola, el historial, Downloads. En móvil y en
escritorio.

**Y una cosa que notarás sin buscarla:** a las 03:00 aparecerá una copia sola. Eso es lo correcto, no un defecto.

## Las órdenes de consola, y por qué no te pido que las pruebes

Son para desatascar una instancia cuyo diario de seguridad se ha perdido. Todas exigen `api` y `worker` **parados**,
y dos **resucitan cuentas borradas** a propósito —desactivadas y sin sesiones— porque los borrados posteriores a la
copia son incognoscibles.

| orden | para qué |
|---|---|
| `melora restore-historical --ignore-tombstones` | restaurar cuentas de una copia antigua aunque un borrado posterior las tape |
| `melora journal rebuild-from-db` | rehacer el diario perdido desde su espejo en la base |
| `melora journal import-from-backup` | importar la exportación del diario que viaja en una copia |
| `docker compose run --rm restore /backups/<copia> --yes` | restaurar una copia (servicio propio, perfil `restore`) |

Si quieres leer una ayuda sin riesgo, hace falta saltarse el `ENTRYPOINT` de la imagen, que es `["melora", "api"]`:

```powershell
docker compose run --rm --entrypoint melora api journal rebuild-from-db --help
```

(En la primera versión de este paquete puse esa orden **sin** `--entrypoint`, que habría ejecutado
`melora api melora journal …`. No la había probado y la llamé «sin riesgo». Corregido.)

**No ejercites las tres primeras sobre tu instancia.** Si alguna vez hace falta una de verdad, la recorremos juntos.

## Medido por mí, sobre este árbol exacto (`33860acd`)

Con la línea de resumen leída en los tres casos, que es la única señal que no miente:

- **Servidor, unidad + arquitectura:** `9196 passed, 30 skipped` (3:43).
- **Servidor, integración completa, corrida sola:** `3396 passed, 1 skipped` (2:00:47).
- **App:** análisis **limpio** (`No issues found!`) y **`+5292: All tests passed!`** (1:26). La sección de copias trae
  sus propias pruebas de widget y de repositorio (1061 y 657 líneas de prueba, contadas en el diff).

**Un matiz del recuento de integración, porque la medición anterior traía una roja ajena** (`test_scrobble_purge`,
intermitente, con su mecanismo identificado y su disparador aún no): la recogida es **idéntica** —3397 en las dos—,
así que el verde de hoy significa que **esa prueba esta vez pasó**, no que se añadiera ninguna. Está escrito en §6.8
de la ficha, junto a una corrección mía: llegué a la conclusión correcta diciendo que «cuadra hacia arriba con una
prueba nueva», y eso era falso.

## Medido ya en TU servidor real (2026-12-01, lo hice yo con tu autorización)

Esta sección sustituye al «lo que no está probado» que ponía aquí: la reconstrucción y las trece migraciones **ya
están hechas**, sobre tu base y tus datos.

**Antes de migrar tomé un volcado de seguro** (1,46 MB, 763 entradas, verificado con `pg_restore --list`). Hacía falta
porque las copias de Melora **todavía no existían** en ese momento: eran lo que iba a desplegar.

- **Las dos imágenes reconstruidas juntas**, y comprobado por fecha de creación, no por el código de salida.
- **Las trece migraciones pasaron en una sola tanda**, `0074` → `0087`, y la base lo confirma:
  `version_num = 0087_credential_state_and_kind`.
- **Ni un error** en el registro de `api` ni en el de `worker`; el worker quedó vivo (las 0084 y 0086 tocan lo que él
  puede leer).
- **La primera copia se hizo sola al arrancar** (`backup.nightly_done`), y eso **demuestra que tu `.env` ya tiene
  `MELORA_DB_BACKUP_PASSWORD`**: sin ella habría fallado con un error de autenticación. Era la única comprobación que
  te pedía y ya está contestada.
- **La copia es completa y verificable:** volcado de 1,37 MB con su `sha256`, revisión `0087`, 163 carátulas
  (58,7 MB), **184 ficheros de audio (871 MB)**, la exportación del diario con su **MAC** (45 líneas, generación 45) y
  las versiones de clave del llavero. Tardó **3 segundos**.

### El coste de disco: me equivoqué, y la medición que me equivocó era correcta

**Lo que dije primero, y es FALSO:** que cada copia duplica los 871 MB de audio y que siete serían ~6,2 GB.

**Lo medido de verdad, con dos copias ya hechas:**

| copia | tamaño |
|---|---|
| la primera | **892 MB** |
| la segunda | **14 MB** |
| total de `/backups` | **905 MB** |

Y el mismo fichero de audio en las dos copias: **`enlaces=2` y el mismo inodo**. O sea que **las copias se enlazan
entre sí** y sólo la primera cuesta la biblioteca entera; las siguientes cuestan el volcado más lo que haya cambiado.
Siete copias **no** son siete bibliotecas.

**Por qué me equivoqué, que es lo que importa para no repetirlo.** La primera medición decía `enlaces=1`, y era
**cierta**: sólo existía **una** copia, así que no había con qué enlazar. Y comparé el fichero de la copia contra el
de `/data/media`, que está en **otro volumen** y por tanto no puede compartir inodo **nunca**, enlace o no. O sea que
monté una conclusión general sobre una medición hecha en la única condición en que no podía distinguir nada.

`MELORA_BACKUP_HOST_PATH` sigue siendo la vía para mandar `/backups` a un disco externo, pero **no por este motivo**.

### El recorrido en el emulador, hecho (2026-12-01)

App nueva compilada e instalada en el emulador, contra tu servidor ya migrado. **Sin un solo defecto.**

- **Entrar y Home:** mixes de Last.fm, carátulas y mosaicos, todo correcto tras las trece migraciones.
- **El bloque de copias coincide con lo que mide la API:** «Last backup 17 min ago» y «1 of 7 backups kept».
- **La fila nocturna es de sólo lectura**, `On · 03:00 UTC`, con el texto exacto de D-400
  («Changed in the server environment, not here.»).
- **«Back up now» se negó correctamente** porque la copia del arranque era de hace 15 minutos: marca **persistente**,
  motivo, **hora concreta** a la que se podrá (09:29) y acción «Try again». Es D-397 funcionando.
- **Provoqué el aviso de carpeta que no cuenta**, creando una carpeta incompleta en `/backups`. Sale en **singular**
  («1 folder doesn't count as a backup»), con el nombre y el motivo en lenguaje llano («its manifest can't be read»,
  traducido de `manifest_unreadable`). **Carpeta retirada después.**

**Un defecto que estuve a punto de inventarme.** La pantalla no reaccionaba a mi deslizamiento, y antes de
reportarlo miré el código: **no existe gesto de refresco** en Almacenamiento. Se actualiza al entrar, tras una acción
y con «Try again», y el sondeo periódico sólo corre **mientras una copia está en marcha**, razonado en
`admin_backup_block.dart:162-176`. Diseño deliberado, no fallo.

**Alcance honesto del recorrido:** lo verificado contra tu servidor real es el **móvil**. El escritorio no lo he
recorrido contra el servidor; lo que sí está medido es que **las 38 pruebas del bloque corren en las dos shells**
(`for (final MeloraShell shell in MeloraShell.values)`), con el tamaño físico y el tema de cada una.

**Un apunte de auditoría que verás y que no es de M25.** A las 08:40 aparece `security.refresh_reuse_detected` sobre
tu usuario, con actor `system`. **Lo provoqué yo** matando y relanzando emuladores que tenían dentro la app vieja: al
volver, reutilizó un token de refresco ya usado. Lo que demuestra es que la detección de M29 funciona sobre datos
reales. La causa la doy como **inferida**; lo medido es el apunte y la coincidencia temporal.

### La copia manual con éxito, probada bajando el intervalo un rato (2026-12-01)

El intervalo mínimo de una hora impedía probar el botón sin esperar. A petición tuya —y porque esto es desarrollo—
lo bajé a **1 minuto**, lo probé y **lo devolví a una hora**.

- **Respuesta inmediata en el propio control:** el botón pasa a **«Starting…»** con indicador, sin esperar al
  servidor. Es la regla de `ui-feedback.md` cumplida donde debe, no en un aviso aparte.
- **La copia se hizo**, y la pantalla pasó **sola** a «Last backup just now · **2 of 7** backups kept» por el sondeo
  de `in_progress`. No hubo que refrescar nada a mano.
- **D-397 cumplido al completo**, comprobado en la base y no en pantalla: `backup.manual.requested`, `succeeded`,
  `actor_kind=user`, `actor_display_name=joel`, `actor_role_at_time=owner`.

**Cómo consta que la mutación no quedó puesta**, porque es la regla que más me importa de todas:

1. El código revertido, con `git status` **limpio** (idéntico a `HEAD`) y la línea leída del fichero.
2. **La imagen rehorneada**, que es lo que de verdad corre: el fichero revertido no basta, porque el contenedor
   llevaba el minuto **dentro**. Leída la constante **dentro del contenedor vivo**: `timedelta(hours=1)`.
3. **Y comprobado por comportamiento**, que es la única prueba que no depende de leer nada: al volver a pulsar, se
   niega otra vez y dice «again at **09:54**» — exactamente una hora después de la copia de las 08:54.

## Revisión y auditoría

Las dos puertas pasaron sobre el diff que se entrega, y se **re-cerraron** tras los arreglos, que es la regla de
`milestone-gates.md`. **Séptima y última ronda: PASS las dos**, con hallazgos sólo no bloqueantes.

No hay fichero `docs/quality/m25-*-review.md`: los informes de estas rondas están en la ficha (§6.2 y §6.6) y los
hallazgos abiertos, cada uno con su motivo, en `docs/improvements.md` §105 y §110-§114. Nada de eso bloquea.

## Lo que queda abierto, y de quién es

**Ya decidido por ti, y no vuelve a preguntarse:** la compuerta de arranque ante un punto de control ausente o
inverificable se **sigue tolerando**, con el motivo viejo sustituido por el medido (**D-405**, cerrada), y la cola del
diario que nadie firma quedó resuelta en **D-406**. La primera versión de este paquete te las presentaba como
decisiones pendientes: **no lo son**, y no haberlo comprobado antes de preguntártelo iba contra mi propia regla.

**Pendiente de decisión tuya, cuando quieras y no en este paquete:**

- **§110** — que el purgado se niegue a un tope de lote nulo o no positivo en vez de convertirlo en «borra todo».
  Toca código de Last.fm, así que no lo metí en el diff de M25.
- **§112 B-E** — cuatro endurecimientos menores del diario.
- **§114** — a `rebuild.py:464` le falta un tipo en la tupla que su gemela ya tiene. Es **una palabra más su prueba**,
  y lo dejé fuera a propósito para no reabrir el ciclo de puertas por algo no bloqueante.

**Pendiente mío, de otra pieza:** el recibo del purgado.
