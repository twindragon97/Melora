# Desplegar Melora con las imágenes publicadas

Este directorio instala Melora **sin construir nada**: `docker-compose.yml` descarga
`ghcr.io/twindragon97/melora-api` y `ghcr.io/twindragon97/melora-worker` (sólo linux/amd64, etiquetas `X.Y.Z` y
`latest`, ADR-0046 §4). El compose de desarrollo (`../docker-compose.yml`) no cambia.

Tiene las mismas garantías que el de desarrollo: `api` ve `media` en sólo lectura; el `worker` no ve las copias ni
la contraseña de `melora_backup`, ni las de `melora_owner`/`melora_app`; el llavero va en su volumen y el `worker`
lo ve en sólo lectura; `restore` no arranca con `up`.

Todos los parámetros (los del `.env` y el ajuste fino), con su valor por defecto y su efecto, están en
[`PARAMETERS.md`](PARAMETERS.md).

## 1. Preparar la configuración

1. Copia `env.example` como `.env` en este mismo directorio (`cp env.example .env`).
2. Las contraseñas de la base de datos (superusuario y los roles `melora_owner`, `melora_app`, `melora_worker` y
   `melora_backup`) **no se escriben en el `.env`**: las genera el servicio `postgres` en su primer arranque
   (32 bytes aleatorios en hexadecimal, una por rol). Si están en el `.env`, se ignoran. Lo que sí hay que
   rellenar es la del primer Owner (`MELORA_OWNER_PASSWORD`, o su variante `_FILE`): si falta y no hay Owner,
   `api` falla a propósito. El `.env` nunca se versiona ni se comparte.
3. Fija `MELORA_VERSION` a una versión concreta (p. ej. `1.0.0`) si quieres controlar cuándo actualizas.
   `latest` es la última versión **estable** y nunca apunta a una pre-release: para probar una (p. ej.
   `1.0.0-rc.1`) pon su número exacto en `MELORA_VERSION`.

**TLS.** La API escucha en **HTTP plano**. No la expongas a Internet sin un proxy inverso con TLS delante; úsala
sólo dentro de tu red local o por VPN. Si la publicas con un proxy, pon su dirección `https://...` en
`MELORA_PUBLIC_URL` para que los enlaces de invitación y el retorno de Last.fm la usen.

**Clave maestra.** No tienes que crearla: en el primer arranque `api` genera `/keyring/secret.key` en el volumen
`keyring` y lo avisa en su log. **Guarda una copia aparte**: es lo que permite descifrar los secretos guardados
tras una restauración en otra máquina. Si prefieres aportarla tú, ver `MELORA_SECRET_KEY_FILE` en `env.example`.

## 2. En un host con Docker

El script que crea los roles de PostgreSQL va incrustado en el propio compose (`configs:`), así que no hace falta
ningún otro fichero. Lo más simple es clonar el repositorio:

```sh
git clone https://github.com/twindragon97/Melora.git
cd Melora/MeloraServer/deploy
cp env.example .env      # y editarlo
docker compose up -d
docker compose ps        # api debe pasar a "healthy"; el worker espera a que lo esté
```

## 3. En ZimaOS

**Esta sección todavía NO está probada en un ZimaOS real.** Avisos:

- El importador puede quejarse de variables vacías (p. ej. la contraseña del Owner) antes de dejarte editarlas.
  Si pasa, rellénalas en la pantalla de variables de la app antes de instalar.
- Requiere Docker Compose 2.23 o superior (por `configs.content`).
- Las imágenes de GHCR deben ser **públicas** para descargarse sin iniciar sesión.

1. Define las variables de `env.example` (en el `.env` o en las variables de la app). El script de roles ya va
   dentro del compose (requiere Docker Compose 2.23 o superior).
2. En la tienda de apps: **Instalar una app personalizada → Importar** y pega o sube `docker-compose.yml`. El bloque
   `x-casaos` aporta el título «Melora», el icono y el puerto web (8000); no cambia el comportamiento de Compose.
3. Las variables del primer Owner deben estar definidas al importar; si ZimaOS no lee el `.env`, edítalas en la
   pantalla de la app antes de instalar. Las contraseñas de la base no hacen falta: las genera `postgres`.
4. El icono sale de `https://raw.githubusercontent.com/twindragon97/Melora/main/branding/melora-logo.png`; el
   repositorio debe ser público para que cargue.

## 4. Primera ejecución

- Las **migraciones** las aplica `api` sola al arrancar (bajo un candado, como `melora_owner`). El `worker`
  espera a que `api` esté sana y se niega a funcionar con un esquema que no conoce.
- El **Owner** se crea en ese primer arranque con `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL` y
  `MELORA_OWNER_PASSWORD` (o sus variantes `_FILE`), sólo si no existe ya un Owner activo; nunca se sobrescribe.
  Si faltan y no hay Owner, `api` falla al arrancar a propósito. Después, entra desde la app con esa cuenta e
  invita a los demás usuarios desde ella. Para no dejar la contraseña del Owner en el `.env`, vacíala **y**
  recrea `api` (`docker compose up -d`); si sólo la vacías sin recrear, el contenedor en marcha la conserva. O usa
  `MELORA_OWNER_PASSWORD_FILE` desde el principio.
- Comprobación: `curl http://<host>:8000/healthz` responde `200`.
- En la app cliente, la dirección del servidor es `http://<host>:<MELORA_API_PUBLISHED_PORT>`.

## 5. Actualizar

`api` y `worker` deben ir **a la vez y a la misma versión**: una migración nueva deja al `worker` viejo reiniciándose
en bucle («Esquema de base de datos desalineado»). No es un fallo, es la guarda.

```sh
# cambia MELORA_VERSION en .env (o déjala en latest), y:
docker compose pull
docker compose up -d
```

Antes de actualizar, haz una copia manual desde la app (o confía en la nocturna). Los datos viven en volúmenes con
nombre, así que sobreviven a recrear los contenedores.

**Si actualizas una instalación que tenía las contraseñas de la base en el `.env`:** esas variables ya no se
usan. En el primer arranque con el compose nuevo `postgres` genera contraseñas nuevas, las fija en los roles
(crea los que falten) y las anteriores dejan de valer. Borra esas líneas del `.env`. Requiere que el socket local
de `postgres` admita al superusuario sin contraseña (lo normal en la imagen oficial); si no, `postgres` no arranca
y lo dice en su log.

## Contraseñas de la base de datos

Las genera `postgres` la primera vez que arranca: 32 bytes aleatorios en hexadecimal, un fichero por rol
(`superuser`, `owner`, `app`, `worker`, `backup`) en `/run/melora/db/<rol>/password`, cada uno en su volumen
`dbsecret-<rol>`. Un fichero que ya tiene contenido no se regenera. `api`, `worker` y `restore` sólo montan, en
sólo lectura, las de los roles que necesitan; la del superusuario sólo la ve `postgres`. En cada arranque
`postgres` alinea los roles con esos ficheros.

Para leer una, cambiando el rol (`postgres` no publica ningún puerto: una herramienta externa como pgAdmin
necesita estar en la red del compose, o llegar por un túnel SSH; si publicas el puerto, hazlo sólo en el bucle
local del anfitrión, `127.0.0.1:5432:5432`, nunca en todas las interfaces):

```sh
docker compose exec postgres cat /run/melora/db/superuser/password
```

## 6. Copias de seguridad

- La copia nocturna está **encendida** por defecto, a las 03:00 en `MELORA_BACKUP_TIMEZONE` (UTC si está vacía), y
  hay botón de copia manual en la app. Se ajusta con `MELORA_NIGHTLY_BACKUP_ENABLED` y `MELORA_BACKUP_TIMEZONE`,
  que están en el compose y se cambian desde el `.env`.
- Las copias van a `/backups` en `api`: el volumen `backups`, o la ruta del anfitrión de `MELORA_BACKUP_HOST_PATH`
  (p. ej. un disco externo; recomendable, para que la copia no esté en el mismo disco).
- **Aparte, guarda la clave maestra** (`secret.key` del volumen `keyring`): la copia no la incluye por diseño.
- Restaurar **sobrescribe la base y los ficheros de todos los usuarios** y no se deshace:

  ```sh
  docker compose stop api worker
  docker compose run --rm restore /backups/<copia>          # sin --yes sólo muestra qué restauraría
  docker compose run --rm restore /backups/<copia> --yes
  docker compose up -d api worker
  ```

  Tras restaurar, la instancia no está lista hasta que `api` reconcilia al arrancar. En una máquina nueva, los cuatro
  roles deben existir antes (los crea el script de inicialización con el volumen `pgdata` vacío).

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
2. Deja la copia en `/backups`, es decir, en `MELORA_BACKUP_HOST_PATH` o en el volumen `backups`, legible por el
   usuario del servicio (PUID:PGID, `1000:1000` si no los fijaste en `.env`).
3. Lleva la clave maestra de A, de una de estas dos formas:
   - **Recomendado: el volumen `keyring` de A entero**, en lugar del de B y **antes** de restaurar. Llévalo por un
     medio tan protegido como la propia clave, que va en claro dentro. Además de la clave lleva el punto de control
     del diario de A, que permite comprobar si la copia es la más reciente. Si no lo es, `restore` sale con 4 y el
     diario exige la ceremonia (tabla de abajo). Luego:

     ```sh
     docker compose run --rm restore /backups/<copia> --yes
     ```

   - **Sólo el fichero `secret.key` de A**, con `--key-file`. El fichero tiene que verse dentro del contenedor, por
     ejemplo montado en sólo lectura. Déjalo **de PUID y con permisos 600** (`chown <PUID>:<PGID>` y `chmod 600`),
     no legible por todos: es la clave maestra en claro. Si la ruta del anfitrión no existe, Docker monta un
     directorio vacío y `restore` se niega con «no es un fichero regular».

     ```sh
     docker compose run --rm -v /ruta/en/el/anfitrion/secret.key:/run/clave-de-a:ro restore /backups/<copia> --yes --key-file /run/clave-de-a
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
**sin arrancar `api`**: un `api` sin clave genera una nueva. `<PUID>:<PGID>` son los de tu `.env`, o `1000:1000` si no
los fijaste (los valores por defecto de este `docker-compose.yml`).

```sh
docker compose run --rm --entrypoint chown restore -R <PUID>:<PGID> /keyring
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
