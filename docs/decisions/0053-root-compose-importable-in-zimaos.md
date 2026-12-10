# ADR-0053: Compose de despliegue en la raíz, importable en ZimaOS sin editarlo

- Status: **Accepted** (D-458, 2026-12-10). Borrador del system-architect del 2026-12-09, revisado con la pieza 0a
  medida y las respuestas Q1-Q5; cerrado el 2026-12-10 con las pruebas F y G del owner y sus decisiones de D-458
  (red propia, permisos con la opción (a), sólo clientes en la release, carpetas `/DATA`, sin `.env.example`).
- Date: 2026-12-09 (aceptado 2026-12-10)
- Relacionadas: ADR-0046 (repositorio público y pipeline de release), ADR-0048 (contraseñas internas generadas),
  ADR-0051 (PUID/PGID; **enmendado por este ADR**, ver «Enmienda de ADR-0051»), ADR-0052 (restauración en una
  instancia nueva), D-425, D-426, D-451, D-452, D-458.
- Fuente de lo medido en ZimaOS: `docs/research/zimaos-compose-import.md`, sección «Medido en el ZimaOS del owner» y
  pruebas F y G.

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
- **ZimaOS reescribe el compose al guardarlo:** a un compose **sin `networks:`** le añade `network_mode: bridge` en
  **cada servicio**; además pasa `environment` a lista `CLAVE=valor`, quita `name:` del YAML visible, añade
  `hostname: ""` y `title.custom` a `x-casaos`.
- **Ese `network_mode: bridge` se aplica de verdad:** en la red puente por defecto de Docker **no se resuelven los
  nombres de servicio** (`nc: bad address 'db'`); `links: [db]` sí da el nombre. Reproducido también en Docker
  Desktop con un override `network_mode: bridge`.
- **La base tarda ~50-60 s en crearse** en ese equipo. Con un healthcheck de 5 s × 10 sin `start_period`, los
  servicios con `depends_on: service_healthy` **no llegan a arrancar**.

### Medido en el ZimaOS del owner (pruebas F y G, 2026-12-10)

- **Prueba G, red propia.** Un compose con una red declarada (`networks: propia:`) y sus tres servicios en ella, **sin
  `links`**: al importar, **resuelven por nombre** (`CONECTA por nombre`). Tras editar y guardar (cambio de puerto),
  guarda sin error, recrea el servicio y **sigue conectando por nombre**. Con `networks:` declarado, ZimaOS **no
  impone** `network_mode: bridge`. El YAML guardado tras la edición no se copió: la conclusión sale del
  comportamiento.
- **Prueba F, carpeta `/DATA` inexistente.** En ZimaOS nace con dueño `0 0` y modo **`drwxrwxrwx`**, y uid 1000
  escribe. En Docker Desktop nace `0 0` con modo `0755` y uid 1000 **no** escribe (`Permission denied`).

### Lo que dice la tienda (pieza 0b, investigación web)

Ver `docs/research/zimaos-compose-import.md` §5. Resumen: la tienda usa valores literales (contraseñas de base
incluidas) y etiquetas fijas, sin `${}`; sólo `$AppID`, `$PUID`, `$PGID` y `$TZ` sin llaves, cuya resolución en el
importador de ZimaOS 1.7+ no tiene evidencia. `x-casaos` por servicio es *legacy* en la spec v2, pero el owner midió que
no rompe la edición. Ninguna app de la muestra usa volúmenes con nombre ni anclas; no se pudo buscar en todo el repo.

### Respuestas y decisiones del owner (Q1-Q5 y D-458)

- **Q1:** no habrá `.env.example` en la raíz.
- **Q2:** `restore` en un fichero aparte (recomendación aplicada).
- **Q3:** en ZimaOS no hay nada instalado: **instalación limpia**.
- **Q4:** subida de etiqueta en un commit propio antes de cada tag, y primera llegada con el commit etiquetado
  (recomendación aplicada).
- **Q5:** pistas y copias en **carpetas `/DATA/AppData/melora/...` por defecto**.
- **Red (D-458, antes P1/P3):** red propia del proyecto (opción 3 de D8), frente a la red puente con `links`.
- **Permisos (D-458, antes P2):** opción (a): el entrypoint prepara la raíz montada si está vacía y es de root.
- **Release (D-458):** sólo clientes en los adjuntos.

## Options considered

1. **Mantener el compose actual y documentar los arreglos a mano.** Contradice «sin tocar nada»; descartada.
2. **Dos composes** (parametrizado para línea de órdenes y literal para ZimaOS). Dos verdades que divergen; descartada.
3. **Un único compose literal en la raíz, con `melora-postgres` como imagen propia, etiquetas fijas, una red propia
   declarada y salud con `start_period` amplio.** Elegida.
4. **El mismo compose sin red declarada, conectando con `links`** (para sobrevivir a la red puente que ZimaOS impone
   sin `networks:`). Era la elección del borrador; descartada por D-458 al medir G: la red propia funciona en ZimaOS y
   aísla la base de los demás contenedores del equipo (D8).
5. **Fijar `network_mode: bridge` en el propio compose.** Descartada: empeora a todos (D8).

## Decision

### D1. Un único compose en la raíz: `docker-compose.yml`

Reglas del fichero, que una prueba automática comprueba (D7):

- **Ningún `$`** en todo el fichero (ni `${}`, ni `$VAR`, ni `$$`). Todo valor es literal.
- **Ningún `<`** en todo el fichero, comentarios incluidos (cubre `<palabra>` y `<<:`).
- **Sin anclas ni alias YAML**, sin `configs:`, `secrets:`, `profiles:`, `extends:`, `include:`, `env_file:`,
  `build:`, ni etiquetas `!`.
- **Red propia:** una única red declarada en `networks:` de nivel superior, `melora-net`, **sin opciones** (la forma
  medida en G: red con nombre, servicios que la listan). **Todo servicio** la lista en su `networks:`. **Ningún
  `network_mode:`** y **ningún `links:`** (D9). No se usa la red `default` implícita ni se redeclara.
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
    networks: [melora-net]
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
    networks: [melora-net]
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
    networks: [melora-net]
    depends_on:
      postgres:
        condition: service_healthy
      api:
        condition: service_healthy
    # entorno de base (con MELORA_DB_HOST: postgres), PUID/PGID, Last.fm, dirección pública y
    # MELORA_WORKER_SLOTS: "4", literales; montajes como hoy, con /DATA/AppData/melora/media:/data/media

networks:
  melora-net:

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
  `backups` desaparecen de `volumes:`. Sus permisos los resuelve D10. El resto del estado (base, secretos, llavero,
  carátulas, caché, instancia, herramientas) sigue en volúmenes con nombre: el owner midió que se importan y editan, y
  así los permisos de `dbsecret-*` siguen siendo los de ADR-0048/0051.
- **`MELORA_DB_HOST: postgres` explícito** en todo servicio de Melora, aunque coincida con el valor por defecto del
  código (`DEFAULT_DB_HOST = "postgres"`, `MeloraServer/src/melora/platform/config.py:52`): así la prueba de D7 ve en el
  propio fichero a qué servicio conecta cada uno y puede exigir que exista.
- **El nombre real de la red** lo pone Compose con el prefijo del proyecto (`melora_melora-net` con `name: melora`).
  Qué prefijo usa ZimaOS, que quita `name:` del YAML visible, **no está medido**; es el mismo punto que el prefijo de
  volúmenes de D4.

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
escribible), con `networks: [melora-net]` y `depends_on: postgres: service_healthy`. **La red se declara sólo en
`docker-compose.yml`**: el fichero de restauración nunca se usa solo, siempre fusionado con el principal, y declararla
dos veces sería una segunda escritura de lo mismo. Se usa con:

```
docker compose -p melora -f docker-compose.yml -f docker-compose.restore.yml run --rm restore /backups/NOMBRE_DE_LA_COPIA --yes
```

En ZimaOS exige SSH; la guía **no** recomienda editar el compose que ZimaOS guarda en `/var/lib/casaos/apps/...`
(no medido que no lo reescriba), sino usar copias de los dos ficheros de la raíz con las mismas rutas que se pusieron
en la interfaz y `-p` con el proyecto que ZimaOS creó. El prefijo de volúmenes y de red que crea ZimaOS **sigue sin
medirse** (quita `name:` del YAML visible): lo anota el owner en la primera instalación.

#### Enmienda a D4 y D7: `profiles` obligatorio en `restore`

`docker-compose.restore.yml` lleva **`profiles: [restore]` obligatorio** en `restore`, y en `docker-compose.yml`
`profiles` sigue prohibido. Motivo: sin perfil, un `up` del par fusionado arrancaba `restore`, y así lo medía una
prueba e2e. `run --rm restore` activa el perfil del servicio nombrado, así que la orden de arriba no cambia. La prueba
`test_profiles_are_forbidden_in_main_and_required_on_restore` lo vigila (la lista de D7 que prohíbe `profiles` vale
sólo para el compose principal).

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

Prueba de arquitectura sobre los dos composes de la raíz; las reglas de red se evalúan sobre **el par fusionado**
(`docker-compose.yml` + `docker-compose.restore.yml`), porque el de restauración usa una red que sólo declara el
principal. Sobre el **texto bruto** de cada fichero: sin `$` ni `<`. Sobre el YAML:

- sin anclas ni alias (eventos del parser), sin `configs`, `secrets`, `profiles`, `extends`, `include`, `env_file`,
  `build`, `links`, `network_mode`, ni etiquetas `!`;
- **red propia:** `networks:` de nivel superior declara exactamente una red, `melora-net`, sin opciones; **todo
  servicio** de los dos ficheros la lista en su `networks:` y no lista ninguna otra; `docker-compose.restore.yml` no
  declara `networks:` de nivel superior;
- todo servicio que use una imagen de Melora declara `MELORA_DB_HOST` y su valor es un servicio existente; y ningún
  valor de `environment` nombra un servicio inexistente (como valor entero o como host de una URL);
- imágenes de Melora con etiqueta literal común distinta de `latest`; ninguna imagen con `latest`;
- variables comunes de `api` y `worker` con el mismo valor;
- todo `depends_on` con `service_healthy` apunta a un servicio con healthcheck **con `start_period`**, y el de
  `postgres` es de al menos 180 s;
- las rutas de pistas y copias son las mismas en `api`, `worker` y `restore`;
- `name: melora` y el conjunto de volúmenes con nombre es exactamente el de la lista de la prueba.

Y una e2e (pieza 6d del plan): la pila de la raíz, tal cual, resuelve por nombre en su red propia **sin `links`**, y
un contenedor ajeno unido a la red puente por defecto **no** alcanza `postgres:5432`. Es la prueba del motivo de D8.

**Límite:** garantizan que no vuelve lo ya medido, no que ZimaOS acepte el fichero; eso lo mide el owner en cada
release que cambie la forma.

### D8. Red: red propia del proyecto (decidido, D-458)

**Decisión:** opción 3 de las que tenía el borrador: una red propia declarada en el compose (D1). Medido en G que
ZimaOS la respeta al importar y al editar y guardar.

**Por qué, frente a la red puente con `links`.** Con `network_mode: bridge`, que es lo que ZimaOS impone a un
compose sin `networks:`, Melora compartiría la red `docker0` con **todos** los contenedores del equipo que estén en
ella (en ZimaOS, toda app importada o de la tienda sin red propia), y Docker permite por defecto el tráfico entre
ellos (`icc`). Cualquiera de esas apps alcanzaría por IP a `postgres:5432`, que no se publica en el anfitrión. Sus
defensas serían sólo la autenticación por contraseña (contraseñas de 256 bits, ADR-0048) y quedaría expuesto a un
fallo de PostgreSQL explotable antes de autenticar y a agotar `max_connections` con conexiones sin autenticar. Con la
red propia, `postgres` sólo lo alcanzan `api`, `worker` y `restore`, como hoy en Docker corriente.

**Lo que no cambia:** `api:8000` sigue publicada en el puerto 8000 del anfitrión para toda la LAN.

**`MELORA_TRUSTED_PROXIES`:** si un proxy inverso en otro contenedor se une a `melora-net` para alcanzar a `api`, se
pone **su IP exacta**, nunca la subred de la red (todo contenedor de la red podría falsificar su IP de cliente y
saltarse los límites por IP, ADR-0049). La IP de un contenedor puede cambiar al recrearlo. La guía avisa de las dos
cosas.

**Descartadas:** `network_mode: bridge` en el compose (empeora a todos y rompe las e2e que se unen a la red del
proyecto); PostgreSQL sin TCP por socket Unix (cambio de código y configuración; con la red propia ya no hace falta
para aislar la base y no se anota como pendiente).

**Inferido, no medido:** que la imagen oficial ponga `scram-sha-256` para conexiones de red cuando hay contraseña;
la pieza 1 lo mide en la imagen. Con la red propia deja de ser una defensa frente a contenedores ajenos y queda como
dato de la imagen.

### D9. Quién habla con quién (leído en el código), y por qué sobra `links`

- `api` → `postgres` (TCP, `MELORA_DB_HOST`, por defecto `postgres`).
- `worker` → `postgres` (ídem).
- `restore` → `postgres` (ídem; monta sólo la contraseña del owner).
- **`worker` y `restore` no hablan con `api` por la red:** no hay ninguna variable de URL de la API en
  `platform/config.py`, y la coordinación entre `api` y `worker` va por PostgreSQL (`LISTEN`/`NOTIFY`:
  `realtime/listener.py` y los módulos `*_notify`). El `depends_on` de `worker` en `api` sólo ordena el arranque:
  `worker` comprueba al empezar que el esquema está migrado y se niega a operar si no (`worker/main.py`), y quien
  migra es `api`.
- `postgres` no conecta con nadie.

**`links` sobra y se prohíbe.** En una red definida por el usuario Docker ya resuelve el nombre de cada servicio por
su DNS interno, que es lo medido en G (tres servicios, sin `links`, conectan por nombre). No se mantiene como
respaldo: según la especificación de Compose, `network_mode` y `networks` son excluyentes en un servicio, así que el
único caso en que `links` volvería a servir es que ZimaOS quitara `networks:` **y** impusiera la red puente, lo
contrario de lo medido; y en ese caso un respaldo silencioso **taparía** que la base ha vuelto a quedar expuesta a los
demás contenedores. Mejor que falle a la vista (`api` no arranca: nombre `postgres` sin resolver) y se reabra D8. En
una red de usuario `links` es además una opción heredada que sólo añade un alias.

**`depends_on` revisados:** `api` → `postgres` sana; `worker` → `postgres` sana y `api` sana; `restore` → `postgres`
sana. Con `start_period: 300s` en `postgres` un `initdb` de 50-60 s ya no agota los reintentos (en `start_period` los
fallos no cuentan). El `start_period` de `api` sube de 60 s a 180 s: en el primer arranque migra y, con `PUID`
distinto, recorre volúmenes (ADR-0051 ya avisó de que 60 s podía quedarse corto). `start_interval` no se usa: exige
Docker Engine 25+ y la versión de ZimaOS no está anotada.

### D10. Permisos de las carpetas `/DATA`: el entrypoint prepara una raíz vacía de root (decidido, D-458)

**Problema medido (F):** una carpeta del anfitrión que no existe la crea Docker como `0 0`. En Docker corriente con
modo `0755`, y entonces la comprobación de arranque de ADR-0051 §4 hace fallar a `api` (no escribe en `/backups`) y a
`worker` (no escribe en `/data/media`) con `PUID=1000`: una instalación limpia con los valores por defecto **no
arrancaría**. En ZimaOS nace `0777` y sí arranca.

**Decisión (opción (a) de D-458):** el entrypoint, todavía como root y antes de bajar privilegios, hace `chown
PUID:PGID` **sólo de la raíz** de un montaje de datos del anfitrión **escribible** cuando se cumplen las dos
condiciones:

1. la raíz **está vacía** (ninguna entrada, ocultas incluidas), y
2. su dueño es **root** (uid 0).

Alcance exacto:

- **Nunca recursivo**, y **nunca** una carpeta con contenido (aunque sea de root) ni una que no sea de root.
- Sólo cambia el dueño, **no el modo**.
- **Montajes a los que aplica**, por contenedor: `api` → `/backups`; `worker` → `/data/media`; `restore` →
  `/data/media`. `api` no lo hace en `/data/media`, que monta `:ro` y sólo necesita listar; `restore` no lo hace en
  `/backups`, que monta `:ro`.
- Se registra en el log (ruta, dueño anterior y nuevo) cuando ocurre.
- **También se dispara en ZimaOS** (la carpeta nueva es de root y está vacía, aunque sea `0777`), donde no hacía falta.
  Es inocuo: la carpeta pasa a ser del usuario de Melora y sigue vacía. Se acepta la regla literal de D-458 sin
  estrecharla, para tener un único comportamiento en las dos plataformas.
- **La comprobación de ADR-0051 §4 queda intacta** y se ejecuta después: una carpeta con contenido o de otro dueño
  que el usuario de Melora no pueda escribir sigue haciendo fallar el arranque con su mensaje y sus dos órdenes de
  arreglo.

**Por qué es seguro tocarla:** una raíz vacía y de root es la huella de una carpeta recién creada por Docker para el
montaje. No contiene datos del usuario, que es lo que ADR-0051 protege; y `chown` sin recursión no puede alcanzar
nada más.

#### Enmienda de ADR-0051

ADR-0051 §3, viñeta **«`media` y `/backups`: nunca un `chown` de una carpeta del anfitrión»**, queda enmendada así:
nunca un `chown` de una carpeta del anfitrión **salvo** el de su raíz cuando está vacía y es de root, en los términos
de D10. El resto de ADR-0051 §3 (el re-`chown` recursivo sólo de volúmenes con nombre demostrados por
`/proc/self/mountinfo`) y todo §4 siguen en vigor sin cambios. ADR-0051 lleva una nota de una línea que remite aquí
(la escribe el orquestador; este ADR es la fuente de la enmienda).

## Rationale

- El importador no es público: se reduce el fichero a lo medido que funciona (pruebas 0a, F y G) y a una sola
  escritura de cada cosa.
- La red propia es lo medido que conecta por nombre en ZimaOS **y** aísla la base; un único fichero sirve igual en
  ZimaOS y en Docker corriente.
- Mover los scripts a la imagen quita ~490 líneas, todos los `$$` y los `<rol>`.
- Las carpetas `/DATA` funcionan en ZimaOS sin más, y en Docker corriente gracias a D10, sin pedir al usuario que las
  cree antes.

## Consequences

### Positive

- Compose de ~160-190 líneas, legible, sin interpolación, válido en ZimaOS y en Docker normal.
- La base de datos no es alcanzable desde los demás contenedores del equipo, tampoco en ZimaOS.
- Una sola fuente de los scripts de PostgreSQL.
- Release más simple: tres assets.
- Una instalación limpia arranca con los valores por defecto también en Docker corriente (D10).

### Negative / trade-offs

- Docker por línea de órdenes pierde el `.env`: se configura editando el compose.
- Las e2e que se unían a `PROYECTO_default` (`test_trusted_proxy.py`, `test_db_secrets.py`) pasan a unirse a
  `PROYECTO_melora-net`.
- D10 relaja ADR-0051 en un caso acotado: el entrypoint toca una carpeta del anfitrión. Requiere su propia prueba y
  revisión de seguridad (plan, pieza 1c).
- Si una versión futura de ZimaOS dejara de respetar `networks:`, `api` no arrancaría (no hay `links` de respaldo, a
  propósito: D9).
- Una imagen más que construir y publicar.

## Validation / revisit trigger

- **Cierre:** el owner importa el compose definitivo en su ZimaOS con las imágenes publicadas, rellena el Owner,
  arranca sano, entra desde un cliente, descarga una pista (escritura en la carpeta de pistas) y lanza una copia
  (escritura en la de copias). Anota la versión de ZimaOS, el nombre de proyecto, el prefijo de volúmenes y el nombre
  de la red creados, y copia el YAML que ZimaOS guarda tras una edición (para ver qué hace con `networks:`; en G no se
  copió).
- Si una versión de ZimaOS vuelve a imponer `network_mode: bridge` con `networks:` declarado, se reabre D8 (y con
  ella D9).
- Si en ZimaOS aparece otra construcción que no se conserva al guardar, se añade a la prueba de D7.

## Preguntas abiertas

Ninguna que bloquee. Siguen **sin medir**, y se anotan en el cierre: la causa del error de D-426, el prefijo de
proyecto, volúmenes y red que crea ZimaOS, la resolución de `$AppID` en su importador y el método de `pg_hba` de la
imagen (pieza 1).
