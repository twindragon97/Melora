# Desplegar Melora con las imágenes publicadas

Melora se instala **sin construir nada**, con el `docker-compose.yml` de la **raíz del repositorio**: descarga
`ghcr.io/twindragon97/melora-api`, `melora-worker` y `melora-postgres` (sólo linux/amd64, etiquetas `X.Y.Z`, ADR-0046
§4; `latest` sólo existe para las versiones estables). El compose de desarrollo (`../docker-compose.yml`, en
`MeloraServer/`) no cambia.

El compose de la raíz y el de restauración (`docker-compose.restore.yml`, en la misma carpeta) son literales: **no hay
`.env` ni variables `${...}`**, porque ZimaOS no las resuelve. Se importa tal cual en ZimaOS y se usa igual con
Docker. Lo que hay que cambiar se edita en el propio fichero (o en el formulario de la app, en ZimaOS).

Tiene las garantías de siempre: `api` ve las pistas en sólo lectura; el `worker` no ve las copias ni la contraseña de
`melora_backup`, ni las de `melora_owner`/`melora_app`; el llavero va en su volumen y el `worker` lo ve en sólo
lectura; `restore` no arranca con `up`. Además, la base de datos sólo es alcanzable desde la red propia del proyecto,
`melora-net` (apartado 3).

Todos los parámetros, con su valor por defecto y su efecto, están en [`PARAMETERS.md`](PARAMETERS.md).

## 1. Qué hay que editar antes de arrancar

1. **El primer Owner**, en el servicio `api` del compose: `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL` y
   `MELORA_OWNER_PASSWORD`. Si faltan y no hay Owner, `api` falla a propósito y lo dice en su registro.
2. Las contraseñas de la base de datos (superusuario y roles `melora_owner`, `melora_app`, `melora_worker` y
   `melora_backup`) **no se escriben en el compose**: las genera el servicio `postgres` en su primer arranque
   (32 bytes aleatorios en hexadecimal, una por rol).
3. **La etiqueta de las imágenes** (`1.0.0-rc.4` en el compose de este tag): es la misma en `postgres`, `api` y
   `worker` (y en `restore`). Para actualizar se cambia en todos a la vez (apartado 5). Las pre-releases no tienen
   `latest`.
4. **Las carpetas.** Las pistas van en `/DATA/AppData/melora/media` y las copias en `/DATA/AppData/melora/backups`.
   No hace falta crearlas ni darles dueño (apartado 3). Si quieres otra ruta, por ejemplo un disco externo para las
   copias, cámbiala en el compose; las copias en otro disco son lo recomendable. **Cada ruta está repetida en varios
   servicios y hay que cambiarla igual en todos**: la de pistas en `api` (sólo lectura) y `worker`, y también en
   `restore` (en `docker-compose.restore.yml`); la de copias en `api` y en `restore`. Si la cambias sólo en `api`,
   el `worker` descarga en otra carpeta y las pistas nunca se reproducen, sin ningún error visible.

**TLS.** La API escucha en **HTTP plano**. No la expongas a Internet sin un proxy inverso con TLS delante; úsala
sólo dentro de tu red local o por VPN. Si la publicas con un proxy, pon su dirección `https://...` en
`MELORA_PUBLIC_URL` para que los enlaces de invitación y el retorno de Last.fm la usen.

**Clave maestra.** No tienes que crearla: en el primer arranque `api` genera `/keyring/secret.key` en el volumen
`keyring` y lo avisa en su log. **Guarda una copia aparte**: es lo que permite descifrar los secretos guardados
tras una restauración en otra máquina. Si prefieres aportarla tú, ver `MELORA_SECRET_KEY_FILE` en `PARAMETERS.md`.

## 2. En un host con Docker

Descarga el compose de la versión que vas a instalar (el enlace va fijo al tag, no a `main`), edítalo y arranca:

```sh
curl -fLO https://raw.githubusercontent.com/twindragon97/Melora/v1.0.0-rc.4/docker-compose.yml
curl -fLO https://raw.githubusercontent.com/twindragon97/Melora/v1.0.0-rc.4/docker-compose.restore.yml   # sólo si vas a restaurar
# editar docker-compose.yml: las tres líneas MELORA_OWNER_* del servicio api
docker compose up -d
docker compose ps        # api debe pasar a "healthy"; el worker espera a que lo esté
```

También puedes clonar el repositorio y trabajar desde su raíz. El primer arranque tarda: la primera creación de la
base de datos puede llevar alrededor de un minuto, y `api` no se declara sana hasta migrarla.

Si la carpeta de pistas o la de copias no existe, Docker la crea como root. Melora lo resuelve sola (apartado 3).

**Comprueba antes que el disco de `/DATA/AppData/melora` está montado.** Si esa carpeta está en un disco que no está
montado cuando arranca Docker, Docker crea la carpeta vacía en el disco del sistema; Melora, al arrancar, se la
adjudica como a cualquier carpeta vacía de root, y las pistas y las copias irían al disco del sistema sin ningún aviso.

## 3. En ZimaOS

Medido en un ZimaOS real con las rutas `/DATA`: el compose se importa tal cual, las variables y las rutas se editan en
el formulario de la app, y editar y guardar funciona. Los nombres exactos de menús y botones cambian entre versiones;
compruébalos en la tuya.

1. En la tienda de apps: **Instalar una app personalizada → Importar**, y pega o sube `docker-compose.yml` (el de la
   raíz del repositorio, del mismo tag que las imágenes). El bloque `x-casaos` aporta el título «Melora», el icono y
   el puerto web (8000); no cambia el comportamiento de Compose.
2. En el formulario de la app, rellena `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL` y `MELORA_OWNER_PASSWORD`.
   Las contraseñas de la base no hacen falta: las genera `postgres`.
3. Instala y espera: la primera creación de la base tarda alrededor de un minuto.
4. Las carpetas `/DATA/AppData/melora/media` y `/DATA/AppData/melora/backups` se ven en la aplicación **Archivos** de
   ZimaOS. El formulario muestra los volúmenes **por servicio**: si cambias una carpeta, cámbiala igual en `api` y
   `worker` (pistas) y en `api` (copias), y también en `restore`, que está en `docker-compose.restore.yml`; si no,
   `worker` descargaría en otra carpeta y las pistas nunca se reproducirían, sin error visible.
5. El icono sale de `https://raw.githubusercontent.com/twindragon97/Melora/main/branding/melora-logo.png`; el
   repositorio debe ser público para que cargue. Las imágenes de GHCR también deben serlo para descargarse sin iniciar
   sesión.

### La red `melora-net` y quién llega a la base

El compose declara una red propia, `melora-net`, y los tres servicios están en ella (también `restore`). Así,
**`postgres` sólo lo alcanzan `api`, `worker` y `restore`**: ningún otro contenedor del equipo llega a `postgres:5432`,
y la base no publica ningún puerto en el anfitrión. Sin esa red, ZimaOS metería Melora en la red puente compartida con
todas las demás apps. `api:8000` sí se publica en el puerto 8000 del anfitrión, para toda la red local.

Si pones un **proxy inverso en otro contenedor** y lo unes a `melora-net` para que llegue a `api`:

- Pon en `MELORA_TRUSTED_PROXIES` **la IP exacta del proxy**, nunca la subred de `melora-net`: todo contenedor de esa
  red podría falsificar su IP de cliente y saltarse los límites por IP.
- Esa IP puede cambiar al recrear el contenedor: vuelve a comprobarla.
- Un contenedor unido a `melora-net` también alcanza a `postgres`: únelo sólo si confías en él. Más en
  `PARAMETERS.md`, apartado 5.

### Las carpetas de `/DATA` y qué hace el arranque

Si la carpeta de pistas o la de copias no existe, Docker la crea como root (en ZimaOS con permisos abiertos, en otro
Docker normalmente `0755`). Al arrancar, Melora se adjudica **sólo esa raíz** al usuario del servicio (`PUID`/`PGID`)
cuando está **vacía** y es **de root**: nunca de forma recursiva, nunca con contenido y sin cambiar el modo. Lo hace
`worker` con las pistas y `api` con las copias, y lo deja en el registro. Una carpeta con contenido de otro dueño no se
toca: la comprobación de acceso del arranque avisa y da las dos órdenes de arreglo (apartado 4).

Dos recomendaciones:

- **Disco sin montar.** Si `/DATA/AppData/melora` está en un disco que no está montado cuando arranca Docker, Docker
  crea la carpeta vacía en el disco del sistema y Melora, al arrancar, se la adjudica como a cualquier carpeta vacía de
  root: pistas y copias irían al disco del sistema sin aviso. Comprueba que el disco está montado antes de arrancar.
- **Permisos en ZimaOS.** Allí las carpetas nuevas de `/DATA` nacen abiertas a todos (`0777`) y Melora no cambia el
  modo. Si lo prefieres, restringe la de copias tras el primer arranque: otras apps que monten `/DATA` podrían
  escribir ahí. Antes, comprueba con `ls -ld /DATA/AppData/melora/backups` que es un directorio (la línea empieza
  por `d`, no por `l`) y que su dueño es tu `PUID:PGID` (`1000:1000` en el compose). Si el dueño no coincide, Melora
  sólo puede escribir gracias al `0777` y un `chmod 750` dejaría de guardar copias: pon antes el dueño con
  `chown <PUID>:<PGID> /DATA/AppData/melora/backups` (en ZimaOS, con `sudo`). Después, `chmod 750 /DATA/AppData/melora/backups`. Es una
  recomendación de endurecimiento, no un fallo de Melora.

## 4. Primera ejecución

- Las **migraciones** las aplica `api` sola al arrancar (bajo un candado, como `melora_owner`). El `worker`
  espera a que `api` esté sana y se niega a funcionar con un esquema que no conoce.
- El **Owner** se crea en ese primer arranque con `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL` y
  `MELORA_OWNER_PASSWORD` (o sus variantes `_FILE`), sólo si no existe ya un Owner activo; nunca se sobrescribe.
  Después, entra desde la app con esa cuenta e invita a los demás usuarios desde ella. Para no dejar la contraseña
  del Owner en el compose, vacíala (`MELORA_OWNER_PASSWORD: ""`) **y** recrea `api` (`docker compose up -d`); si
  sólo la vacías sin recrear, el contenedor en marcha la conserva. O usa `MELORA_OWNER_PASSWORD_FILE` desde el
  principio. En ZimaOS, el compose guardado puede conservar copias anteriores con la contraseña: cámbiala desde la
  app tras el primer acceso.
- Comprobación: `curl http://<host>:8000/healthz` responde `200`.
- En la app cliente, la dirección del servidor es `http://<host>:8000` (o el puerto que hayas puesto en `ports:` de
  `api`).
- Si `api` o `worker` no arrancan por permisos en la carpeta de pistas o de copias, el registro dice el dueño de la
  carpeta y ofrece dos arreglos: poner `PUID`/`PGID` con esos números en el compose, o cambiar el dueño de la carpeta
  en el anfitrión con `chown`.

## 5. Actualizar

`api` y `worker` deben ir **a la vez y a la misma versión**: una migración nueva deja al `worker` viejo reiniciándose
en bucle («Esquema de base de datos desalineado»). No es un fallo, es la guarda.

```sh
# cambia la etiqueta de las imágenes en docker-compose.yml (postgres, api y worker; y restore en el de restauración):
docker compose pull
docker compose up -d
```

En ZimaOS, cambia la etiqueta en el compose de la app y recrea la app desde la interfaz.

Antes de actualizar, haz una copia manual desde la app (o confía en la nocturna). Los datos viven en volúmenes con
nombre y en las carpetas `/DATA`, así que sobreviven a recrear los contenedores.

### Si vienes de una pre-release anterior a 1.0.0-rc.4 desplegada por línea de órdenes

El compose de la raíz es nuevo y **no se actualiza encima del anterior sin atención**:

- Mantén el mismo `name: melora` (ya lo lleva) y **los mismos volúmenes con nombre** para la base, los secretos y el
  llavero: se reutilizan. El envoltorio de `postgres` es el mismo y no regenera contraseñas.
- Las **pistas y las copias ya no son los volúmenes `media` y `backups`**, sino carpetas `/DATA/AppData/melora/...`.
  O pones en su lugar la ruta que usabas (la de `MELORA_MEDIA_HOST_PATH` y `MELORA_BACKUP_HOST_PATH`), o mueves a mano
  el contenido del volumen viejo a la carpeta nueva con Melora parada. Las pistas hay que conservarlas: la base ya
  sabe qué ficheros espera.
- Todo lo que fijaba tu `.env` (puerto, `MELORA_VERSION`, `PUID`/`PGID`, zona horaria de la copia, proxies...) **deja
  de tener efecto**: tradúcelo a los valores del compose nuevo.
- Con estado cifrado (por ejemplo cuentas de Last.fm vinculadas), un `MELORA_SECRET_KEY` que usabas y olvides trasladar
  hace que `api` **no arranque**, a propósito. Si la clave estaba en el volumen `keyring`, se reutiliza.

No hay migración automática: si puedes, haz antes una copia y una instalación limpia con restauración.

## Contraseñas de la base de datos

Las genera `postgres` la primera vez que arranca: 32 bytes aleatorios en hexadecimal, un fichero por rol
(`superuser`, `owner`, `app`, `worker`, `backup`) en `/run/melora/db/<rol>/password`, cada uno en su volumen
`dbsecret-<rol>`. Un fichero que ya tiene contenido no se regenera. `api`, `worker` y `restore` sólo montan, en
sólo lectura, las de los roles que necesitan; la del superusuario sólo la ve `postgres`. En cada arranque
`postgres` alinea los roles con esos ficheros.

Para leer una, cambiando el rol (`postgres` no publica ningún puerto: una herramienta externa como pgAdmin
necesita estar en `melora-net`, o llegar por un túnel SSH; si publicas el puerto, hazlo sólo en el bucle
local del anfitrión, `127.0.0.1:5432:5432`, nunca en todas las interfaces):

```sh
docker compose exec postgres cat /run/melora/db/superuser/password
```

## 6. Copias de seguridad

- La copia nocturna está **encendida** por defecto, a las 03:00 en `MELORA_BACKUP_TIMEZONE` (UTC si está vacía), y
  hay botón de copia manual en la app. Se ajusta con `MELORA_NIGHTLY_BACKUP_ENABLED` y `MELORA_BACKUP_TIMEZONE`,
  que están en el compose.
- Las copias van a `/backups` en `api`, que es la carpeta `/DATA/AppData/melora/backups` del anfitrión (o la ruta que
  hayas puesto: por ejemplo un disco externo, recomendable para que la copia no esté en el mismo disco).
- **Aparte, guarda la clave maestra** (`secret.key` del volumen `keyring`): la copia no la incluye por diseño.
- Restaurar **sobrescribe la base y los ficheros de todos los usuarios** y no se deshace. El servicio `restore` vive
  en `docker-compose.restore.yml`, con un perfil propio, y se ejecuta **fusionado** con el compose principal y con el
  proyecto nombrado:

  ```sh
  docker compose stop api worker
  docker compose -p melora -f docker-compose.yml -f docker-compose.restore.yml run --rm restore /backups/<copia>          # sin --yes sólo muestra qué restauraría
  docker compose -p melora -f docker-compose.yml -f docker-compose.restore.yml run --rm restore /backups/<copia> --yes
  docker compose up -d api worker
  ```

  El `-p melora` es necesario: sin él, Compose podría usar otro nombre de proyecto y no encontraría la red ni los
  volúmenes de tu instalación. Un `up` del par fusionado tampoco arranca `restore`, por su perfil.

  Tras restaurar, la instancia no está lista hasta que `api` reconcilia al arrancar. En una máquina nueva, los cuatro
  roles deben existir antes (los crea el script de inicialización, que va dentro de la imagen `melora-postgres`, con
  el volumen `pgdata` vacío).

- Tras **cualquier** restauración, al arrancar `api` se revocan todas las sesiones y se anulan las invitaciones y los
  restablecimientos de contraseña pendientes: avisa a los usuarios de que tendrán que volver a entrar.
- **No interrumpas `restore` mientras trabaja** (`docker stop`, cerrar la ventana, Ctrl-C): puede cortarlo sin decir
  en qué punto quedó. Un Ctrl-C mientras se importa el diario deja un mensaje con el estado y sale con 4 (o 3 si el
  diario ya se escribió); con `--key-file`, también mientras se restaura la base o se instala la clave (sale con 3).

### Llevar Melora a otra máquina

En la máquina nueva (B), con la copia de la antigua (A):

1. Instala y arranca B una vez como en los apartados 1-4. Después para `api` y `worker`. **No uses B entre medias**:
   cambiar la contraseña del Owner, un restablecimiento o un traspaso hacen que B deje de contar como nueva, y
   entonces el diario de seguridad de A no se importa solo (entrar o reiniciar no afecta).
2. Deja la copia en `/backups`, es decir, en la carpeta de copias del anfitrión (`/DATA/AppData/melora/backups`, o la
   que hayas puesto), legible por el usuario del servicio (PUID:PGID, `1000:1000` por defecto).
3. Lleva la clave maestra de A, de una de estas dos formas:
   - **Recomendado: el volumen `keyring` de A entero**, en lugar del de B y **antes** de restaurar. Llévalo por un
     medio tan protegido como la propia clave, que va en claro dentro. Además de la clave lleva el punto de control
     del diario de A, que permite comprobar si la copia es la más reciente. Si no lo es, `restore` sale con 4 y el
     diario exige la ceremonia (tabla de abajo). Luego:

     ```sh
     docker compose -p melora -f docker-compose.yml -f docker-compose.restore.yml run --rm restore /backups/<copia> --yes
     ```

   - **Sólo el fichero `secret.key` de A**, con `--key-file`. El fichero tiene que verse dentro del contenedor, por
     ejemplo montado en sólo lectura. Déjalo **de PUID y con permisos 600** (`chown <PUID>:<PGID>` y `chmod 600`),
     no legible por todos: es la clave maestra en claro. Si la ruta del anfitrión no existe, Docker monta un
     directorio vacío y `restore` se niega con «no es un fichero regular».

     ```sh
     docker compose -p melora -f docker-compose.yml -f docker-compose.restore.yml run --rm -v /ruta/en/el/anfitrion/secret.key:/run/clave-de-a:ro restore /backups/<copia> --yes --key-file /run/clave-de-a
     ```

     `restore` comprueba con esa clave que la copia es auténtica y la instala en el llavero de B **después** de
     restaurar la base. La clave que B tuviera la aparta junto a ella (`secret.key.set-aside-<fecha>-<aleatorio>`), no la
     borra. Como sin el punto de control de A Melora no puede saber si la copia es la más reciente, al importar el
     diario Administración muestra un aviso que se mantiene hasta que el Owner lo descarte: una cuenta borrada en A
     **después** de la copia puede haber vuelto.

     Tras un código 0 la clave ya está en el volumen `keyring`: **borra la copia del anfitrión** o guárdala fuera de
     la máquina, con las demás copias de la clave. El fichero `secret.key.set-aside-*` es la clave de B: hace falta
     para descifrar las copias que B hizo de sí misma. Si borras esas copias, bórralo también; si no, guárdalo como
     cualquier clave maestra.
4. Arranca: `docker compose up -d api worker`.

`--key-file` se niega (código 2, sin tocar nada) si `MELORA_SECRET_KEY` o `MELORA_SECRET_KEY_FILE` están puestas, o si
el llavero no es escribible. Si se niega porque el contenido del llavero es de otro usuario, cambia el propietario
**sin arrancar `api`**: un `api` sin clave genera una nueva. `<PUID>:<PGID>` son los del compose (`1000:1000` por
defecto).

```sh
docker compose -p melora -f docker-compose.yml -f docker-compose.restore.yml run --rm --entrypoint chown restore -R <PUID>:<PGID> /keyring
```

Las copias que B hizo de sí misma, en `/backups/<instance_id de B>/`, dejan de ser de esta instancia y la retención no
las borra. Se pueden borrar a mano.

**Códigos de salida de `restore`:**

| código | significa | qué hacer |
|---|---|---|
| 0 | restaurada | arrancar `api` y `worker`. Si la salida muestra la orden `melora journal import-from-backup`, el diario **no** se importó (B no contaba como nueva): sigue esa indicación |
| 1 | falló; la base queda como estaba | corregir la causa y repetir |
| 2 | se negó; no se cambió nada | leer el motivo, corregirlo y repetir |
| 3 | la base **ya está restaurada** (tras un Ctrl-C, **puede** estarlo) y queda un paso manual (p. ej. instalar la clave) | seguir el mensaje; **no repetir** la restauración sin comprobar la base |
| 4 | la base está restaurada, pero el diario de seguridad de la copia **no** se importó | seguir el mensaje; puede exigir la ceremonia `melora journal import-from-backup <copia> --accept-journal-loss` desde un terminal |

Detalle: `docs/decisions/0044-m25-backup-and-restore.md`, `docs/specifications/m25-backup.md` y el apartado
«Restaurar una copia de seguridad» de `MeloraServer/README.md`.
