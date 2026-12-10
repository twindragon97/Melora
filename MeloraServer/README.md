# MeloraServer

Backend autohospedado y multiusuario de Melora: API HTTP (`melora api`) y
worker (`melora worker`) como dos entrypoints de un mismo código
(ADR-0010). Este documento cubre el **núcleo técnico de M1**: no hay
todavía autenticación, usuarios, catálogo ni jobs — solo el esqueleto que
arranca, migra y responde `/healthz`.

## Qué es

- **API** (`melora api`): en el arranque, aplica migraciones de esquema
  como el rol `melora_owner` bajo un advisory lock, descarta esas
  credenciales y solo entonces empieza a servir HTTP como el rol
  `melora_app`. Si PostgreSQL no está disponible, termina con código
  distinto de cero y no abre el puerto.
- **Worker** (`melora worker`): comprueba que la versión de esquema de la
  base de datos coincide con la cabeza de Alembic del código instalado; si
  no coincide, falla con código distinto de cero. Si coincide, entra en un
  bucle de latido ocioso (en M1 no hay cola de jobs) y atiende el apagado
  ordenado por señal.

Framework web: FastAPI, confinado a `src/melora/interfaces/http/`
(ADR-0010 §1.4). El resto del código —configuración, capa de datos,
worker, entrypoints— es Python puro sin dependencia del framework.

## Estructura

```
src/melora/
  platform/      configuración, errores de dominio, logging (sin framework web)
  data/          SQLAlchemy asíncrono, advisory lock de migraciones, chequeo de esquema
  interfaces/http/  fábrica de FastAPI, capacidad por ruta y el router de /healthz
                     (única capa con FastAPI)
  worker/        bucle del worker (sin framework web)
  entrypoints/   CLI `melora api` / `melora worker` (única capa con Uvicorn)
  migrations/    Alembic (env.py asíncrono y versions/)
docker/
  postgres-init/ script idempotente que crea los roles y la base de datos
tests/
  architecture/  AT-1..AT-4 (AT-5 no aplica todavía, ver más abajo)
  integration/   contra una PostgreSQL real (ver "Pruebas")
```

## Cómo arrancar en desarrollo

Requiere un PostgreSQL 16+ alcanzable y cuatro roles ya creados
(`melora_owner`, `melora_app`, `melora_worker`, `melora_backup`) propietarios/usuarios de la
base de datos de desarrollo (ADR-0004 §7.1). Este proyecto no crea esos
roles ni las bases de datos: son responsabilidad del operador.

```sh
uv sync --group dev
# Crear un .env con las variables obligatorias de la tabla de abajo.
# No se distribuye ninguna plantilla .env.example en este repositorio.
uv run melora api      # aplica migraciones y sirve en 127.0.0.1:8000
uv run melora worker   # en otra terminal: comprueba el esquema y late
```

`GET /healthz` responde `200` sin cuerpo.

## Cómo arrancar con `docker compose`

**Probado desde M1** (esta nota decía "sin probar" hasta el 2026-09-28, y
era cierta cuando se escribió). El stack se levanta a diario en la máquina
del owner; lo que sigue sin probarse es un despliegue **de producción**, con
TLS delante y sin la superposición de desarrollo.

```sh
# En el mismo directorio que docker-compose.yml, crear un .env con al
# menos las variables obligatorias de la tabla de abajo (incluidas las de
# la fila "solo compose"). No se distribuye ninguna plantilla.
docker compose up --build
```

### Al cambiar de milestone: reconstruir **los dos** servicios

Cuando un milestone trae una migración, `api` la aplica al arrancar y el
esquema avanza. El `worker` comprueba la revisión al arrancar y **se niega a
funcionar contra un esquema que su código no conoce** (M1): si solo se
reconstruye `api`, el worker se queda reiniciándose en bucle con este
mensaje, que en Docker Desktop parece que "está pensando":

```
Esquema de base de datos desalineado: el código espera la revisión
'0004_sessions', la base de datos tiene '0005_permissions'.
```

No es un fallo: es la guarda haciendo su trabajo. El error es haber
reconstruido medio stack. Ocurrió el 2026-09-28 cerrando M5, por reconstruir
con `--build api` varias veces seguidas.

```sh
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build api worker
```

`docker-compose.yml` define tres servicios:

- `postgres` (`postgres:16-alpine`): al primer arranque con el volumen
  `pgdata` vacío, ejecuta `docker/postgres-init/01-init-roles.sh`, que crea
  los cuatro roles (`melora_owner`, `melora_app`, `melora_worker`,
  `melora_backup`) y la base
  de datos de la instancia si no existen ya (ADR-0004 §7.1). El script es
  idempotente: puede volver a ejecutarse a mano sin duplicar nada. También
  fija en `melora_worker` `statement_timeout = 30s` e
  `idle_in_transaction_session_timeout = 10s` (ADR-0028 §2.7). Un volumen
  ya creado no vuelve a ejecutar el script, pero el motor del worker
  (`create_worker_engine`) fija los mismos límites al conectar, así que no
  hace falta hacer nada. Si alguien conecta como `melora_worker` por otro
  camino (`psql`, una herramienta externa) y quiere los mismos límites, como
  superusuario: `ALTER ROLE melora_worker SET statement_timeout = '30s';` y
  `ALTER ROLE melora_worker SET idle_in_transaction_session_timeout = '10s';`
  (`melora_owner` no puede hacerlo: no es superusuario ni tiene CREATEROLE).
- `api`: construida desde el target `melora-api` del `Dockerfile` (sin
  ffmpeg, yt-dlp ni runtime de JavaScript, ADR-0010 §3.1). Espera a que
  `postgres` esté `healthy`, migra y sirve `/healthz` en el puerto
  publicado.
- `worker`: construida desde el target `melora-worker` (con ffmpeg y un
  runtime de JavaScript fijado, ADR-0010 §4.3). Espera a `postgres` y a que
  `api` esté `healthy`.
- `restore` (perfil `restore`, **no arranca con `docker compose up`**): misma
  imagen que `api`, con `media`, `artwork`, `instance` y `keyring` en
  escritura (`--key-file` instala ahí la clave aportada) y las copias
  (`/backups`) en solo lectura. Ver el apartado siguiente.

### Restaurar una copia de seguridad

Una restauración **sobrescribe la base de datos entera y los ficheros de
todos los usuarios**, y no se puede deshacer.

1. Para los servicios: `docker compose stop api worker`. `melora restore` se
   niega si ve conexiones abiertas de `melora_app` o `melora_worker`.
2. Sin `--yes` la orden no hace nada y sólo muestra qué copia iba a
   restaurar (directorio, `instance_id`, revisión de Alembic, fecha):
   `docker compose run --rm restore /backups/<copia>`.
3. Para ejecutarla: `docker compose run --rm restore /backups/<copia> --yes`.
4. Arranca de nuevo: `docker compose up -d api worker`.

Al terminar la orden deja puesto el marcador S1 (`restore-pending`) y la
instancia **no está lista**: la reconciliación ocurre **al arrancar `api`**, y
hasta que termine no debe usarse.

**En una máquina limpia, los cuatro roles tienen que existir antes de
restaurar.** El volcado concede privilegios **por nombre** (`melora_owner`,
`melora_app`, `melora_worker`, `melora_backup`), así que sobre un clúster
recién creado la restauración falla con `role "melora_app" does not exist`.
Los crea el script de inicialización, que `postgres` ejecuta la primera vez
que arranca con su volumen de datos vacío; si hiciera falta repetirlo a mano:

```
docker compose exec postgres bash /docker-entrypoint-initdb.d/01-init-roles.sh
```

Esto se encontró restaurando de verdad (ADR-0044, medición 40). El mismo
fallo demostró que la restauración va en **una sola transacción**: la base se
queda **como estaba**, no a medias.

## Variables de entorno

Todas con el prefijo `MELORA_`. Se leen del entorno del proceso y, si
existe, de un fichero `.env` en el directorio de trabajo o en alguno de sus
padres (el entorno del proceso siempre gana sobre `.env`). **`.env` nunca
se versiona.**

Los **nombres** de los cuatro roles se conocen siempre —no son secretos, y las
migraciones los necesitan para conceder permisos—, pero **cada proceso recibe
solo la contraseña del rol que le toca** (ADR-0004 §7.1): `api` usa
`melora_owner` para migrar y `melora_app` para servir; `worker` solo usa
`melora_worker`. Pedir un DSN de un rol sin contraseña es un error de
configuración explícito, no una conexión silenciosa con credenciales de más.
En desarrollo, un `.env` único con las tres contraseñas es cómodo y
suficiente; el reparto real lo hace `docker-compose.yml`.

Esto describe el entorno de **desarrollo** (`docker-compose.yml` de este directorio), que toma las contraseñas
del `.env`. El despliegue publicado (el `docker-compose.yml` de la raíz del repositorio, sin `.env`) **no usa**
ninguna `MELORA_DB_*_PASSWORD` ni la del superusuario: las genera el servicio `postgres` y se montan como ficheros
(ver `deploy/README.md`).

| Variable | Obligatoria | Descripción |
|---|---|---|
| `MELORA_DB_HOST` | No (defecto `postgres`) | Host de PostgreSQL |
| `MELORA_DB_PORT` | No (defecto `5432`) | Puerto de PostgreSQL |
| `MELORA_DB_NAME` | No (defecto `melora`) | Nombre de la base de datos de la instancia |
| `MELORA_DB_OWNER_USER` | No (defecto `melora_owner`) | Nombre del rol `melora_owner` (solo la fase de preparación de `api`, bajo advisory lock) |
| `MELORA_DB_OWNER_PASSWORD` | Solo en `api` | Contraseña del rol `melora_owner` |
| `MELORA_DB_APP_USER` | No (defecto `melora_app`) | Nombre del rol `melora_app` (`api` en servicio) |
| `MELORA_DB_APP_PASSWORD` | Solo en `api` | Contraseña del rol `melora_app` |
| `MELORA_DB_WORKER_USER` | No (defecto `melora_worker`) | Nombre del rol `melora_worker` |
| `MELORA_DB_WORKER_PASSWORD` | Solo en `worker` | Contraseña del rol `melora_worker` |
| `MELORA_DB_BACKUP_PASSWORD` | Solo en `api` (y `postgres`, para crear el rol) | Contraseña del rol `melora_backup`; nunca en `worker` |
| `MELORA_BACKUP_HOST_PATH` | No (vacía = volumen `backups` gestionado por Docker) | Ruta del anfitrión (p. ej. un disco externo) donde `api` deja las copias, montada como bind en `/backups`. Solo la lee `docker-compose.yml`; dentro del contenedor el destino es siempre `/backups` (ADR-0044 §3) |
| `MELORA_BACKUP_TIMEZONE` | No (por defecto `UTC`: la copia nocturna es a las 03:00 UTC) | Nombre de zona IANA (p. ej. `Europe/Madrid`) en que se interpreta la hora de la copia nocturna; solo afecta a la copia, no a los registros. Un valor mal escrito impide arrancar (D-395) |
| `MELORA_NIGHTLY_BACKUP_ENABLED` | No (el despliegue con `docker compose` la deja **encendida**; sin compose el codigo la deja apagada) | Activa la copia nocturna automatica de `api`. Ponerla a `false` desactiva solo la copia automatica; el boton de copia manual sigue funcionando. Acepta `true`/`false` (tambien `1`/`0`, `yes`/`no`, `on`/`off`); otro valor impide arrancar |
| `MELORA_TEST_DB_NAME` | No | Base de datos separada para la batería de pruebas (no la usa `melora api`/`melora worker`; la usan los tests) |
| `MELORA_API_HOST` | No (por defecto `127.0.0.1`) | Interfaz donde escucha Uvicorn |
| `MELORA_API_PORT` | No (por defecto `8000`) | Puerto donde escucha Uvicorn |
| `MELORA_LOG_LEVEL` | No (por defecto `INFO`) | Nivel de logging del proceso |
| `MELORA_ENVIRONMENT` | No (por defecto **`production`**) | Entorno declarado: `development` o `production`. **Cualquier otro valor —ausente, vacío, mal escrito, o `Development` con mayúscula— se trata como `production`**, y se registra un aviso. Solo con `development` existe `melora seed` (M6 §5.1) |
| `MELORA_MIGRATION_LOCK_TIMEOUT_MS` | No (por defecto `5000`) | `lock_timeout` al tomar el advisory lock de migraciones (clave 1, `docs/specifications/advisory-lock-keys.md`) |
| `MELORA_WORKER_HEARTBEAT_INTERVAL_SECONDS` | No (por defecto `15`) | Periodo del latido ocioso del worker |
| `MELORA_AUDIT_PURGE_INTERVAL_SECONDS` | No (por defecto `3600`) | Intervalo entre purgas de retención de la auditoría (ADR-0006 §13.5). Se comprueba en cada latido, así que el intervalo efectivo se redondea hacia arriba al múltiplo del latido |
| `MELORA_ACQUISITION_PREFERRED_SOURCE_FORMAT` | No (por defecto `aac`) | Qué stream se pide a la fuente de audio: `auto` (el mejor nativo), `opus` o `aac` (AAC-LC en M4A). ADR-0008 §4.4. Solo afecta a descargas futuras; no reescribe lo ya descargado. Un valor desconocido impide arrancar el worker |
| `MELORA_PUBLIC_URL` | No | Dirección con la que los clientes (y Last.fm) llegan a este servidor, p. ej. `https://music.example.com` o `http://192.168.1.10:8000`. **Si está, gana**: los enlaces de invitación se componen con ella y la página `/invite/{código}` la muestra. Si no está, el enlace usa la dirección que mandó la app de quien invita (validada de forma estricta, ADR-0039 §4) y la página muestra el `Host` de la petición. Sólo `http`/`https`, sin credenciales, consulta ni fragmento; un valor inválido impide arrancar (ADR-0033) |
| `MELORA_CREDENTIAL_RESET_TTL_HOURS` | No (por defecto `24`) | Horas de vida de un reset de credencial emitido por un admin (ADR-0039 §3). Entero de 1 a 720 |
| `MELORA_CREDENTIAL_RESET_MAX_FAILED_ATTEMPTS` | No (por defecto `10`) | Canjes fallidos (contraseña rechazada o intento perdido) con un mismo código de reset canjeable antes de que se revoque solo (ADR-0039 §3). Entero de 1 a 1000 |
| `MELORA_INVITATION_MAX_FAILED_ATTEMPTS` | No (por defecto `10`) | Registros fallidos (usuario repetido o contraseña rechazada) con un mismo código de invitación válido antes de que se revoque solo (ADR-0039 N2). Entero de 1 a 1000 |

**Todas las variables de la tabla anterior las pasa `docker-compose.yml` a su
servicio.** No siempre fue así, y el fallo es fácil de repetir: Compose lee
`.env` **solo para sustituir dentro de su propio fichero**, así que lo que el
proceso recibe es exactamente lo que diga su bloque `environment:`. Añadir un
ajuste al código y no a ese bloque lo deja documentado aquí y silenciosamente
inconfigurable.

Pasó con catorce a la vez, y lo destapó `MELORA_ENVIRONMENT` el 2026-09-30,
porque es el único cuyo no-paso deja una función entera inalcanzable (`melora
seed` no llegaba a registrarse). Lo vigila ahora **AT-9**
(`tests/architecture/test_settings_reach_the_container.py`).

Los ajustes opcionales se pasan como `${VAR:-}`: una plantilla no puede
expresar "esta variable no existe", así que una variable **vacía cuenta como
ausente** y el código aplica su propio valor por defecto. Duplicar los números
del código en el compose crearía dos fuentes de verdad que se desincronizan.

Solo para el `docker-compose.yml` de desarrollo (el publicado, en la raíz del repositorio, no las usa; no las lee `melora api`/`melora worker` directamente):

| Variable | Obligatoria | Descripción |
|---|---|---|
| `MELORA_DB_SUPERUSER_USER` | Sí (compose) | Usuario superusuario de la imagen oficial `postgres` que ejecuta `docker/postgres-init/01-init-roles.sh` |
| `MELORA_DB_SUPERUSER_PASSWORD` | Sí (compose) | Contraseña de ese superusuario |
| `MELORA_API_PUBLISHED_PORT` | No (por defecto `8000`) | Puerto del host que se publica hacia el contenedor `api` |
| `MELORA_ARTWORK_STORAGE_BUDGET_BYTES` | No (por defecto 10 GiB, `10737418240`) | Presupuesto de disco de las carátulas (ADR-0007 §8.4). Se comprueba antes de publicar un original; por encima, desalojo LRU de las temporales |
| `MELORA_ARTWORK_MIN_FREE_BYTES` | No (por defecto 1 GiB, `1073741824`) | Espacio libre mínimo del volumen de medios; por debajo no se publican originales y los derivados se sirven sin guardarse |
| `MELORA_ARTWORK_DEV_FETCH_DELAY_MS` | No (por defecto `0`) | Sólo con `MELORA_ENVIRONMENT=development`: retraso artificial antes de descargar cada portada, para ver el BlurHash y el brillo. Fuera de desarrollo se ignora con un aviso. Se recorta a lease − plazo de portada − 5 s |

Dos notas de las carátulas (M27):

- Las filas `artwork` y `artwork_source` no se borran nunca (D-246): al desalojar se borran los ficheros y
  se conserva el BlurHash. Ocupan del orden de 1 GB por millón de filas; en una instancia pequeña son
  decenas de miles al año.
- La imagen de `api` decodifica imágenes con Pillow: hay que reconstruirla con cada parche de seguridad de
  Pillow, libwebp, libjpeg o libpng (D-248, riesgo aceptado).

## Pruebas

```sh
.venv/Scripts/python.exe -m pytest tests -q
```

### Una base de pruebas, un proceso

`melora_ci` la comparten todas las pruebas de integración, y **dos ejecuciones
simultáneas producen fallos que parecen defectos del código**: unas truncan
tablas mientras otras leen, y la prueba de downgrade deja el esquema a medias
para quien pase por ahí a la vez.

Pasó el 2026-10-02 y costó un rato: 24 fallos, cada vez en pruebas distintas,
imposibles de reproducir por separado. No era el código — eran dos procesos
corriendo la batería a la vez. Antes de dar un fallo intermitente por bueno,
comprobar que nadie más está usando esa base.


- `tests/architecture/`: AT-1, AT-2, AT-3 (confinamiento de FastAPI por
  análisis estático de `ast`, sin importar el código bajo prueba) y AT-4
  (declaración de capacidad por ruta, ADR-0010 §1.5). **AT-5 no existe
  todavía**: exige "un caso de uso representativo por módulo sin cliente
  HTTP", y M1 no tiene ningún módulo de dominio (ADR-0003) que ejercitar —
  solo el núcleo técnico de arranque, migraciones y `/healthz`. Añadir AT-5
  ahora sería una prueba vacía o una que verifica código de infraestructura
  que ya cubren AT-1..AT-4. Se incorpora en el primer milestone que aporte
  un módulo de dominio real.
- `tests/integration/`: contra una PostgreSQL real. Usan
  `MELORA_TEST_DB_NAME` (leída de `.env`, nunca versionado) como base de
  pruebas; si esa variable no está definida o la base no responde, las
  pruebas que la necesitan se **omiten** con un motivo explícito en vez de
  fallar en falso. Cubren: migraciones idempotentes (aplicarlas dos veces
  dejando la misma revisión de Alembic y las mismas extensiones), `GET
  /healthz` sobre la app ASGI real, la fase de preparación de `api`
  fallando cerrada cuando la base es inalcanzable, y el worker negándose a
  arrancar si la cabeza de Alembic del código no coincide con la de la
  base.

## Qué falta (fuera del alcance de esta entrega)

Todo lo posterior a M1: autenticación, usuarios, bootstrap del Owner,
compuerta de restauración, catálogo y jobs — y, con ellos, los primeros
módulos de dominio que AT-5 necesita para dejar de estar pendiente. El
Dockerfile y `docker-compose.yml` de este repositorio están escritos pero
**sin probar** (ver la sección de arriba).
