# Desplegar Melora con las imágenes publicadas

Este directorio instala Melora **sin construir nada**: `docker-compose.yml` descarga
`ghcr.io/twindragon97/melora-api` y `ghcr.io/twindragon97/melora-worker` (sólo linux/amd64, etiquetas `X.Y.Z` y
`latest`, ADR-0046 §4). El compose de desarrollo (`../docker-compose.yml`) no cambia.

Tiene las mismas garantías que el de desarrollo: `api` ve `media` en sólo lectura; el `worker` no ve las copias ni
la contraseña de `melora_backup`, ni las de `melora_owner`/`melora_app`; el llavero va en su volumen y el `worker`
lo ve en sólo lectura; `restore` no arranca con `up`.

## 1. Preparar la configuración

1. Copia `env.example` como `.env` en este mismo directorio (`cp env.example .env`).
2. Sustituye cada `<MARCADOR>`. Las **cuatro contraseñas de roles y la del superusuario son obligatorias**
   (Compose se niega a arrancar sin ellas). El `.env` nunca se versiona ni se comparte.
3. Fija `MELORA_VERSION` a una versión concreta (p. ej. `0.30.0`) si quieres controlar cuándo actualizas.

**Clave maestra.** No tienes que crearla: en el primer arranque `api` genera `/keyring/secret.key` en el volumen
`keyring` y lo avisa en su log. **Guarda una copia aparte**: es lo que permite descifrar los secretos guardados
tras una restauración en otra máquina. Si prefieres aportarla tú, ver `MELORA_SECRET_KEY_FILE` en `env.example`.

## 2. En un host con Docker

El script que crea los roles de PostgreSQL es el del repositorio (`MeloraServer/docker/postgres-init/`), y el
compose lo busca en `../docker/postgres-init`. Lo más simple es clonar el repositorio:

```sh
git clone https://github.com/twindragon97/Melora.git
cd Melora/MeloraServer/deploy
cp env.example .env      # y editarlo
docker compose up -d
docker compose ps        # api debe pasar a "healthy"; el worker espera a que lo esté
```

## 3. En ZimaOS

1. Por SSH o desde el gestor de ficheros, crea `/DATA/AppData/melora/postgres-init/` y descarga ahí
   `01-init-roles.sh` (de `MeloraServer/docker/postgres-init/` en el repositorio; usa el enlace *Raw*).
2. En el `.env` (o en las variables de la app) pon
   `MELORA_POSTGRES_INIT_DIR=/DATA/AppData/melora/postgres-init`, además de todo lo de `env.example`.
3. En la tienda de apps: **Instalar una app personalizada → Importar** y pega o sube `docker-compose.yml`. El bloque
   `x-casaos` aporta el título «Melora», el icono y el puerto web (8000); no cambia el comportamiento de Compose.
4. Las variables obligatorias (contraseñas) deben estar definidas al importar; si ZimaOS no lee el `.env`,
   edítalas en la pantalla de la app antes de instalar.
5. El icono sale de `https://raw.githubusercontent.com/twindragon97/Melora/main/branding/melora-logo.png`; el
   repositorio debe ser público para que cargue.

## 4. Primera ejecución

- Las **migraciones** las aplica `api` sola al arrancar (bajo un candado, como `melora_owner`). El `worker`
  espera a que `api` esté sana y se niega a funcionar con un esquema que no conoce.
- El **Owner** se crea en ese primer arranque con `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL` y
  `MELORA_OWNER_PASSWORD` (o sus variantes `_FILE`), sólo si no existe ya un Owner activo; nunca se sobrescribe.
  Si faltan y no hay Owner, `api` falla al arrancar a propósito. Después, entra desde la app con esa cuenta e
  invita a los demás usuarios desde ella; puedes vaciar `MELORA_OWNER_PASSWORD`.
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

## 6. Copias de seguridad

- La copia nocturna está **encendida** (`MELORA_NIGHTLY_BACKUP_ENABLED=true`) a las 03:00 en
  `MELORA_BACKUP_TIMEZONE` (UTC si está vacía), y hay botón de copia manual en la app.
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

Detalle: `docs/decisions/0044-m25-backup-and-restore.md`, `docs/specifications/m25-backup.md` y el apartado
«Restaurar una copia de seguridad» de `MeloraServer/README.md`.
