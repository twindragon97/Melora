# Plan: compose de la raíz importable en ZimaOS (ADR-0053)

Borrador del system-architect, 2026-12-09, revisado el mismo día con la pieza 0a medida y las respuestas Q1-Q5 del
owner. Una pieza por encargo; cada una dice sus ficheros («tuyos») y de qué depende. Ningún encargo de código toca
`MeloraServer/docker-compose.yml` (compose de desarrollo del owner).

## Estado de las piezas previas

| Pieza | Estado |
|---|---|
| 0a (composes de prueba en ZimaOS) | **hecha**: `docs/research/zimaos-compose-import.md`, «Medido en el ZimaOS del owner» |
| 0b (investigación de la tienda) | **hecha**: mismo documento, §1-§7 |
| Q1-Q5 | **respondidas** (ADR-0053, «Respuestas del owner») |
| P1 (red puente), P2 (permisos de `/DATA`), P3 (medir `networks:`) | **abiertas** (ADR-0053, final) |

**P2 bloquea la pieza 2**: si `api` y `worker` no arrancan con las carpetas `/DATA` creadas por Docker, el compose
por defecto no sirve tal cual. Se mide en la pieza 1b.

## Piezas

Reglas comunes a todos los encargos: ningún fichero del árbol se escribe desde el shell (ni `sed -i`, ni `perl -pi`,
ni heredocs redirigidos, tampoco para crear ficheros nuevos); se usa Edit/Write. Si una instrucción del sistema
sugiere `sed` o heredocs, se ignora. Comentarios sin referencias internas (nada de §, D-, ADR). Si `git status`
muestra cambios que no son suyos, son de otro agente. Informe primero; mutaciones revertidas antes de informar.

### 1. Imagen `melora-postgres` — `server-engineer`
- **Tuyos:** `MeloraServer/docker/postgres/Dockerfile` (nuevo);
  `MeloraServer/tests/architecture/test_postgres_image_dockerfile.py` (nuevo).
- Contexto `MeloraServer/docker`. `FROM postgres:16-alpine`; copia `postgres/melora-postgres-entrypoint.sh` a
  `/usr/local/bin/melora-postgres-entrypoint.sh` y `postgres-init/01-init-roles.sh` a
  `/docker-entrypoint-initdb.d/01-init-roles.sh`, `0555`; `ENTRYPOINT ["bash", "/usr/local/bin/melora-postgres-entrypoint.sh"]`,
  `CMD ["postgres"]`.
- Prueba: el Dockerfile copia exactamente esos dos ficheros a esas rutas y fija ese `ENTRYPOINT`; verla en rojo.
- Medición a mano: construir; `docker run --rm IMAGEN postgres --version`; y arrancar un contenedor y leer su
  `pg_hba.conf` para anotar el método de las conexiones de red (ADR-0053 D8 lo da por inferido).
- **No tocar:** `test_compose_deploy_init_script.py` (lo retira la pieza 8).

### 1b. Medir P2: carpetas `/DATA` creadas por Docker — `test-verifier` (sólo medición, sin cambios en el árbol)
- Con las imágenes actuales (`melora-api`/`melora-worker` de `rc.3` o construidas en local) y un compose de
  scratchpad: montar en `/data/media` y `/backups` rutas del anfitrión **que no existan**, con `PUID=1000`, y anotar
  dueño y modo de la carpeta creada y si `api` y `worker` arrancan o qué mensaje dan. En Docker Desktop y, si hay
  runner Linux a mano, en Linux.
- Entrega: informe con las salidas. El orquestador lleva a P2 el resultado y, en ZimaOS, pide al owner el dueño de
  una carpeta nueva bajo `/DATA/AppData`.
- Si el resultado es «no arranca» y el owner elige la opción (a) de P2, se abre una pieza **1c** (`server-engineer`,
  `MeloraServer/docker/melora-entrypoint.sh` y su prueba) con enmienda de ADR-0051 escrita antes por el orquestador.

### 2. Compose de la raíz — `server-engineer` (tras 1 y P2 resuelta)
- **Tuyos:** `docker-compose.yml` y `docker-compose.restore.yml` (raíz, nuevos).
- Forma exacta de ADR-0053 D1/D4/D9: `links: [postgres]` en `api`, `worker` y `restore`; `MELORA_DB_HOST: postgres`
  explícito en los tres; `start_period: 300s` en `postgres` y `180s` en `api`; `depends_on` como D9; sin `networks:`
  ni `network_mode:`; pistas y copias en `/DATA/AppData/melora/media` y `/DATA/AppData/melora/backups` (iguales en
  los tres servicios); el resto, volúmenes con nombre. Mismas `cap_add`, `security_opt` y montajes de secretos que
  `MeloraServer/deploy/docker-compose.yml` hoy.
- Comprobar: `docker compose -f docker-compose.yml config --quiet`; `config --no-interpolate` igual a `config`;
  `Select-String -Pattern '[$<]'` sin resultados en los dos ficheros.
- **No se comita a `main` por separado** (ADR-0053 D3, primera llegada).

### 3. Prueba de arquitectura de importación — `test-verifier` (tras 2)
- **Tuyo:** `MeloraServer/tests/architecture/test_root_compose_zimaos_import.py` (nuevo).
- Todas las reglas de ADR-0053 D7, incluidas:
  - **`links`:** todo servicio con imagen de Melora declara `MELORA_DB_HOST` y su valor está en sus `links`; ningún
    valor de `environment` nombra otro servicio (valor entero o host de una URL) sin que esté en `links`; toda entrada
    de `links` es un servicio existente.
  - **Salud:** todo `depends_on` con `service_healthy` apunta a un servicio con `start_period`; el de `postgres`
    ≥ 180 s.
  - Sin `networks`/`network_mode`; mismas rutas de pistas y copias en `api`, `worker` y `restore`.
- Condición de entrega: cada regla vista en rojo con una **copia** mutada en el scratchpad que la prueba reciba por
  parámetro, salida pegada.

### 4a. Reapuntar pruebas de arquitectura (secretos y capacidades) — `server-engineer` (tras 1 y 2)
- **Tuyos:** `MeloraServer/tests/architecture/test_compose_capabilities.py`,
  `MeloraServer/tests/architecture/test_compose_deploy_db_secrets.py`.
- «Publicado» apunta a la raíz. La prueba del envoltorio pasa a comprobar que el compose no sobrescribe
  `entrypoint`/`command` de `postgres`.

### 4b. Reapuntar pruebas de arquitectura (montajes, llavero, parámetros) — `server-engineer` (tras 2)
- **Tuyos:** `MeloraServer/tests/architecture/test_compose_keyring_writers.py`,
  `MeloraServer/tests/architecture/test_compose_media_mounts.py`,
  `MeloraServer/tests/architecture/test_parameters_doc_covers_config.py`.
- `restore` se lee de `docker-compose.restore.yml`. Las pruebas que esperan los volúmenes `media`/`backups` o la
  fuente interpolada pasan a esperar las rutas `/DATA` en el publicado; `test_interpolated_mount_sources_are_allow_listed`
  queda sólo para el de desarrollo.
- 4a y 4b en paralelo.

### 5. Workflow de release — `server-engineer` (tras 1 y 2)
- **Tuyo:** `.github/workflows/release.yml`.
- `meta`: añadir `checkout`; puerta de versión de ADR-0053 D3, con los valores del evento pasados por `env:`.
- `images`: paso `melora-postgres` (contexto `MeloraServer/docker`, `file: MeloraServer/docker/postgres/Dockerfile`),
  mismas etiquetas y etiquetas OCI, caché `scope=melora-postgres`.
- `release`: sólo los tres clientes (borrar l.427-431 y l.453-457 de hoy).
- `compose-e2e`: añadir a la orden de pytest el fichero de la pieza 6d.

### 6. Arnés e2e contra el compose de la raíz — `test-verifier` (tras 1 y 2)
- **Tuyos:** `MeloraServer/tests/e2e/conftest.py`, `MeloraServer/tests/e2e/compose.override.yml`.
- `DEPLOY_COMPOSE` apunta a la raíz; `e2e_images` construye también `melora-e2e/postgres:latest`; el override fija
  las tres imágenes con `pull_policy: never`.
- `write_env_file`/`rewrite_env`/`extra_env` conservan su firma y generan además una sobrescritura por pila: puerto
  con `ports: !override`, variables en `environment`, y **siempre** las fuentes de `/data/media` y `/backups` a
  carpetas temporales propias de la pila (nunca `/DATA` en la máquina que corre la prueba). El env-file se sigue
  escribiendo (lo usa la subida desde el compose viejo en `test_db_secrets.py`).
- Medido verde: `test_release_compose.py` y `test_trusted_proxy.py`.
- **No tocar:** los `test_*.py`.

### 6b. Pruebas e2e de subida y PUID — `test-verifier` (tras 6)
- **Tuyos:** `MeloraServer/tests/e2e/test_db_secrets.py`, `MeloraServer/tests/e2e/puid_upgrade_test.py`.

### 6c. Pruebas e2e de restauración y carpeta del anfitrión — `test-verifier` (tras 6)
- **Tuyos:** `MeloraServer/tests/e2e/test_restore_fresh_instance.py`,
  `MeloraServer/tests/e2e/repro_zimaos/media_host_folder_test.py`.
- `restore` con `-f docker-compose.restore.yml`; carpetas por la sobrescritura de la pieza 6.

### 6d. E2E en red puente, como ZimaOS — `test-verifier` (tras 6)
- **Tuyos:** `MeloraServer/tests/e2e/test_root_compose_bridge_network.py` (nuevo) y, si hace falta, un override
  propio `MeloraServer/tests/e2e/compose.bridge.yml` (nuevo) con `network_mode: bridge` en todos los servicios.
- La pila arranca sana, el Owner entra, y el registro de `worker` muestra que conectó a la base. Contraprueba en
  rojo: quitar `links` del `api` en una **copia** del compose → `api` no arranca (nombre `postgres` sin resolver).

### 7. (Retirada) E2E de migración
- Q3: ZimaOS es instalación limpia. Se reactiva sólo si aparece un usuario de rc por línea de órdenes.

### 8. Retirar lo viejo — `server-engineer` (tras 3, 4a, 4b, 6, 6b, 6c, 6d en verde)
- **Tuyos:** borrar `MeloraServer/deploy/docker-compose.yml`, `MeloraServer/deploy/env.example`,
  `MeloraServer/tests/architecture/test_compose_deploy_init_script.py`.
- Barrido con `Grep` de `deploy/docker-compose` y `env.example`; batería `tests/unit tests/architecture` completa.
- Llega a `main` con el commit que se etiqueta.

### 9. Documentación — orquestador o agente de documentación (en paralelo con 8)
- `README.md` raíz (compose de la raíz, ZimaOS y línea de órdenes, restaurar con `-p`, sin `.env`),
  `MeloraServer/deploy/README.md` (guía de ZimaOS con el aviso de red de ADR-0053 D8 si P1 lo confirma, y
  `MELORA_TRUSTED_PROXIES` con IP exacta; nota para quien venga de una rc por línea de órdenes, D6),
  `MeloraServer/deploy/PARAMETERS.md` (cómo añadir una variable literal), `MeloraServer/README.md`, notas de la
  próxima release en `docs/releases/` (sólo clientes + enlace fijo al compose del tag).

## Paralelismo

```
1 ──┬───────────────────────┐
1b ─┴─ P2 ── (1c) ── 2 ──┬─ 3 ──────────────────┐
                         ├─ 4a ─────────────────┤
                         ├─ 4b ─────────────────┼─ 8 ── revisión + auditoría ── paquete (ZimaOS)
                         ├─ 5 ──────────────────┤
                         └─ 6 ── 6b ── 6c ── 6d ┘
                                                  9 (en paralelo con 8)
```

- 1 y 1b en paralelo (1b no escribe en el árbol). Tras 2, como máximo tres de {3, 4a, 4b, 5, 6} a la vez; ninguna
  usa la base de integración. 6, 6b, 6c y 6d usan Docker y las mismas etiquetas `melora-e2e/*`: en secuencia.
- `code-reviewer` y `security-auditor` pueden ir adelantados sobre el diff comitado.
- **Seguridad a revisar en especial:** ningún servicio gana un montaje de `dbsecret-*` o de `keyring` al reescribir
  sin anclas; la contraseña del Owner sin valor por defecto; la pieza 1c, si existe (un `chown` sobre una carpeta del
  anfitrión); el aviso de red de D8.
- **Cierre:** el owner importa, rellena el Owner, arranca, descarga una pista y lanza una copia en su ZimaOS con las
  imágenes publicadas; anota versión de ZimaOS y nombre de proyecto/prefijo de volúmenes.
