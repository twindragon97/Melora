# Parámetros de Melora

Esta guía recoge lo que se puede configurar en un despliegue con el `docker-compose.yml` de la raíz del repositorio.
El `README.md` de este directorio explica cómo instalar; aquí está cada parámetro, su valor por defecto y qué pasa si
lo cambias.

No hay `.env`: el compose lleva todos sus valores escritos tal cual (ZimaOS no resuelve variables). Un parámetro se
cambia editando su línea en el compose, o en el formulario de la app si instalas en ZimaOS. Un valor entre comillas
vacías (`NOMBRE: ""`) cuenta como «no definido» y se usa el valor por defecto. El compose puede contener secretos
(la contraseña del Owner, las claves de Last.fm): no lo compartas relleno.

## 1. Imprescindibles

Sin estos, la instalación no arranca o no es utilizable:

| Variable | Qué es |
|---|---|
| `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL`, `MELORA_OWNER_PASSWORD` | El primer Owner. Ver el apartado 6. |

Todo lo demás tiene un valor que sirve. Si no cambias nada más, Melora funciona con: la API en el puerto 8000 del
anfitrión, la clave maestra generada en el primer arranque, la copia nocturna encendida (03:00 UTC), 4 descargas
simultáneas, las pistas en `/DATA/AppData/melora/media`, las copias en `/DATA/AppData/melora/backups` y el resto de
los datos en volúmenes con nombre. Un valor que dejes entre `<` y `>` (por ejemplo `<USUARIO_OWNER>`) es un marcador
sin editar y se rechaza.

## 2. Ajustes habituales

Son los que el compose ya trae escritos; se cambian en su línea del compose (o en el formulario de ZimaOS):

| Parámetro | Valor en el compose | Efecto | Dónde se edita |
|---|---|---|---|
| Etiqueta de las imágenes | `1.0.0-rc.5` | Versión de `melora-api`, `melora-worker` y `melora-postgres`; las tres llevan la misma. Para actualizar se cambia en los servicios `postgres`, `api` y `worker` y en el servicio `restore` del fichero de restauración. Las pre-releases no tienen `latest`. | `image:` de cada servicio |
| Puerto de la API | `"8000:8000"` | El primer número es el puerto del anfitrión; dentro del contenedor sigue siendo el 8000. | `ports:` de `api` |
| Carpeta de pistas | `/DATA/AppData/melora/media` | Carpeta del anfitrión para las pistas. Ruta absoluta; se escribe igual en `api`, `worker` y `restore`. | `volumes:` de `api`, `worker` y `restore` |
| Carpeta de copias | `/DATA/AppData/melora/backups` | Carpeta del anfitrión para las copias. Recomendable un disco distinto del de los datos. Igual en `api` y `restore`. | `volumes:` de `api` y `restore` |
| `MELORA_PUBLIC_URL` | vacío | Dirección con la que los clientes llegan al servidor (`http://192.168.1.10:8000` o `https://musica.example.org`). Se usa en los enlaces de invitación, de restablecimiento y en el retorno de Last.fm. Sólo `http` o `https`, sin usuario, sin parámetros ni `#`; admite una ruta si el proxy cuelga Melora de un subdirectorio. Con `http` el log lo avisa: todo viaja sin cifrar, contraseñas incluidas; aceptable sólo en una red local de confianza. | api, worker |
| `MELORA_TRUSTED_PROXIES` | vacío | Proxies inversos de confianza (apartado 5). | api |
| `MELORA_NIGHTLY_BACKUP_ENABLED` | `true` | Copia nocturna automática (`true`/`false`). | api |
| `MELORA_BACKUP_TIMEZONE` | vacío (UTC) | Zona horaria IANA (p. ej. `Europe/Madrid`) en la que se calcula la hora de la copia nocturna (03:00 de esa zona). Un nombre que no existe impide arrancar. | api |
| `MELORA_WORKER_SLOTS` | `4` | Descargas que el worker procesa a la vez. Entero, mínimo 1. | worker |
| `PUID`, `PGID` | `"1000"` | Usuario y grupo con los que corren `api` y `worker` (apartado 12). | `environment:` de `api`, `worker` y `restore` |

## 3. Cómo añadir otro parámetro

El compose sólo pasa a cada contenedor las variables que aparecen en su `environment`. **Una variable que no esté
en el `environment` del servicio no llega al contenedor**, y el servidor la ignora sin avisar.

Para ajustar un parámetro de las tablas del apartado 15, añade al `environment` del servicio que lo lee (la columna
«Lee» dice cuál; si dice «api, worker», a los dos) una línea con su **valor literal**:

```yaml
  api:
    environment:
      # ...las líneas que ya hay...
      MELORA_LOG_LEVEL: "DEBUG"
```

No uses `${...}` ni `<...>`: ZimaOS no los resuelve y el compose publicado no los lleva. Los valores van entre
comillas, también los números y `true`/`false`. En ZimaOS, la línea nueva se añade editando la app (en su formulario
de variables, o en el compose de la app si tu versión permite editarlo); por línea de órdenes, se edita el fichero.
Después, `docker compose up -d` recrea los contenedores afectados.

**No uses `env_file:`** en `api` ni en `worker`: metería todos sus valores en ese contenedor, secretos incluidos
(contraseña del Owner, claves de Last.fm, clave maestra), y el reparto de secretos entre servicios deja de valer.

## 4. Qué no se puede cambiar después del primer arranque

| Parámetro | Por qué |
|---|---|
| `MELORA_DB_NAME`, `MELORA_DB_OWNER_USER`, `MELORA_DB_APP_USER`, `MELORA_DB_WORKER_USER` | La base y los roles se crean la primera vez que `postgres` arranca con el volumen `pgdata` vacío. Cambiar un nombre después crea un rol o una base nuevos y vacíos, o hace fallar el arranque; no renombra los existentes. Los tres nombres de rol, y el del superusuario, deben ser distintos entre sí y distintos de `melora_backup`. |
| La clave maestra (`MELORA_SECRET_KEY` / `MELORA_SECRET_KEY_FILE` / `secret.key`) | Cifra secretos ya guardados (vinculaciones de Last.fm). Con otra clave dejan de poder descifrarse. Ver el apartado 7. |
| Las contraseñas de los roles de la base | Las genera `postgres` una sola vez y no se regeneran. Ver el apartado 8. |
| El Owner inicial | Sólo se lee mientras no exista un Owner activo; cambiar las variables después no hace nada. |
| `MELORA_ENVIRONMENT` | Debe ser `production` (el valor por defecto). `development` es sólo para quien desarrolla Melora. |

Se pueden cambiar sin riesgo (recrear los contenedores basta): la etiqueta de las imágenes, las rutas de carpetas del
anfitrión (moviendo antes los datos), el puerto publicado, el proxy, las copias y todo el ajuste fino. `PUID`/`PGID`
también, pero las pistas y las copias están en carpetas del anfitrión y el contenedor no les cambia el dueño
(salvo la raíz vacía de root, apartado 12): si el nuevo usuario no puede escribir en las pistas, el worker no arranca;
si no puede escribir en las copias, `api` arranca, deja la advertencia en su log y en la pantalla de copias de
Administración, y las copias fallan.

## 5. Red y proxy

La API escucha en **HTTP plano** (puerto 8000 del contenedor). No la expongas a Internet sin un proxy inverso con
TLS delante.

`MELORA_TRUSTED_PROXIES` es una lista de IP o redes CIDR, separadas por comas, de los proxies de los que Melora acepta
la cabecera `X-Forwarded-For` para saber la IP real del cliente (la usa para los límites de intentos de login y de
peticiones). Vacío, el valor por defecto, significa ninguno. Cómo declararlo bien:

- **Pon sólo la IP exacta del proxy tal como la ve `api`** (una IP o un `/32`), **nunca la subred de `melora-net`**
  ni tu LAN: todo contenedor de esa red podría falsificar su IP de cliente y saltarse los límites por IP. Cuanto más
  amplia la lista, más gente puede hacerse pasar por otra IP. Se rechazan `*`, `0.0.0.0/0` y `::/0`, las redes más
  amplias que `/8` (IPv4) o `/16` (IPv6) y las IPv6 que incrustan IPv4 de forma equivalente. Una entrada con un valor
  inválido impide arrancar.
- **Aislamiento de la base.** `postgres` sólo se alcanza desde `melora-net`, la red propia del proyecto: ningún otro
  contenedor del equipo llega a `postgres:5432`, tampoco en ZimaOS. Un proxy en otro contenedor que se una a
  `melora-net` para llegar a `api` pasa a estar en esa red, y desde ahí sí vería la base (sin la contraseña no entra,
  pero está al alcance): úsalo sólo si confías en él. La IP de un contenedor puede cambiar al recrearlo, así que
  tras recrear el proxy comprueba que sigue siendo la que pusiste. El nombre real de la red lleva el del proyecto como
  prefijo (`docker network ls`).
- **Con proxy activo, el puerto de `api` no debe ser alcanzable sin pasar por él.** Según dónde esté el proxy:
  - **Proxy en un contenedor unido a `melora-net`** (lo recomendable): pon la IP de ese contenedor y **quita** la
    línea `ports:` de `api`; el proxy llega por la red interna.
  - **Proxy instalado en el propio anfitrión**: publica el puerto sólo en el bucle local (cambia en el compose
    `"8000:8000"` por `"127.0.0.1:8000:8000"`). `api`
    verá al proxy con la IP de la pasarela del bridge, y ésa es la que hay que poner. Ten en cuenta que entonces
    cualquier proceso del anfitrión puede falsificar su IP. Publicar en `127.0.0.1` sólo protege de la LAN con
    Docker Engine 28 o posterior; con una versión anterior, los equipos de tu red podían llegar a un puerto
    publicado en `127.0.0.1` y hace falta un cortafuegos en el anfitrión. Por eso se recomienda el proxy en la red
    del compose.
  - **Nunca** pongas la pasarela en la lista con el puerto publicado en todas las interfaces: en ese caso (y siempre
    en Docker Desktop) las conexiones de fuera llegan desde la pasarela, y cualquiera que se salte el proxy falsifica
    su IP.
- **El proxy debe añadir la IP del cliente** a `X-Forwarded-For` (nginx: `$proxy_add_x_forwarded_for`; Caddy y
  Traefik lo hacen por defecto), no reenviar la cabecera del cliente tal cual ni usar sólo `X-Real-IP`. Si no, el
  cliente elige la clave con la que se le limita.
- Si el proxy llega por IPv6, o por IPv4 mapeada (`::ffff:172.18.0.5`), escribe esa forma exacta; ampliar la lista no
  es el arreglo.
- **Cómo comprobarlo:** haz una petición con `curl -H "X-Forwarded-For: 1.2.3.4" http://<host>:<puerto>/healthz` al
  puerto directo, y otra igual a través del proxy, y mira en el log de acceso de `api` (`docker compose logs api`)
  qué IP queda en cada una. Directo debe salir la IP de quien conecta, no `1.2.3.4`.

Si publicas con proxy, pon su dirección `https://...` en `MELORA_PUBLIC_URL`.

`MELORA_API_HOST` (`0.0.0.0` en la imagen) y `MELORA_API_PORT` (`8000`) son la dirección interna de escucha;
no hace falta tocarlas. Con `docker run --network host` suelto la imagen escucharía en todas las interfaces del
anfitrión.

## 6. Owner inicial

`MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL` y `MELORA_OWNER_PASSWORD` crean la cuenta Owner en el primer arranque,
sólo si no existe ya un Owner activo (nunca se sobrescribe). Si faltan y no hay Owner, `api` falla a propósito.

- Cada una admite una variante `_FILE` (`MELORA_OWNER_USERNAME_FILE`, `MELORA_OWNER_EMAIL_FILE`,
  `MELORA_OWNER_PASSWORD_FILE`) con la ruta de un fichero montado dentro del contenedor. No definas una variable y su `_FILE` a la vez: es un error de configuración.
- Para no dejar la contraseña en el compose, vacíala (`MELORA_OWNER_PASSWORD: ""`) **y** recrea `api`
  (`docker compose up -d`); si sólo la vacías sin recrear, el contenedor en marcha la conserva. Evita comillas y
  espacios en la contraseña.
- Después entra desde la app con esa cuenta e invita a los demás usuarios.

## 7. Clave maestra

Cifra los secretos que Melora guarda (por ejemplo la vinculación de cada usuario con Last.fm). **La copia de
seguridad no la incluye por diseño**: guárdala aparte.

- Sin hacer nada, `api` genera `/keyring/secret.key` en el volumen `keyring` en el primer arranque y lo avisa en el
  log. Copia ese fichero a un sitio seguro.
- `MELORA_SECRET_KEY_FILE`: ruta, **dentro del contenedor**, de un fichero que tú montas. Gana sobre la variable
  directa. Móntalo en **sólo lectura en `api` y en `worker`** (los dos leen la clave) y, para restaurar, también en
  `restore`; con una ruta fuera del volumen `keyring`, el volumen `keyring` deja de ser quien la guarda. El fichero
  tiene que ser **del usuario con el que corre el proceso** (`PUID`, o el de `user:` si lo usas) y **sin permisos de
  grupo ni de otros** (`0600` o `0400`); el grupo no se comprueba. Si no, el servidor se niega a usarlo, y fuera de
  `/keyring` el contenedor no le cambia el dueño.
- `MELORA_SECRET_KEY`: el valor directo. Menos recomendable: queda en el entorno del contenedor.
- Con `MELORA_SECRET_KEY` definida, el servidor no genera nada. Con `MELORA_SECRET_KEY_FILE`, **el fichero debe
  existir antes de arrancar**. Si falta en el primer arranque (todavía no hay nada cifrado), `api` intenta generarlo
  en esa ruta, y eso sólo funciona si la ruta está en un montaje con escritura; con el montaje en sólo lectura
  recomendado arriba el arranque falla, y en una ruta sin montar la clave se perdería al recrear el contenedor. Si
  montas un fichero del anfitrión que no existe, Docker crea un directorio en su lugar y el arranque falla. Si defines
  las dos variables y el fichero no existe, no arranca. Con la clave equivocada, los secretos guardados no se pueden descifrar. Para llevar la clave a otra máquina, ver «Llevar Melora a otra máquina» en `README.md`.
- El worker monta `keyring` en sólo lectura: quien genera la clave es `api`, así que `api` debe haber arrancado
  primero (el compose ya lo ordena).

## 8. Contraseñas internas y sus volúmenes

Las contraseñas de PostgreSQL (superusuario y roles `owner`, `app`, `worker`, `backup`) **no se escriben en el
compose**: las genera `postgres` en el primer arranque, una por rol, en volúmenes `dbsecret-<rol>` (`/run/melora/db/<rol>/password`).
Un fichero que ya tiene contenido no se regenera; si pones uno a mano, guárdalo sin salto de línea al final de estilo
Windows (CRLF): `postgres` se quedaría con el retorno de carro como parte de la contraseña, la API no, y la conexión
se rechazaría. Cada servicio monta, en sólo lectura, sólo los de los roles que usa:
`api` los de `owner`, `app` y `backup`; `worker` el de `worker`; `restore` el de `owner`; el del superusuario sólo lo
ve `postgres`.

**Importante:** los ficheros son legibles por cualquier usuario dentro del contenedor que los monta (permisos `0444`).
El aislamiento entre servicios lo da **qué volumen monta cada contenedor**, no el usuario con el que corre el
proceso. Por eso `worker` no ve la contraseña de `melora_owner` ni la de `melora_backup`: no monta esos volúmenes.
No montes un volumen `dbsecret-*` en un servicio que no lo necesita.

Las variables `MELORA_DB_OWNER_PASSWORD`, `MELORA_DB_APP_PASSWORD`, `MELORA_DB_WORKER_PASSWORD`,
`MELORA_DB_BACKUP_PASSWORD` y sus variantes `MELORA_DB_OWNER_PASSWORD_FILE`, `MELORA_DB_APP_PASSWORD_FILE`,
`MELORA_DB_WORKER_PASSWORD_FILE` y `MELORA_DB_BACKUP_PASSWORD_FILE` existen para otros despliegues; con este compose
no se pasan al contenedor y se ignoran: no las añadas.

`MELORA_DB_HOST` (`postgres`) y `MELORA_DB_PORT` (`5432`) los fija el compose; no los cambies.

## 9. Copias

La copia nocturna usa `MELORA_NIGHTLY_BACKUP_ENABLED` y `MELORA_BACKUP_TIMEZONE` (apartado 2) y se escribe en
`/backups` dentro de `api`. Hay además botón de copia manual en la app. Restaurar y trasladar a otra máquina están
explicados en `README.md`. Recuerda:

- Guarda la clave maestra aparte (apartado 7).
- `restore` está en `docker-compose.restore.yml` y se ejecuta con
  `docker compose -p melora -f docker-compose.yml -f docker-compose.restore.yml run --rm restore /backups/<copia>`;
  sin `--yes` sólo muestra lo que restauraría. Sus códigos de salida están en `README.md`.
- Tras restaurar se revocan todas las sesiones: los usuarios tendrán que volver a entrar.

## 10. Last.fm

`MELORA_LASTFM_API_KEY` y `MELORA_LASTFM_SHARED_SECRET`: **las dos o ninguna**; con una sola el servidor no arranca.
Se obtienen registrando una aplicación en Last.fm. Con las dos, cada usuario puede vincular su cuenta desde la app.
`MELORA_PUBLIC_URL` debe ser alcanzable por el navegador del usuario (el retorno de la vinculación va a esa
dirección). El secreto compartido es un secreto: no lo publiques ni lo pegues en un log. El ritmo de peticiones y el
envío de escuchas se ajustan en el apartado 15.

### Token de ListenBrainz

`MELORA_LISTENBRAINZ_TOKEN`: opcional. Abre el material por artista de ListenBrainz («top recordings»). Se obtiene en
tu perfil de ListenBrainz (ajustes del usuario) y tiene forma de UUID de 36 caracteres. Vacío es válido: sólo se
pierde ese material. Es un secreto: no lo publiques ni lo pegues en un log.

## 11. Worker, yt-dlp y MusicBrainz

- `MELORA_WORKER_SLOTS` (apartado 2): descargas simultáneas. La imagen ya trae 4; el valor por defecto del programa
  sin la imagen sería 1.
- La imagen ya trae yt-dlp y deno como respaldo fijo. El volumen `toolchain` sólo guarda las versiones nuevas que
  baja el actualizador (desde PyPI); el worker necesita Internet para descargar pistas y, con la actualización
  automática activa, para consultar PyPI.
  `MELORA_YTDLP_AUTO_UPDATE=false` (también `0`, `no`, `off`) desactiva la actualización automática y además hace que
  se ignore una versión ya instalada en el volumen y se use la de la imagen; el resto de valores la deja activa.
  `MELORA_YTDLP_SMOKE_VIDEO_ID` es el identificador de vídeo (11 caracteres) con el que se comprueba una versión
  nueva antes de usarla; el defecto es válido.
- `MELORA_MUSICBRAINZ_CONTACT`: correo o URL (ASCII, hasta 200 caracteres) que se incluye en la cabecera de las
  peticiones a MusicBrainz, que lo pide a quien lo usa. Vacío apaga esa capa de enriquecimiento.
- `MELORA_ACQUISITION_PREFERRED_SOURCE_FORMAT`: `aac` (defecto), `opus` o `auto`. Cualquier otro valor impide arrancar.
- `MELORA_YTDLP_AUTO_UPDATE`, `MELORA_YTDLP_SMOKE_VIDEO_ID`, `MELORA_MUSICBRAINZ_CONTACT` y
  `MELORA_ACQUISITION_PREFERRED_SOURCE_FORMAT` no están en el compose: se añaden al `environment` de **worker**
  (apartado 3). La última sólo tiene efecto en `worker`; `api` la valida al arrancar, así que un valor
  inválido en `api` también impide arrancar.
- Los ficheros temporales de una descarga viven en `/data/tmp`, que **no es un volumen**: está en la capa del
  contenedor y se vacía en cada arranque de `api` y `worker`. No montes ahí una carpeta con contenido que quieras
  conservar.

## 12. Volúmenes, rutas y UID

| Dentro del contenedor | Volumen | Lo escribe | Contiene |
|---|---|---|---|
| `/data/media` | carpeta `/DATA/AppData/melora/media` del anfitrión | `worker` | pistas; `api` las ve en sólo lectura |
| `/data/artwork` | `artwork` | `api` | carátulas |
| `/data/cache`, `/data/instance` | `cache`, `instance` | `api` (`cache` también `worker`) | caché e identidad de la instancia; `worker` ve `instance` en sólo lectura |
| `/data/toolchain` | `toolchain` | `worker` | yt-dlp |
| `/keyring` | `keyring` | `api` | clave maestra |
| `/backups` | carpeta `/DATA/AppData/melora/backups` del anfitrión | `api` | copias |
| `/var/lib/postgresql/data` | `pgdata` | `postgres` | la base |

`PUID` y `PGID` fijan con qué usuario y grupo corren `api` y `worker`. El punto de entrada de la imagen ajusta la
cuenta `melora` a esos ids, reasigna el propietario de las carpetas de datos y baja privilegios (sin capacidades y
con `no-new-privileges`). Las pistas y las copias están en carpetas del anfitrión, y el contenedor **no cambia el
propietario de esas carpetas, con una única excepción**: si la carpeta de pistas o la de copias no existía, Docker la
crea como root; al arrancar, Melora se adjudica **sólo esa raíz** (sin recursión y sin tocar el modo) cuando está
vacía y es de root, y lo deja en el registro. Una carpeta con contenido, o de otro dueño, no se toca: si el usuario
`PUID`/`PGID` no puede escribir en ella, la comprobación de acceso lo avisa (apartado 17). En ese caso pon en
`PUID`/`PGID` el usuario y grupo de su dueño (`id -u`, `id -g` en Linux) o cambia el dueño de la carpeta. En
cambio, una carpeta del anfitrión montada con un override en
otra ruta de datos (`/data/artwork`, `/data/cache`, `/data/instance`, `/keyring`, `/data/toolchain`) sí se reasigna
entera, con todo lo que contenga: usa siempre una carpeta vacía dedicada sólo a eso.

Una advertencia más: el punto de entrada decide que `/data/media` o `/backups` es un volumen con nombre de Docker (y
entonces reasigna su propietario de forma recursiva) **por la forma de la ruta de origen**: si termina en
`…/volumes/<algo>/_data`. Una carpeta del anfitrión cuya ruta tenga esa forma se trata como volumen y se le reasigna
el propietario entero. No uses una carpeta así.

Si quieres entrar en un contenedor con el mismo usuario con el que corre el servicio, usa
`docker compose exec --user melora api sh`; sin `--user`, entras como root.

## 13. Avisos esperados en el log

No son fallos:

- **«ASGI callable returned without completing response.»** en el log de Uvicorn, de vez en cuando: es el corte
  programado del canal de eventos en tiempo real (SSE) por plazo; el cliente reconecta solo.
- **«Unsupported upgrade request.»** y **«No supported WebSocket library detected. Please use pip install…»** si
  algún cliente o escáner intenta abrir un WebSocket. Melora no usa WebSockets y los tiene desactivados a propósito;
  no hay nada que instalar.
- Con `MELORA_PUBLIC_URL` en `http`: aviso de que el aviso de Last.fm y los enlaces de vinculación viajarán sin
  cifrar. En la práctica, con `http` todo el tráfico va sin cifrar (contraseñas de login, tokens de sesión, enlaces
  de invitación y restablecimiento): aceptable sólo en una red local de confianza.
- La primera vez, `api` avisa de que ha generado la clave maestra: copia el fichero.

Códigos de salida del proceso que conviene reconocer: el **5** significa que PostgreSQL rechazó la credencial o que
la base no existe (nombre de base o de rol incorrecto, o contraseñas que ya no coinciden): **reintentar no lo
arregla**. `restore` tiene sus propios códigos (README).

Otras notas de log: `MELORA_LOG_LEVEL` admite `DEBUG`, `INFO` (defecto), `WARNING`, `ERROR` y `CRITICAL`; **no**
admite `WARN`, `FATAL` ni `NOTSET`, y un valor distinto impide arrancar.

## 14. Métricas

`MELORA_METRICS_PORT`: puerto, distinto del de la API (1-65535), en el que `api` expone métricas en formato
Prometheus. Vacío (el defecto) las apaga. Un valor no numérico o igual al de la API impide arrancar.

- **No publiques ese puerto fuera de la red interna del compose.** El servidor de métricas escucha en el mismo host
  que la API, y dentro del contenedor es `0.0.0.0`: cualquier contenedor de la red (`worker`, `postgres`, un proxy)
  llega a él **sin autenticación**. No lo pongas en `ports:`. Fuera de Docker, con `MELORA_API_HOST=0.0.0.0`, queda
  abierto a tu LAN.
- Responde a cualquier ruta con la exposición completa. Muestra la versión del servidor (`melora_build_info`).
- **Privacidad:** son valores agregados, nunca de quién; pero en una instancia de una o dos personas lo agregado casi
  equivale a lo individual: se ve cuándo hay alguien conectado, si la cola de descargas falla o está llena y la hora
  de las copias. Trátalas como datos internos.
- No hay métrica del latido del worker (no existe tal latido guardado). Para saber si los valores están viejos,
  mira `melora_metrics_refresh_success_timestamp_seconds`: es la marca de la última lectura correcta.
- Un par de la red interna con muchas conexiones lentas podría agotar recursos del proceso `api`: otra razón para no
  exponerlo.

## 15. Ajuste fino

Valores por defecto razonables; no hace falta tocarlos. Para usar uno, añádelo al `environment` del servicio de la
columna «Lee» (apartado 3). Un valor fuera de rango o no numérico impide arrancar (salvo donde se indica) y el mensaje nombra la variable. La
columna «Rango» indica el mínimo y, cuando existe, el máximo.

### Servidor, sesiones y contraseñas

| Variable | Defecto | Rango / valores | Efecto | Lee |
|---|---|---|---|---|
| `MELORA_ENVIRONMENT` | `production` | `production`, `development` | Entorno declarado; déjalo en `production`. | api, worker |
| `MELORA_ENV_FILE` | vacío | ruta de un fichero | Fichero `.env` alternativo que el servidor lee él mismo. No se usa en el compose. | api, worker |
| `MELORA_API_HOST` | `0.0.0.0` (imagen) | dirección | Interfaz de escucha interna. | api |
| `MELORA_API_PORT` | `8000` | puerto | Puerto interno de la API. | api |
| `MELORA_LOG_LEVEL` | `INFO` | DEBUG, INFO, WARNING, ERROR, CRITICAL | Nivel de log. | api, worker |
| `MELORA_MIGRATION_LOCK_TIMEOUT_MS` | `5000` | entero | Espera máxima por el candado de las migraciones. | api |
| `MELORA_WORKER_HEARTBEAT_INTERVAL_SECONDS` | `15` | número | Intervalo del latido de mantenimiento del worker (una línea de log); es además el tic con el que el worker comprueba la purga de auditoría. No lo pongas a 0 ni negativo. | worker |
| `MELORA_AUDIT_PURGE_INTERVAL_SECONDS` | `3600` | >= 1 | Cada cuánto se purga la auditoría caducada. | worker |
| `MELORA_MINIMUM_CLIENT_VERSION` | `0.1.0` | versión | Versión mínima de la app cliente que el servidor acepta. | api |
| `MELORA_SERVER_NAME` | vacío | texto | Nombre que el servidor muestra a los clientes. | api |
| `MELORA_ACCESS_TOKEN_TTL_SECONDS` | `900` | >= 1 | Vida del token de acceso. | api |
| `MELORA_SESSION_LAST_SEEN_THROTTLE_SECONDS` | `60` | >= 0 | Frecuencia mínima con la que se anota «visto por última vez». | api |
| `MELORA_REFRESH_REUSE_GRACE_SECONDS` | `60` | >= 0 | Margen en el que reusar un token de renovación no se toma por robo. Súbelo como mucho unos segundos: un margen grande debilita la detección de un token robado. | api |
| `MELORA_REFRESH_TTL_REMEMBERED_DAYS` | `90` | >= 1 | Vida de la sesión con «recordar dispositivo». | api |
| `MELORA_REFRESH_TTL_SESSION_HOURS` | `24` | >= 1 | Vida de la sesión sin recordar el dispositivo. | api |
| `MELORA_SESSION_ABSOLUTE_MAX_DAYS` | `180` | >= 1 | Tope absoluto de una sesión aunque se renueve. | api |
| `MELORA_PASSWORD_ARGON2_MEMORY_KIB` | `65536` | >= 19456 | Memoria del hash de contraseñas, en KiB. Por debajo del mínimo no arranca. | api |
| `MELORA_PASSWORD_ARGON2_TIME_COST` | `3` | >= 2 | Pasadas del hash. | api |
| `MELORA_PASSWORD_ARGON2_PARALLELISM` | `1` | >= 1 | Paralelismo del hash. | api |
| `MELORA_PASSWORD_HASH_MAX_CONCURRENCY` | `2` | >= 1 | Hashes simultáneos. | api |
| `MELORA_MAX_REQUEST_BODY_BYTES` | `65536` | >= 1 | Tamaño máximo del cuerpo de una petición. | api |
| `MELORA_REALTIME_ENABLED` | `true` | true/false | Canal de eventos en tiempo real. | api |
| `MELORA_RESTORE_WATCH_ENABLED` | `true` | true/false | Vigilancia de una restauración en curso. | api |
| `MELORA_METRICS_PORT` | vacío | 1-65535 | Ver el apartado 14. | api |
| `MELORA_TRUSTED_PROXIES` | vacío | CIDR separados por comas | Ver el apartado 5. | api |

### Límites por usuario y por día

| Variable | Defecto | Rango | Efecto | Lee |
|---|---|---|---|---|
| `MELORA_MAX_ACTIVE_REQUESTS_PER_USER` | vacío (sin límite) | >= 1 | Descargas pedidas y aún sin terminar por usuario. | api, worker |
| `MELORA_SEARCH_RESULT_DAILY_CAP` | `100` | >= 1 | Descargas diarias por usuario desde resultados externos. | api |
| `MELORA_ALBUM_IMPORT_DAILY_CAP` | `20` | >= 1 | Álbumes externos guardados al día por usuario. | api |
| `MELORA_RADIO_ON_DEMAND_DAILY_MAX` | `20` | >= 1 | Radios a petición por día. | api |
| `MELORA_ALBUM_REFRESH_MAX_AGE_DAYS` | `30` | >= 1 | Antigüedad a partir de la cual se refresca un álbum. | api |
| `MELORA_ALBUM_REFRESH_HOURLY_BUDGET` | `30` | >= 0 | Refrescos de álbum por hora. | api |
| `MELORA_EXTERNAL_SEARCH_RATE_LIMIT_PER_MINUTE` | `60` | >= 1 | Búsquedas externas por minuto y usuario. | api |
| `MELORA_EXTERNAL_SEARCH_RESULTS_PER_TYPE` | `10` | >= 1 | Resultados por tipo en la búsqueda externa. | api |
| `MELORA_LISTEN_RATE_LIMIT_PER_MINUTE` | `30` | 1-600 | Escuchas registradas por minuto y usuario. | api |
| `MELORA_LISTEN_FUTURE_MARGIN_SECONDS` | `300` | 0-3600 | Margen hacia el futuro de la hora de una escucha. | api |
| `MELORA_LISTEN_MAX_AGE_DAYS` | `30` | 14-365 | Antigüedad máxima de una escucha aceptada. | api |
| `MELORA_LIBRARY_WRITE_RATE_LIMIT_PER_MINUTE` | `120` | 1-6000 | Escrituras de biblioteca por minuto. | api |
| `MELORA_TRACK_ROWS_LOOKUP_RATE_LIMIT_PER_MINUTE` | `60` | 1-6000 | Consultas de filas de pistas por minuto. | api |
| `MELORA_PLAYLIST_WRITE_RATE_LIMIT_PER_MINUTE` | `120` | 1-6000 | Escrituras de playlists por minuto. | api |
| `MELORA_PLAYLIST_ITEMS_MAX` | `10000` | 1-20000 | Pistas por playlist. | api |
| `MELORA_PLAYLISTS_PER_USER_MAX` | `1000` | 1-100000 | Playlists por usuario. | api |
| `MELORA_INVITATION_MAX_FAILED_ATTEMPTS` | `10` | 1-1000 | Intentos fallidos con una invitación antes de bloquearla. | api |
| `MELORA_CREDENTIAL_RESET_TTL_HOURS` | `24` | 1-720 | Vida de un enlace de restablecimiento. | api |
| `MELORA_CREDENTIAL_RESET_MAX_FAILED_ATTEMPTS` | `10` | 1-1000 | Intentos fallidos con un restablecimiento. | api |

### Descargas, worker y coincidencias

| Variable | Defecto | Rango | Efecto | Lee |
|---|---|---|---|---|
| `MELORA_WORKER_SLOTS` | `4` (imagen) | >= 1 | Descargas simultáneas. | worker |
| `MELORA_WORKER_LEASE_TTL_SECONDS` | `120` | >= 1 | Vida del arrendamiento de una descarga sin renovar. | worker |
| `MELORA_WORKER_LEASE_HEARTBEAT_INTERVAL_SECONDS` | `30` | >= 1 | Cada cuánto se renueva el arrendamiento. | worker |
| `MELORA_WORKER_JOB_POLL_INTERVAL_SECONDS` | `5` | >= 0 | Cada cuánto busca trabajo nuevo. | worker |
| `MELORA_WORKER_MAX_ATTEMPTS` | `5` | >= 1 | Intentos por descarga. | worker |
| `MELORA_WORKER_MAX_LEASE_RECOVERIES` | `3` | >= 0 | Veces que se recupera una descarga que perdió su arrendamiento. | worker |
| `MELORA_WORKER_PROGRESS_MIN_INTERVAL_SECONDS` | `0.5` | >= 0 | Frecuencia mínima de actualización del progreso. | worker |
| `MELORA_WORKER_PROGRESS_MIN_PERCENT_STEP` | `1` | >= 0 | Salto mínimo de porcentaje entre actualizaciones. | worker |
| `MELORA_WORKER_ACQUIRE_TIMEOUT_SECONDS` | `600` | >= 1 | Tiempo máximo de una descarga. | worker |
| `MELORA_WORKER_BACKOFF_BASE_SECONDS` | `30` | >= 0 | Espera base entre reintentos. | worker |
| `MELORA_WORKER_BACKOFF_CAP_SECONDS` | `1800` | >= 0 | Tope de esa espera. | worker |
| `MELORA_WORKER_BACKOFF_JITTER_FRACTION` | `0.2` | >= 0 | Fracción aleatoria añadida a la espera. | worker |
| `MELORA_BULK_DRAIN_ENABLED` | `true` | true/false | Drenaje de peticiones masivas. | api |
| `MELORA_BULK_DRAIN_INTERVAL_SECONDS` | `5` | >= 1 | Cada cuánto se ejecuta. | api |
| `MELORA_BULK_DRAIN_BATCH` | `10` | >= 1 | Elementos por pasada. | api |
| `MELORA_BULK_DRAIN_PROVIDER_MIN_INTERVAL_SECONDS` | `6` | >= 0 | Separación mínima entre llamadas al proveedor. | api |
| `MELORA_BULK_DRAIN_PROVIDER_CALL_TIMEOUT_SECONDS` | `15` | >= 1 | Plazo de cada llamada al proveedor. | api |
| `MELORA_BULK_DRAIN_PURGE_AFTER_DAYS` | `30` | >= 1 | Días que se conserva lo ya terminado. | api |
| `MELORA_MATCHING_DURATION_EXACT_SECONDS` | `3` | >= 0 | Diferencia de duración que cuenta como exacta. | api, worker |
| `MELORA_MATCHING_DURATION_TOLERATED_SECONDS` | `15` | >= 0 | Diferencia de duración tolerada. | api, worker |
| `MELORA_MATCHING_DURATION_SAME_TAG_SECONDS` | `60` | >= 0 | Tolerancia con la misma etiqueta de versión. Los tres umbrales de duración deben cumplir exacta <= tolerada <= misma etiqueta, o no arranca. | api, worker |
| `MELORA_MATCHING_BAND_HIGH_MIN` | `80` | >= 50 | Puntuación mínima de confianza alta. | api, worker |
| `MELORA_MATCHING_BAND_MEDIUM_MIN` | `55` | >= 1 y menor que la alta | Puntuación mínima de confianza media. | api, worker |
| `MELORA_MATCHING_RUNNER_UP_MARGIN` | `5` | >= 1 | Ventaja mínima sobre el segundo candidato. | api, worker |
| `MELORA_MATCHING_KEEP_CANDIDATES` | `5` | >= 1 | Candidatos que se conservan. | api, worker |
| `MELORA_MATCHING_SEARCH_LIMIT_PRIMARY` | `10` | >= 1 | Resultados de la búsqueda principal. | api, worker |
| `MELORA_MATCHING_SEARCH_LIMIT_FALLBACK` | `20` | >= 1 | Resultados de la búsqueda de reserva. | api, worker |
| `MELORA_MATCHING_SEARCH_LIMIT_ALBUMS` | `20` | >= 1 | Resultados al buscar álbumes. | api, worker |
| `MELORA_MATCHING_VERIFY_ALBUM_RESCUE` | `true` | true/false | Verifica el rescate por álbum. | api, worker |
| `MELORA_MATCHING_BASELINE_MODE` | `false` | true/false | Modo de diagnóstico que asocia todo sin bandas de confianza. No lo actives en uso normal. | api, worker |
| `MELORA_MATCHING_SCORE_WEIGHTS` | vacío | objeto JSON con pesos conocidos | Sustituye pesos de la puntuación; una clave desconocida impide arrancar. | api, worker |
| `MELORA_ARTWORK_ROOT` | `/data/artwork` | ruta absoluta | Carpeta de carátulas. También la lee `restore`, que no la recibe en el compose: no la cambies (o habría que ponerla igual en `api` y en `restore`). | api |
| `MELORA_ARTWORK_STORAGE_BUDGET_BYTES` | 10 GiB | >= 1 | Presupuesto de disco de las carátulas. | api |
| `MELORA_ARTWORK_MIN_FREE_BYTES` | 1 GiB | >= 0 | Espacio libre mínimo para seguir guardando carátulas. | api |
| `MELORA_ARTWORK_DEV_FETCH_DELAY_MS` | `0` | >= 0 | Retraso artificial para desarrollo; déjalo en 0. | api |

### Importar de Spotify

| Variable | Defecto | Rango | Efecto | Lee |
|---|---|---|---|---|
| `MELORA_SPOTIFY_IMPORT_PREVIEW_RATE_LIMIT_PER_MINUTE` | `20` | 1-600 | Vistas previas por minuto y usuario; el mismo cupo lo comparten las rutas `/album` y `/track` de Spotify. | api |
| `MELORA_SPOTIFY_IMPORT_MAX_READING` | `1` | 1-20 | Importaciones leyéndose a la vez por usuario. | api |
| `MELORA_SPOTIFY_IMPORT_MAX_UNFINISHED` | `5` | 1-50 | Importaciones sin terminar por usuario. | api |
| `MELORA_SPOTIFY_IMPORT_RUNNER_ENABLED` | `true` | true/false | Proceso que ejecuta las importaciones. | api |
| `MELORA_SPOTIFY_IMPORT_RESOLVE_MIN_INTERVAL_SECONDS` | `1` | 0-60 | Separación entre resoluciones. | api |
| `MELORA_SPOTIFY_IMPORT_RUNNER_BATCH` | `10` | 1-100 | Elementos por pasada. | api |
| `MELORA_SPOTIFY_IMPORT_READ_TIMEOUT_SECONDS` | `300` | 10-3600 | Plazo de lectura de una lista. | api |

### Last.fm

| Variable | Defecto | Rango | Efecto | Lee |
|---|---|---|---|---|
| `MELORA_SCROBBLE_ENQUEUE_WINDOW_DAYS` | `14` | 1-365 | Antigüedad máxima de una escucha que se envía a Last.fm. | api, worker |
| `MELORA_SCROBBLE_TERMINAL_RETENTION_DAYS` | `14` | 1-365 | Días que se conserva un envío ya terminado. Debe valer lo mismo en los dos servicios. | api, worker |
| `MELORA_SCROBBLE_MAX_ATTEMPTS` | `10` | 1-100 | Intentos de envío por escucha. | worker |
| `MELORA_SCROBBLE_BREAKER_BASE_SECONDS` | `60` | 1-3600 | Espera inicial del cortacircuitos tras fallos. | api, worker |
| `MELORA_SCROBBLE_BREAKER_MAX_SECONDS` | `3600` | 1-86400 | Tope de esa espera. | api, worker |
| `MELORA_SCROBBLE_WORKER_INTERVAL_SECONDS` | `1` | 1-60 | Separación entre peticiones del worker de envíos. | worker |
| `MELORA_NOW_PLAYING_MAX_THREADS` | `4` | 1-32 | Avisos «escuchando ahora» simultáneos. | api |
| `MELORA_SIGNAL_CALLS_PER_TURN` | `5` | 1-50 | Peticiones por turno al leer señales. | worker |
| `MELORA_SIGNAL_IDLE_SECONDS` | `5` | 1-600 | Pausa cuando un turno no hizo peticiones. | worker |
| `MELORA_LOVED_SYNC_RUNNER_ENABLED` | `true` | true/false | Sincronización de favoritos con Last.fm. | api |
| `MELORA_LASTFM_RATE_MAX` | `2.0` | >= 0.01 | Techo de peticiones por segundo. | api, worker |
| `MELORA_LASTFM_RATE_FLOOR` | `0.2` | >= 0.01 y <= techo | Suelo de ese ritmo. | api, worker |
| `MELORA_LASTFM_RATE_INCREASE` | `0.05` | >= 0 | Incremento tras un tramo sin errores. | api, worker |
| `MELORA_LASTFM_RATE_INCREASE_AFTER` | `300` | >= 1 | Peticiones sin error antes de subir el ritmo. | api, worker |
| `MELORA_LASTFM_RATE_DECREASE_FACTOR` | `0.5` | 0.01 a menos de 1 | Factor al bajar el ritmo tras un error. | api, worker |
| `MELORA_LASTFM_INTERACTIVE_SHARE` | `0.2` | 0.01 a menos de 1 | Parte del ritmo reservada a lo que el usuario espera. | api, worker |
| `MELORA_LASTFM_INTERACTIVE_CAPACITY` | `2.0` | >= 1 | Ráfaga de lo interactivo. | api, worker |
| `MELORA_LASTFM_BACKGROUND_CAPACITY` | `4.0` | >= 4 | Ráfaga de lo de fondo. | api, worker |

## 16. ZimaOS paso a paso

Medido en un ZimaOS real: el compose de la raíz se importa tal cual desde la interfaz de apps (instalación
personalizada, importar), las variables y las rutas se editan en el formulario de la app y editar y guardar funciona.
El compose lleva al principio un bloque `x-casaos` con los datos que la tienda muestra. Los nombres exactos de menús y
botones cambian entre versiones: donde dependa de la interfaz lo dice el texto (compruébalo en tu versión de ZimaOS).

1. **Importa el compose.** Instala una app personalizada a partir del `docker-compose.yml` de la raíz del
   repositorio (el enlace fijo a la versión está en las notas de la release). Debe conservar todo el fichero,
   incluidos los servicios `postgres`, `api` y `worker`, la red `melora-net` y los volúmenes.
2. **Rellena el Owner antes del primer arranque.** En el formulario de la app, define `MELORA_OWNER_USERNAME`,
   `MELORA_OWNER_EMAIL` y `MELORA_OWNER_PASSWORD` (apartado 6) con valores reales. Sin ellas `api` no arranca la
   primera vez.
3. **Pon la dirección pública.** `MELORA_PUBLIC_URL` con el formato `http://<IP-del-NAS>:8000` (o `https://...` si
   publicas con proxy). Se aceptan comillas y se quita la barra final, y puede llevar una ruta si el proxy cuelga
   Melora de un subdirectorio; no puede llevar usuario, parámetros, `?`, `#` ni `@` (apartado 17 si se rechaza).
   **No expongas ese puerto a Internet** (acceso remoto de ZimaOS o reenvío de puertos del router) sin `https`: con
   `http` viajan sin cifrar las contraseñas y los tokens de sesión.
4. **Las carpetas.** Las pistas van en `/DATA/AppData/melora/media` y las copias en `/DATA/AppData/melora/backups`;
   no hace falta crearlas, y se ven en la aplicación Archivos de ZimaOS. Si quieres otra ruta (por ejemplo un disco
   externo para las copias), cámbiala en el formulario de la app en `api` y `restore` (copias) o en `api`, `worker` y
   `restore` (pistas). Si ZimaOS no ofrece la ruta en el formulario, edita el compose de la app (compruébalo en tu
   versión de ZimaOS).
5. **`PUID` y `PGID`.** Por defecto `1000`, y no suele hacer falta tocarlos: una carpeta nueva la crea Docker como
   root y Melora se adjudica sola su raíz vacía (apartado 12). Sólo si una carpeta ya existía con contenido y es de otro
   usuario, el contenedor no la cambia: con las pistas el `worker` se niega a arrancar («No se puede leer ...» o «No
   se puede escribir en ...», apartado 17); con las copias `api` arranca, deja el aviso en su log y en la pantalla de
   copias de Administración, y las copias fallan. Con acceso por SSH, `id -u <usuario>` e `id -g <usuario>` dan los
   valores; también se ven con `ls -ln <carpeta>`. Si el propietario o el grupo de la carpeta es 0 (root) y tiene
   contenido, `PUID`/`PGID` 0 no se admiten: usa `chown` sobre la carpeta (apartado 17).
6. **Primer arranque.** Arranca la app y mira el registro de `api`. La primera creación de la base tarda alrededor
   de un minuto. La primera vez `api` genera la clave maestra y lo avisa. Si el arranque falla, el registro dice por
   qué: busca el texto en el apartado 17.
7. **Copia la clave maestra.** Guarda `/keyring/secret.key` (volumen `keyring`) fuera del NAS (apartado 7): las copias
   no la incluyen y sin ella no se pueden descifrar los secretos guardados. La copia debe quedar protegida: cifrada
   o en un sitio de acceso restringido.
8. **Quita la contraseña del Owner de la configuración.** Tras el primer arranque con éxito, vacía
   `MELORA_OWNER_PASSWORD` en la configuración de la app y recréala: ZimaOS la guarda en su compose y quedaría ahí a
   la vista. Alternativa desde el principio: usar `MELORA_OWNER_PASSWORD_FILE` (apartado 6). Si la contraseña
   estuvo a la vista (ZimaOS puede conservar copias anteriores de la configuración), cámbiala desde la app tras el
   primer acceso.
9. **Entra desde la app** con la cuenta Owner del paso 2 e invita al resto de usuarios.
10. **Actualizar.** Cambia la etiqueta de las imágenes en el compose de la app (en `postgres`, `api` y `worker`) y
   recrea la app desde la interfaz (compruébalo en tu versión de ZimaOS), o con `docker compose pull` y
   `docker compose up -d` por SSH. Si cambias variables, recrea la app: reiniciar no las relee. Los pasos de
   actualización completos están en «Actualizar» en `README.md`.

**Aviso de red.** `x-casaos` declara `port_map: "8000"` y ZimaOS puede publicar ese puerto en todas las interfaces.
Si pones un proxy inverso delante, revisa el apartado 5: el puerto de `api` no debe ser alcanzable sin pasar por él, y
`MELORA_TRUSTED_PROXIES` lleva la IP exacta del proxy, nunca la subred de `melora-net`. La base de datos no tiene
puerto publicado y sólo se alcanza desde `melora-net`.

## 17. Solución de problemas por mensaje

Cada entrada es: lo que ves en el registro (`docker compose logs api`, o `worker`), por qué pasa y cómo se arregla. Lo
que aparece entre `<...>` varía en cada caso. Si hay varias variables mal, el registro empieza con
`Configuración inválida (N errores):` y lista una por línea: arregla todas antes de reiniciar.

### Carpeta de pistas o de copias sin permiso

- `No se puede leer /data/media (<motivo>). La carpeta: propietario <uid>:<gid>, modo <modo>. Usuario efectivo del proceso: <uid>:<gid>. Opción 1, en el compose: PUID=<uid> PGID=<gid>. Opción 2, en el anfitrión: chown <uid>:<gid> <carpeta del anfitrión montada en /data/media>`
  (`api`), o `No se puede escribir en /data/media ...` (`worker`); para `/backups` el texto de `api` dice
  `/backups`.
  - Causa: la carpeta del anfitrión pertenece a otro usuario que el del proceso. Ninguno de los dos contenedores
    cambia el propietario de una carpeta del anfitrión.
  - Arreglo: la «Opción 1» (poner `PUID` y `PGID` con los números que da el propio mensaje) o la «Opción 2»
    (`chown`). Aplica una de las dos y recrea los servicios. Si el propietario o el grupo de la carpeta es 0
    (root; lo habitual en un NAS o cuando Docker creó la ruta), el mensaje sólo ofrece `Arreglo, en el anfitrión: chown <uid>:<gid> ...`, porque
    `PUID`/`PGID` 0 no se admiten. Para `/backups` el aviso no impide arrancar `api`: queda en su log y en la
    pantalla de copias de Administración, y las copias fallarán. El aviso no desaparece hasta reiniciar `api`
    después de arreglar la carpeta.
- `No se puede leer /data/media (<motivo>). La carpeta: no existe. ... Crea la carpeta del anfitrión montada en /data/media ...`
  - Causa: la ruta de pistas o de copias del compose apunta a una carpeta que no existe. Ojo: con la sintaxis
    corta de `volumes:` Docker crea la ruta que falta en el anfitrión, como root, y Melora se adjudica sola esa raíz
    si está vacía (apartado 12), así que lo normal es no ver ninguno de los dos mensajes. Lo verás con una ruta cuyo
    padre no se pueda crear, o con una carpeta de otro dueño y con contenido (mensaje de propietario de arriba).
  - Arreglo: corrige la ruta, o crea la carpeta y dale dueño con `chown` como en la entrada anterior.
- `No se puede escribir en /data/media ...` al restaurar: `restore` imprime el mismo texto seguido de
  `No se ha hecho nada.` Se arregla igual.

### PUID o PGID inválido

- `melora-entrypoint: PUID debe ser un entero entre 1 y 2147483647, y es '<valor>'` (igual con `PGID`).
  - Causa: cero, ceros a la izquierda (`01`), signo o letras, o un número mayor que 2147483647. (Un valor vacío no
    da este error: se sustituye por el otro id o por el defecto.)
  - Arreglo: un número entero positivo sin ceros a la izquierda. `0` (root) no se admite.
- `melora-entrypoint: no se puede asignar <carpeta> a <uid>:<gid>; arranca el contenedor con user: "<uid>:<gid>" en el compose y deja la carpeta con ese propietario`
  (o `no se puede preparar <carpeta> para <uid>:<gid>; ...`, o `no se puede ajustar el usuario melora a <uid>:<gid>; ...`).
  - Causa: el entorno no permite reasignar el propietario de una carpeta de datos.
  - Arreglo: lo que dice el mensaje: arrancar con `user: "<uid>:<gid>"` y dejar la carpeta con ese propietario.

### `MELORA_PUBLIC_URL` inválida

- `MELORA_PUBLIC_URL no es válida (<motivo>); recibido <<valor>>; esperaba algo como http://192.168.1.10:8000`
  - Motivos posibles: `el esquema debe ser http o https`, `falta el host`, `no se puede interpretar`,
    `el host no puede llevar `%``, `no puede llevar usuario ni contraseña`, `no puede llevar credenciales ni `@``,
    `no puede llevar parámetros, query ni fragmento`.
  - Arreglo: usa `http://<IP o nombre>:<puerto>` o `https://<nombre>`, sin usuario, parámetros, `?`, `#` ni `@`.
    Las comillas rodeando el valor se aceptan, la barra final se quita y se admite una ruta.
  - Si el valor lleva `@` o algo que podría ser una credencial, el mensaje no lo muestra entero (verás `<http://***>`).

### Marcador sin editar

- `<variable> parece un marcador sin editar (llegaron <N> caracteres); sustitúyelo por un valor real en el docker-compose.yml de la raíz.`
  - Causa: dejaste un valor tipo `<...>` sin sustituir. Se comprueba en casi todas las variables (también
    `MELORA_MUSICBRAINZ_CONTACT`); la contraseña del Owner no.
  - Arreglo: pon un valor real. El mensaje no muestra el valor.

### Variable obligatoria o Owner que falta

- `No se pudo completar el arranque: No existe ningún Owner activo y faltan variables de arranque obligatorias: <variables> (o su variante `_FILE`). ...`
  - Causa: primer arranque sin `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL` o `MELORA_OWNER_PASSWORD`.
  - Arreglo: define las que nombra el mensaje (apartado 6) y recrea `api`.
- `<variable> y <variable>_FILE están definidas a la vez. Usa solo una de las dos vías para este valor.`
  - Causa: la variable y su variante `_FILE` a la vez.
  - Arreglo: deja sólo una.
- `Falta la variable de entorno obligatoria <variable>`
  - Arreglo: defínela (apartado 1).
- `MELORA_OWNER_PASSWORD no cumple la política mínima: ...` y `<MELORA_OWNER_USERNAME|EMAIL> ...`: la contraseña, el
  usuario o el correo del Owner no son válidos; el texto que sigue dice por qué.

### Last.fm con una sola clave

- `Last.fm: MELORA_LASTFM_SHARED_SECRET está definida pero falta MELORA_LASTFM_API_KEY; define las dos o ninguna`
  (y la inversa: `Last.fm: MELORA_LASTFM_API_KEY está definida pero falta MELORA_LASTFM_SHARED_SECRET; ...`).
  - Arreglo: define las dos o deja las dos vacías (apartado 10).

### Token de ListenBrainz mal formado

- `MELORA_LISTENBRAINZ_TOKEN no tiene la forma de un token de ListenBrainz (un UUID de 36 caracteres)`: el valor no
  es un UUID (el mensaje no lo repite).
  - Arreglo: copia el token entero desde tu perfil de ListenBrainz, sin espacios ni comillas, o déjalo vacío.

### Otras variables inválidas

- `<variable> no es un entero válido (llegaron <N> caracteres).`, `<variable> no es un número válido (llegaron <N> caracteres).`
  y `<variable>=<valor> está por debajo del mínimo permitido (<mínimo>).`: corrige el valor (apartado 15 da los rangos).
- `MELORA_LOG_LEVEL no es un nivel de log válido (llegaron <N> caracteres); valores admitidos: ...` (apartado 13).
- `MELORA_TRUSTED_PROXIES: '<valor>' no es una IP ni un CIDR válido (lista separada por comas, p. ej. 172.18.0.0/16,::1).`
  o `... es más amplia que /<prefijo>: confiaría en cualquier origen ...`: pon sólo la IP real del proxy (apartado 5).
- `MELORA_METRICS_PORT=<valor> no es un puerto TCP válido (1-65535).` o
  `MELORA_METRICS_PORT=<valor> coincide con el puerto de la API: las métricas van en un puerto aparte.`: elige otro
  puerto, o vacía la variable para apagar las métricas (apartado 14).

### Código de salida 5: credencial rechazada o base inexistente

- `PostgreSQL rechazó la conexión: PostgreSQL rechazó la autenticación al conectar con <el rol «<rol>» | alguno de los roles ...>: revisa el usuario (<variable>) y su contraseña (<variable>). Reintentar no lo arregla.`
  - Causa: PostgreSQL no acepta el rol o su contraseña (el mismo error sale si el rol no existe). En cada arranque
    con `pgdata` existente, `postgres` regenera las contraseñas que falten y realinea los roles con ellas, así que
    con este compose un código 5 suele significar que `postgres` no se ha reiniciado desde que cambiaron los
    volúmenes `dbsecret-<rol>`, o que el compose se ha modificado (por ejemplo, pasando una
    `MELORA_DB_*_PASSWORD` a un servicio y no a otro; el compose publicado no las pasa, apartado 8).
  - Arreglo: `docker compose up -d` de todo el stack, para que `postgres` arranque y realinee. Si modificaste el
    compose, deshaz el cambio de credenciales. No borres `pgdata` a ciegas: borra la base.
- `PostgreSQL rechazó la conexión: PostgreSQL no autoriza conectar con <el rol ...> desde este equipo (falta una entrada en pg_hba.conf o el rol no tiene permiso LOGIN). Reintentar no lo arregla.`
- `PostgreSQL rechazó la conexión: La base de datos «<nombre>» no existe en PostgreSQL. Revisa la variable MELORA_DB_NAME; reintentar no lo arregla.`
  - Arreglo: deja `MELORA_DB_NAME` como en el compose, o pon el nombre de una base que exista.
- En los tres casos el proceso termina con el código **5** y no reintenta.

### Base inalcanzable

- `PostgreSQL no está disponible: <motivo>` (código de salida 1).
  - Causa: PostgreSQL aún arranca, está parado o no se alcanza. Es normal durante unos segundos al arrancar todo a la vez.
  - Arreglo: espera; si persiste, mira el registro de `postgres` y comprueba que `MELORA_DB_HOST` y `MELORA_DB_PORT` no
    se han cambiado (apartado 8).
- `No se pudieron aplicar las migraciones: <motivo>`: la base responde pero una migración falló; el motivo lo dice.

### Contraseñas internas que no coinciden o faltan

- `Este proceso no recibió la contraseña del rol '<rol>' (<variable>). ...`
  - Causa: el servicio no tiene montado el volumen `dbsecret-<rol>` ni la variable correspondiente.
  - Arreglo: restaura el compose publicado sin recortarlo; cada servicio monta sólo los volúmenes de sus roles
    (apartado 8).
- `No se pudo leer la contrasena del rol <rol> (<variable>_FILE=<ruta>).` y
  `El fichero de contrasena del rol <rol> esta vacio (<variable>_FILE=<ruta>).`
  - Causa: el fichero de contraseña no existe, no se puede leer o está vacío.
  - Arreglo: comprueba que el volumen `dbsecret-<rol>` está montado y que `postgres` ya arrancó y escribió su fichero.
- `error: <ruta> no existe o está vacío y <carpeta> no es escribible` (registro de `postgres`, y sale con código 1): el
  volumen de contraseñas no es escribible; revisa que no lo hayas montado en sólo lectura en `postgres`.
- `error: el socket local de PostgreSQL no admite al superusuario '<usuario>' sin contraseña.` (registro de `postgres`):
  `pg_hba.conf` no permite `trust` o `peer` por socket local (sólo por socket local, nunca `host ... trust`), o ese rol no existe en el clúster (revisa
  `POSTGRES_USER`). Sin eso no se pueden alinear las contraseñas con sus ficheros.

### Clave maestra

- `El fichero de clave <ruta> es legible por grupo u otros (modo <modo>). Se niega a arrancar: restrinja el acceso (`chmod 600`) y valore si la clave debe considerarse comprometida.`
  - Arreglo: `chmod 600 <fichero>`. Si otros usuarios pudieron leerlo, considera la clave comprometida.
- `El fichero de clave <ruta> pertenece a otro usuario (uid <uid>, el proceso corre como <uid>). Se niega a arrancar: ...`
  - Arreglo: que el fichero sea del usuario con el que corre el proceso (`chown <PUID>:<PGID> <fichero>`; el grupo
    no se comprueba) con modo `0600` o `0400`.
- `MELORA_SECRET_KEY_FILE apunta a <ruta>, que no existe, y MELORA_SECRET_KEY también está definida. Deje solo una de las dos.`
- `<ruta> es un directorio, no un fichero de clave. Si es un montaje de Docker, el fichero del anfitrión no existía cuando se creó el contenedor.`
  - Arreglo: crea el fichero en el anfitrión, borra el directorio que Docker creó y recrea el contenedor.
- `No se pudo escribir la clave maestra en <ruta> (<motivo>). Monte un volumen escribible ahí, o defina MELORA_SECRET_KEY_FILE o MELORA_SECRET_KEY.`
- `La clave maestra de <origen> no es base64 válido ...` y `La clave maestra de <origen> mide <N> bytes; debe medir ...`: el
  contenido no es una clave de Melora. Restaura la copia original (apartado 7).
