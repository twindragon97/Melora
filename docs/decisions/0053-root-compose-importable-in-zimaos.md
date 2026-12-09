# ADR-0053: Compose de despliegue en la raíz, importable en ZimaOS sin editarlo

- Status: Proposed (borrador del system-architect, 2026-12-09, revisado el mismo día con la pieza 0a medida y las
  respuestas del owner a Q1-Q5; quedan abiertas P1-P3 al final)
- Date: 2026-12-09
- Relacionadas: ADR-0046 (repositorio público y pipeline de release), ADR-0048 (contraseñas internas generadas),
  ADR-0051 (PUID/PGID), ADR-0052 (restauración en una instancia nueva), D-425, D-426, D-451, D-452.
- Fuente de lo medido en ZimaOS: `docs/research/zimaos-compose-import.md`, sección «Medido en el ZimaOS del owner».

## Context

La release `v1.0.0-rc.3` adjunta `melora-docker-compose.yml` (copia de `MeloraServer/deploy/docker-compose.yml`,
695 líneas). El owner la importó en ZimaOS («importar compose») y falló tres veces seguidas. **Medido por el owner:**

1. `"${MELORA_API_PUBLISHED_PORT:-8000}:8000"` se convirtió en algo como `-8000>`: el importador **no resuelve
   `${VAR:-defecto}`**. El fichero tiene 37 variables interpoladas en 79 líneas.
2. Arreglado el puerto a mano: «Resuelva los marcadores de posición YAML antes de guardar: `<rol>`, `<ROL>`». El
   importador trata **cualquier `<palabra>`**, también en comentarios y en `configs.content`, como un hueco a rellenar.
3. Las imágenes piden `latest` por defecto, que no existe para una pre-release.

**D-426 (2026-12-03):** un compose propio se importó y arrancó, pero el formulario rechazó cualquier cambio con
`invalid user override: generated override does not reproduce submitted Compose`.

### Medido en el ZimaOS del owner (pieza 0a, 2026-12-09)

Cinco composes de prueba (no Melora), ver la fuente para el detalle:

- **El error de D-426 no se reproduce** con un compose literal de uno o dos servicios, ni con `x-casaos` por
  servicio, `:ro`, `cap_drop`/`cap_add`, `security_opt`, `healthcheck`, `depends_on: service_healthy` o un volumen con
  nombre. Cambiar variables y rutas **guarda y recrea**; `:ro` **se conserva**. (Su causa en D-426 sigue sin saberse;
  ese compose tenía anclas e interpolación, que aquí se eliminan.)
- **ZimaOS reescribe el compose al guardarlo:** añade `network_mode: bridge` a **cada servicio**, pasa `environment`
  a lista `CLAVE=valor`, quita `name:` del YAML visible, añade `hostname: ""` y `title.custom` a `x-casaos`.
- **`network_mode: bridge` se aplica de verdad:** en la red puente por defecto de Docker **no se resuelven los nombres
  de servicio** (`nc: bad address 'db'`), pero **`links: [db]` sí** da el nombre. Reproducido también en Docker Desktop
  con un override `network_mode: bridge`.
- **La base tarda ~50-60 s en crearse** en ese equipo. Con un healthcheck de 5 s × 10 sin `start_period`, los
  servicios con `depends_on: service_healthy` **no llegan a arrancar**.

### Lo que dice la tienda (pieza 0b, investigación web)

Ver `docs/research/zimaos-compose-import.md` §5. Resumen: la tienda usa valores literales (contraseñas de base
incluidas) y etiquetas fijas, sin `${}`; sólo `$AppID`, `$PUID`, `$PGID` y `$TZ` sin llaves, cuya resolución en el
importador de ZimaOS 1.7+ no tiene evidencia. `x-casaos` por servicio es *legacy* en la spec v2, pero el owner midió que
no rompe la edición. Ninguna app de la muestra usa volúmenes con nombre ni anclas; no se pudo buscar en todo el repo.

### Respuestas del owner

- **Q1:** no habrá `.env.example` en la raíz.
- **Q2:** `restore` en un fichero aparte (recomendación aplicada).
- **Q3:** en ZimaOS no hay nada instalado: **instalación limpia**.
- **Q4:** subida de etiqueta en un commit propio antes de cada tag, y primera llegada con el commit etiquetado
  (recomendación aplicada).
- **Q5:** pistas y copias en **carpetas `/DATA/AppData/melora/...` por defecto**.

## Options considered

1. **Mantener el compose actual y documentar los arreglos a mano.** Contradice «sin tocar nada»; descartada.
2. **Dos composes** (parametrizado para línea de órdenes y literal para ZimaOS). Dos verdades que divergen; descartada.
3. **Un único compose literal en la raíz, con `melora-postgres` como imagen propia, etiquetas fijas, `links` para
   conectar servicios y salud con `start_period` amplio.** Elegida.
4. **Fijar `network_mode: bridge` en el propio compose** para que fuera de ZimaOS se comporte igual. No elegida por
   ahora: ver D8 y P1.

## Decision

### D1. Un único compose en la raíz: `docker-compose.yml`

Reglas del fichero, que una prueba automática comprueba (D7):

- **Ningún `$`** en todo el fichero (ni `${}`, ni `$VAR`, ni `$$`). Todo valor es literal.
- **Ningún `<`** en todo el fichero, comentarios incluidos (cubre `<palabra>` y `<<:`).
- **Sin anclas ni alias YAML**, sin `configs:`, `secrets:`, `profiles:`, `extends:`, `include:`, `env_file:`,
  `build:`, ni etiquetas `!`.
- **Sin `networks:` ni `network_mode:`**, y **toda conexión entre servicios por un nombre que figure en `links:`**
  (D9). Así funciona igual en la red del proyecto (Docker normal) y en la red puente que impone ZimaOS.
- `name: melora`.
- Variables de entorno **literales y repetidas** en cada servicio que las usa.
- `x-casaos` de nivel superior como hoy (icono por URL, `main: api`, `port_map: "8000"` como cadena) y `x-casaos` por
  servicio con `envs`, `ports` y `volumes` descritos (medido: no rompe la edición). Los textos tampoco llevan `<` ni `$`.

Boceto normativo de la forma (el texto definitivo lo escribe la pieza 2):

```yaml
name: melora

x-casaos:
  architectures: [amd64]
  main: api
  index: /
  port_map: "8000"
  scheme: http
  category: Media
  icon: https://raw.githubusercontent.com/twindragon97/Melora/main/branding/melora-logo.png
  title: {en_us: Melora, es_es: Melora}
  # tagline y description como hoy

services:
  postgres:
    image: ghcr.io/twindragon97/melora-postgres:1.0.0-rc.4
    restart: unless-stopped
    security_opt: ["no-new-privileges:true"]
    cap_drop: [ALL]
    cap_add: [CHOWN, DAC_OVERRIDE, FOWNER, SETGID, SETUID]
    environment:
      MELORA_DB_NAME: melora
      MELORA_DB_OWNER_USER: melora_owner
      MELORA_DB_APP_USER: melora_app
      MELORA_DB_WORKER_USER: melora_worker
      POSTGRES_DB: postgres
      POSTGRES_USER: postgres
    volumes:
      - pgdata:/var/lib/postgresql/data
      - dbsecret-superuser:/run/melora/db/superuser
      - dbsecret-owner:/run/melora/db/owner
      - dbsecret-app:/run/melora/db/app
      - dbsecret-worker:/run/melora/db/worker
      - dbsecret-backup:/run/melora/db/backup
    healthcheck:
      test: ["CMD", "pg_isready", "-U", "postgres", "-d", "postgres"]
      interval: 5s
      timeout: 5s
      retries: 10
      start_period: 300s

  api:
    image: ghcr.io/twindragon97/melora-api:1.0.0-rc.4
    # restart, security_opt, cap_drop y cap_add como hoy
    links:
      - postgres
    depends_on:
      postgres:
        condition: service_healthy
    environment:
      MELORA_DB_HOST: postgres
      MELORA_DB_PORT: "5432"
      MELORA_DB_NAME: melora
      MELORA_DB_OWNER_USER: melora_owner
      MELORA_DB_APP_USER: melora_app
      MELORA_DB_WORKER_USER: melora_worker
      PUID: "1000"
      PGID: "1000"
      MELORA_OWNER_USERNAME: ""
      MELORA_OWNER_EMAIL: ""
      MELORA_OWNER_PASSWORD: ""
      MELORA_PUBLIC_URL: ""
      MELORA_LASTFM_API_KEY: ""
      MELORA_LASTFM_SHARED_SECRET: ""
      MELORA_TRUSTED_PROXIES: ""
      MELORA_NIGHTLY_BACKUP_ENABLED: "true"
      MELORA_BACKUP_TIMEZONE: ""
    ports:
      - "8000:8000"
    volumes:
      - /DATA/AppData/melora/media:/data/media:ro
      - artwork:/data/artwork
      - cache:/data/cache
      - instance:/data/instance
      - keyring:/keyring
      - /DATA/AppData/melora/backups:/backups
      - dbsecret-owner:/run/melora/db/owner:ro
      - dbsecret-app:/run/melora/db/app:ro
      - dbsecret-backup:/run/melora/db/backup:ro
    healthcheck:
      # misma orden que hoy
      interval: 10s
      timeout: 3s
      start_period: 180s
      retries: 5
    x-casaos:
      envs:
        - container: MELORA_OWNER_PASSWORD
          description: {en_us: "...", es_es: "..."}
      ports:
        - container: "8000"
          description: {en_us: "...", es_es: "..."}
      volumes:
        - container: /data/media
          description: {en_us: "...", es_es: "..."}

  worker:
    image: ghcr.io/twindragon97/melora-worker:1.0.0-rc.4
    links:
      - postgres
    depends_on:
      postgres:
        condition: service_healthy
      api:
        condition: service_healthy
    # entorno de base (con MELORA_DB_HOST: postgres), PUID/PGID, Last.fm, dirección pública y
    # MELORA_WORKER_SLOTS: "4", literales; montajes como hoy, con /DATA/AppData/melora/media:/data/media

volumes:
  pgdata:
  dbsecret-superuser:
  dbsecret-owner:
  dbsecret-app:
  dbsecret-worker:
  dbsecret-backup:
  artwork:
  cache:
  instance:
  keyring:
  toolchain:
```

Qué entra y qué sale respecto de hoy:

- **Entran literales** las variables que D-451 y D-452 mandan tener visibles (`PUID`, `PGID`, ajustes habituales)
  más las que el usuario debe o suele rellenar (Owner, dirección pública, Last.fm, puerto).
- **Salen** las variantes `_FILE` del Owner, `MELORA_SECRET_KEY`, `MELORA_SECRET_KEY_FILE` y
  `MELORA_DB_SUPERUSER_USER`; `PARAMETERS.md` explica cómo añadirlas como línea literal.
- **Pistas y copias** (Q5): carpetas del anfitrión `/DATA/AppData/melora/media` y `/DATA/AppData/melora/backups`
  por defecto, **ruta literal** (no `$AppID`: su resolución en el importador no está medida). Los volúmenes `media` y
  `backups` desaparecen de `volumes:`. El resto del estado (base, secretos, llavero, carátulas, caché, instancia,
  herramientas) sigue en volúmenes con nombre: el owner midió que se importan y editan, y así los permisos de
  `dbsecret-*` siguen siendo los de ADR-0048/0051.
- **`MELORA_DB_HOST: postgres` explícito** en todo servicio de Melora, aunque coincida con el valor por defecto del
  código (`DEFAULT_DB_HOST = "postgres"`, `MeloraServer/src/melora/platform/config.py:52`): así la prueba de D7 ve en el
  propio fichero el nombre que debe estar en `links`.

**Owner inicial vacío.** Con los tres valores vacíos `api` no arranca y lo dice en su registro (comportamiento
actual); `worker` espera a que `api` esté sana. Un valor literal por defecto crearía un Owner con contraseña conocida
y no es aceptable. Tras el primer arranque la variable deja de leerse; la guía recomienda vaciarla.

### D2. Imagen propia `ghcr.io/twindragon97/melora-postgres`

- `MeloraServer/docker/postgres/Dockerfile`, `FROM postgres:16-alpine`, contexto `MeloraServer/docker`; copia
  `postgres/melora-postgres-entrypoint.sh` a `/usr/local/bin/melora-postgres-entrypoint.sh` y
  `postgres-init/01-init-roles.sh` a `/docker-entrypoint-initdb.d/01-init-roles.sh`, ambos `0555`;
  `ENTRYPOINT ["bash", "/usr/local/bin/melora-postgres-entrypoint.sh"]`, `CMD ["postgres"]`.
- Los scripts no cambian y quedan en las mismas rutas que montaba `configs:`: comportamiento de ADR-0048 idéntico.
- El compose de desarrollo (`MeloraServer/docker-compose.yml`) **no se toca**.

### D3. Etiqueta fija de versión, y cómo se mantiene

- Las imágenes de Melora (en el compose y en `docker-compose.restore.yml`) llevan **la misma etiqueta literal**, la
  versión de la release sin la `v`. Nunca `latest`.
- **La subida de versión es un commit propio** antes del tag; ese commit es el que se etiqueta (Q4).
- **Puerta en el pipeline:** el job `meta` de `release.yml` (al que hay que añadir `checkout`) lee las etiquetas de
  los composes de la raíz y, con `publish == true`, falla si no coinciden con el tag; en ensayo, sólo exige que sean
  iguales entre sí.
- `release.yml` publica `melora-postgres` con la misma etiqueta (y `latest` sólo en estables).
- El README raíz enlaza el compose de `main`; las notas de cada release enlazan la copia fija del tag.
- **Primera llegada (Q4):** compose de la raíz, retirada del compose viejo y cambio del README llegan a `main` con el
  commit que se etiqueta, porque `melora-postgres` no existe en GHCR hasta ese tag.

### D4. `restore` en `docker-compose.restore.yml` (Q2)

Fichero de la raíz que sólo declara `restore` (misma imagen y montajes que hoy, `/backups` de sólo lectura con la
misma carpeta `/DATA/AppData/melora/backups`, `/data/media` escribible con la misma carpeta de pistas, `keyring`
escribible), con `links: [postgres]` y `depends_on: postgres: service_healthy`. Se usa con:

```
docker compose -p melora -f docker-compose.yml -f docker-compose.restore.yml run --rm restore /backups/NOMBRE_DE_LA_COPIA --yes
```

En ZimaOS exige SSH; la guía **no** recomienda editar el compose que ZimaOS guarda en `/var/lib/casaos/apps/...`
(no medido que no lo reescriba), sino usar copias de los dos ficheros de la raíz con las mismas rutas que se pusieron
en la interfaz y `-p` con el proyecto que ZimaOS creó. El prefijo de volúmenes que crea ZimaOS **sigue sin medirse**
(quita `name:` del YAML visible): lo anota el owner en la primera instalación.

### D5. Assets de la release: sólo los clientes

`gh release create` adjunta sólo APK, instalador de Windows y AppImage. Se retiran `melora-docker-compose.yml`,
`melora.env.example`, `melora-PARAMETERS.md`, `THIRD_PARTY_NOTICES.md` y `melora-logo.png` del job.
`MeloraServer/deploy/docker-compose.yml` y `MeloraServer/deploy/env.example` se retiran del árbol, **sin**
`.env.example` en la raíz (Q1). `PARAMETERS.md` y el README de despliegue se quedan en `MeloraServer/deploy/`.

### D6. Instalaciones existentes

**ZimaOS: instalación limpia (Q3)**, sin migración. Para alguien que hubiera desplegado una rc con el compose viejo
por línea de órdenes, la guía dice: mismo `name: melora` y mismos volúmenes con nombre para base, secretos y llavero
(se reutilizan; el envoltorio de postgres es el mismo y no regenera contraseñas); **pero las pistas y copias ahora son
carpetas `/DATA/...`**: hay que poner en su lugar la ruta que usaba (`MELORA_MEDIA_HOST_PATH`) o el volumen `media`
de antes, y trasladar a mano todo lo que fijara su `.env`, que deja de tener efecto. Con estado cifrado, un
`MELORA_SECRET_KEY` olvidado hace que `api` **no arranque** (`_handle_missing_key_file`,
`MeloraServer/src/melora/platform/keyring.py` l.417-428, leído): falla cerrado. No se escribe una e2e de migración
(pieza 7 retirada del plan; reactivable si aparece un usuario de rc).

### D7. Pruebas que impiden volver a romper la importación

Prueba de arquitectura sobre los dos composes de la raíz. Sobre el **texto bruto**: sin `$` ni `<`. Sobre el YAML:

- sin anclas ni alias (eventos del parser), sin `configs`, `secrets`, `profiles`, `extends`, `include`, `env_file`,
  `build`, `networks`, `network_mode`, ni etiquetas `!`;
- imágenes de Melora con etiqueta literal común distinta de `latest`; ninguna imagen con `latest`;
- variables comunes de `api` y `worker` con el mismo valor;
- **conexiones solo por `links`:** todo servicio que use una imagen de Melora declara `MELORA_DB_HOST` y su valor
  figura en su `links`; y, en general, ningún valor de `environment` de ningún servicio nombra a otro servicio (como
  valor entero o como host de una URL) sin que ese servicio esté en sus `links`. Toda entrada de `links` es un
  servicio existente;
- todo `depends_on` con `service_healthy` apunta a un servicio con healthcheck **con `start_period`**, y el de
  `postgres` es de al menos 180 s;
- las rutas de pistas y copias son las mismas en `api`, `worker` y `restore`;
- `name: melora` y el conjunto de volúmenes con nombre es exactamente el de la lista de la prueba.

Y una e2e: la pila de la raíz con un override que pone `network_mode: bridge` en todos los servicios (lo que hace
ZimaOS) arranca sana y el Owner entra. Es la prueba de que `links` basta.

**Límite:** garantizan que no vuelve lo ya medido, no que ZimaOS acepte el fichero; eso lo mide el owner en cada
release que cambie la forma.

### D8. Red puente compartida: exposición e impacto de seguridad (propuesta, no decisión)

**Qué cambia en ZimaOS.** Con la red del proyecto, sólo los contenedores de Melora se ven entre sí. Con
`network_mode: bridge`, Melora comparte la red `docker0` con **todos** los contenedores del equipo que también estén
en ella (en ZimaOS, toda app importada o de la tienda, porque se la añade a todas), y Docker permite por defecto el
tráfico entre ellos (`icc`). Cualquiera de esas apps alcanza por IP a `postgres:5432` y a `api:8000`.

**Impacto, por superficie:**

- **`api:8000`:** ya está publicada en el puerto 8000 del anfitrión para toda la LAN. Un contenedor vecino no gana
  nada que no tenga un equipo de la red. **Una excepción:** si el operador pone en `MELORA_TRUSTED_PROXIES` la subred
  del puente (p. ej. `172.17.0.0/16`) para un proxy inverso en otro contenedor, **cualquier** contenedor vecino puede
  falsificar su IP de cliente y saltarse los límites por IP (ADR-0049). Debe ponerse la IP exacta del proxy, y la IP
  de un contenedor en la red puente puede cambiar al recrearlo.
- **`postgres:5432`:** no se publica en el anfitrión, así que hoy sólo lo alcanzaban `api`, `worker` y `restore`. En
  la red puente lo alcanza cualquier contenedor vecino. Lo que lo protege: autenticación por contraseña en
  conexiones TCP (`pg_hba` de la imagen oficial con `POSTGRES_PASSWORD`, que el envoltorio pone siempre) y contraseñas
  de 256 bits generadas para los cinco roles, superusuario incluido (ADR-0048); adivinarlas no es viable. **Lo que
  queda:** (a) un fallo de PostgreSQL explotable **antes** de autenticar; (b) agotar `max_connections` abriendo
  conexiones sin autenticar, que deja a Melora sin base (denegación de servicio); (c) un contenedor vecino
  comprometido puede intentar fuerza bruta, sin éxito práctico, llenando el registro. **Inferido:** que la imagen
  oficial ponga `scram-sha-256` para conexiones de red cuando hay contraseña; la pieza 1 lo mide en la imagen.
- **Contraseñas en el entorno:** ningún cambio; la red no expone variables de entorno.

**Opciones:**

1. **Nada en el compose; aviso en la guía de ZimaOS** (exposición, `MELORA_TRUSTED_PROXIES` con IP exacta, no
   instalar apps de origen dudoso en el mismo equipo). Fuera de ZimaOS el compose conserva la red del proyecto.
2. **`network_mode: bridge` en el compose** para que Docker normal se comporte igual que ZimaOS. Empeora a quien no
   usa ZimaOS (comparte red con todos sus contenedores) y rompe las e2e que se unen a `PROYECTO_default`
   (`test_trusted_proxy.py`, `test_db_secrets.py`). Desaconsejada.
3. **Una red propia declarada en el compose** (`networks:`). No se sabe si ZimaOS la respeta o la sustituye por
   `bridge`; habría que medirlo antes. Si la respeta, recupera el aislamiento en ZimaOS.
4. **PostgreSQL sin TCP:** `api`, `worker` y `restore` conectan por un socket Unix en un volumen compartido y
   `postgres` escucha con `listen_addresses = ''`. Quita la exposición de la base en cualquier red y hace innecesario
   el `links` a `postgres`. Es un cambio de código y de configuración (host como ruta de socket, permisos del
   directorio del socket, healthcheck), merece su propio ADR.

**Propuesta:** opción 1 ahora (es la única que no depende de nada sin medir), medir la 3 en el ZimaOS del owner como
pieza aparte, y anotar la 4 en `docs/improvements.md` como endurecimiento posterior si la 3 no funciona. Lo decide el
owner (P1).

### D9. Quién habla con quién (leído en el código)

- `api` → `postgres` (TCP, `MELORA_DB_HOST`, por defecto `postgres`).
- `worker` → `postgres` (ídem).
- `restore` → `postgres` (ídem; monta sólo la contraseña del owner).
- **`worker` y `restore` no hablan con `api` por la red:** no hay ninguna variable de URL de la API en
  `platform/config.py`, y la coordinación entre `api` y `worker` va por PostgreSQL (`LISTEN`/`NOTIFY`:
  `realtime/listener.py` y los módulos `*_notify`). El `depends_on` de `worker` en `api` sólo ordena el arranque:
  `worker` comprueba al empezar que el esquema está migrado y se niega a operar si no (`worker/main.py`), y quien
  migra es `api`. Por tanto `links` sólo hace falta hacia `postgres`.
- `postgres` no conecta con nadie.

**`depends_on` revisados:** `api` → `postgres` sana; `worker` → `postgres` sana y `api` sana; `restore` → `postgres`
sana. Con `start_period: 300s` en `postgres` un `initdb` de 50-60 s ya no agota los reintentos (en `start_period` los
fallos no cuentan). El `start_period` de `api` sube de 60 s a 180 s: en el primer arranque migra y, con `PUID`
distinto, recorre volúmenes (ADR-0051 ya avisó de que 60 s podía quedarse corto). `start_interval` no se usa: exige
Docker Engine 25+ y la versión de ZimaOS no está anotada.

## Rationale

- El importador no es público: se reduce el fichero a lo medido que funciona (pieza 0a) y a una sola escritura de
  cada cosa.
- `links` es lo único medido que conecta en la red puente de ZimaOS, y en la red del proyecto es un alias inocuo: un
  único fichero sirve en los dos sitios.
- Mover los scripts a la imagen quita ~490 líneas, todos los `$$` y los `<rol>`.

## Consequences

### Positive

- Compose de ~160-190 líneas, legible, sin interpolación, válido en ZimaOS y en Docker normal.
- Una sola fuente de los scripts de PostgreSQL.
- Release más simple: tres assets.

### Negative / trade-offs

- Docker por línea de órdenes pierde el `.env`: se configura editando el compose.
- `links` es una opción heredada del formato de Compose (sigue en la especificación); si un día se retira, D9
  vuelve a abrirse.
- **Carpetas `/DATA` por defecto y permisos — riesgo bloqueante (P2):** si la carpeta no existe, Docker la crea en
  el anfitrión como `root:root 0755`. ADR-0051 prohíbe a propósito hacer `chown` de una carpeta del anfitrión, y su
  comprobación de arranque **hace fallar** a `api` (no puede escribir en `/backups`) y a `worker` (no puede escribir en
  `/data/media`) con `PUID=1000`. Es decir: una instalación limpia con los valores por defecto podría **no arrancar**.
  Qué dueño tiene una carpeta nueva bajo `/DATA/AppData` en ZimaOS **no está medido** (la prueba A del owner usó una,
  pero no registra el dueño ni si escribía con un usuario no root).
- En ZimaOS, Melora comparte red con todas las apps (D8).
- Una imagen más que construir y publicar.

## Validation / revisit trigger

- **Cierre:** el owner importa el compose definitivo en su ZimaOS con las imágenes publicadas, rellena el Owner,
  arranca sano, entra desde un cliente, descarga una pista (escritura en la carpeta de pistas) y lanza una copia
  (escritura en la de copias). Anota la versión de ZimaOS y el nombre de proyecto y prefijo de volúmenes creados.
- Si ZimaOS respeta una red propia (D8 opción 3), se reabre D1 para declararla.
- Si en ZimaOS aparece otra construcción que no se conserva al guardar, se añade a la prueba de D7.

## Preguntas abiertas

- **P1 (owner).** Red puente compartida: ¿opción 1 de D8 (aviso en la guía) más medir la 3, como se propone?
- **P2 (bloqueante, medir antes de la pieza 2).** ¿Arrancan `api` y `worker` con `/DATA/AppData/melora/...` creadas
  por Docker? Medir en Docker Desktop/Linux (casi seguro que no: `root:root`) y en ZimaOS (dueño real de una carpeta
  nueva bajo `/DATA/AppData`). Si no arrancan, opciones para el owner: (a) enmendar ADR-0051 para que el punto de
  entrada haga `chown` **sólo** de la raíz de un montaje que esté **vacío y sea de root** —la huella de una carpeta
  recién creada por Docker—, nunca recursivo; (b) volver a volúmenes con nombre por defecto (reabre Q5); (c) que la
  guía pida crear las carpetas con el dueño correcto antes de importar (contradice «sin tocar nada»).
  Recomendación: (a), con su propia prueba y revisión de seguridad.
- **P3 (orquestador).** ¿Se mide en ZimaOS si `networks:` sobrevive (D8 opción 3) antes o después de esta release?
