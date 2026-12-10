# Plan: compose de la raíz importable en ZimaOS (ADR-0053)

Borrador del system-architect, 2026-12-09, revisado el mismo día con la pieza 0a medida y las respuestas Q1-Q5 del
owner, y cerrado el 2026-12-10 con las pruebas F y G y las decisiones de D-458 (ADR-0053 aceptado). Una pieza por
encargo; cada una dice sus ficheros («tuyos») y de qué depende. Ningún encargo de código toca
`MeloraServer/docker-compose.yml` (compose de desarrollo del owner).

## Estado de las piezas previas

| Pieza | Estado |
|---|---|
| 0a (composes de prueba en ZimaOS) | **hecha**: `docs/research/zimaos-compose-import.md`, «Medido en el ZimaOS del owner» |
| 0b (investigación de la tienda) | **hecha**: mismo documento, §1-§7 |
| Q1-Q5 | **respondidas** (ADR-0053, «Respuestas y decisiones del owner») |
| P1/P3 (red) | **decididas** (D-458): red propia `melora-net`, sin `links` ni `network_mode` (ADR-0053 D1, D8, D9). Medida en la prueba G |
| P2 (permisos de `/DATA`) | **decidida** (D-458): opción (a), ADR-0053 D10. Medida en la prueba F |
| 1b (medir P2) | **cerrada por medición**: prueba F del owner (ZimaOS `0777`, escribe; Docker Desktop `0755`, `Permission denied`). No se lanza |

Nada bloquea ya la pieza 2.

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

### 1b. (Cerrada por medición) Carpetas `/DATA` creadas por Docker
- La prueba F del owner ya da el resultado (ADR-0053, «pruebas F y G»). No se lanza.

### 1c. Entrypoint: preparar una raíz montada vacía de root — `server-engineer` (independiente de 1)
- **Tuyos:** `MeloraServer/docker/melora-entrypoint.sh` y su prueba unitaria existente o una nueva junto a ella
  (el agente localiza con `Grep` la prueba que hoy ejercita ese script y lo dice en el informe).
- Regla exacta de ADR-0053 D10: como root y antes de bajar privilegios, `chown PUID:PGID` **sólo de la raíz** del
  montaje si está **vacía** (ninguna entrada, ocultas incluidas) **y** su dueño es uid 0. Nunca recursivo; nunca el
  modo; nunca si tiene contenido o no es de root. Montajes: `api` → `/backups`; `worker` y `restore` →
  `/data/media`. Ni `api` en `/data/media` ni `restore` en `/backups` (son `:ro`). Una línea en el log cuando ocurre.
- La comprobación de arranque de ADR-0051 §4 no se toca y va después.
- Condición de entrega, cada una vista en rojo con la salida pegada y la mutación revertida: (1) raíz vacía de root →
  pasa a `PUID:PGID`; (2) raíz de root **con un fichero** → no cambia; (3) raíz vacía de otro uid → no cambia; (4) un
  fichero dentro de una raíz que sí se prepara no cambia de dueño (no recursivo); (5) un montaje `:ro` no se intenta.
- La enmienda de ADR-0051 ya está escrita (ADR-0053 D10, «Enmienda de ADR-0051»); la nota de una línea en ADR-0051 la
  pone el orquestador.

### 2. Compose de la raíz — `server-engineer` (tras 1)
- **Tuyos:** `docker-compose.yml` y `docker-compose.restore.yml` (raíz, nuevos).
- Forma exacta de ADR-0053 D1/D4/D9: red `melora-net` declarada **sólo** en `docker-compose.yml`, sin opciones;
  `networks: [melora-net]` en **todos** los servicios (`postgres`, `api`, `worker`, y `restore` en el suyo); **ni
  `links` ni `network_mode`**; `MELORA_DB_HOST: postgres` explícito en `api`, `worker` y `restore`; `start_period:
  300s` en `postgres` y `180s` en `api`; `depends_on` como D9; pistas y copias en `/DATA/AppData/melora/media` y
  `/DATA/AppData/melora/backups` (iguales en los tres servicios); el resto, volúmenes con nombre. Mismas `cap_add`,
  `security_opt` y montajes de secretos que `MeloraServer/deploy/docker-compose.yml` hoy.
- Comprobar: `docker compose -f docker-compose.yml config --quiet`; `docker compose -f docker-compose.yml -f
  docker-compose.restore.yml config --quiet`; `config --no-interpolate` igual a `config`; `Select-String -Pattern
  '[$<]'` sin resultados en los dos ficheros.
- **No se comita a `main` por separado** (ADR-0053 D3, primera llegada).

### 3. Prueba de arquitectura de importación — `test-verifier` (tras 2)
- **Tuyo:** `MeloraServer/tests/architecture/test_root_compose_zimaos_import.py` (nuevo).
- Todas las reglas de ADR-0053 D7, incluidas:
  - **Red propia** (sobre el par fusionado): exactamente una red de nivel superior, `melora-net`, sin opciones y
    declarada sólo en `docker-compose.yml`; todo servicio de los dos ficheros la lista y no lista otra; ningún
    `network_mode` ni `links` en ningún servicio.
  - **Conexiones:** todo servicio con imagen de Melora declara `MELORA_DB_HOST` y su valor es un servicio existente;
    ningún valor de `environment` nombra un servicio inexistente (valor entero o host de una URL).
  - **Salud:** todo `depends_on` con `service_healthy` apunta a un servicio con `start_period`; el de `postgres`
    ≥ 180 s.
  - Mismas rutas de pistas y copias en `api`, `worker` y `restore`.
- Condición de entrega: cada regla vista en rojo con una **copia** mutada en el scratchpad que la prueba reciba por
  parámetro, salida pegada. Mutaciones mínimas de red: quitar `networks` de un servicio; añadir `network_mode: bridge`
  a otro; añadir `links: [postgres]`; declarar una segunda red.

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
- `compose-e2e`: añadir a la orden de pytest `MeloraServer/tests/e2e/test_root_compose_network.py` (pieza 6d) y, si
  1c ya está, el caso nuevo de la pieza 6c.

### 6. Arnés e2e contra el compose de la raíz — `test-verifier` (tras 1 y 2)
- **Tuyos:** `MeloraServer/tests/e2e/conftest.py`, `MeloraServer/tests/e2e/compose.override.yml`,
  `MeloraServer/tests/e2e/test_trusted_proxy.py` (sólo la red a la que se une).
- `DEPLOY_COMPOSE` apunta a la raíz; `e2e_images` construye también `melora-e2e/postgres:latest`; el override fija
  las tres imágenes con `pull_policy: never`.
- `write_env_file`/`rewrite_env`/`extra_env` conservan su firma y generan además una sobrescritura por pila: puerto
  con `ports: !override`, variables en `environment`, y **siempre** las fuentes de `/data/media` y `/backups` a
  carpetas temporales propias de la pila (nunca `/DATA` en la máquina que corre la prueba). El env-file se sigue
  escribiendo (lo usa la subida desde el compose viejo en `test_db_secrets.py`).
- **Red:** con todos los servicios en `melora-net`, Compose **no crea** `PROYECTO_default`. El arnés expone el nombre
  de la red de la pila (`f"{project}_melora-net"`) y `test_trusted_proxy.py:62` pasa a usarlo.
- Medido verde: `test_release_compose.py` y `test_trusted_proxy.py`.
- **No tocar:** los demás `test_*.py`.

### 6b. Pruebas e2e de subida y PUID — `test-verifier` (tras 6)
- **Tuyos:** `MeloraServer/tests/e2e/test_db_secrets.py`, `MeloraServer/tests/e2e/puid_upgrade_test.py`.
- `test_db_secrets.py:58` se une a la red de la pila que expone el arnés, no a `PROYECTO_default`.

### 6c. Pruebas e2e de restauración y carpeta del anfitrión — `test-verifier` (tras 6, y tras 1c para el caso nuevo)
- **Tuyos:** `MeloraServer/tests/e2e/test_restore_fresh_instance.py`,
  `MeloraServer/tests/e2e/repro_zimaos/media_host_folder_test.py`.
- `restore` con `-f docker-compose.restore.yml`; carpetas por la sobrescritura de la pieza 6.
- **Caso nuevo (depende de 1c):** las fuentes de `/data/media` y `/backups` apuntan a rutas temporales **que no
  existen**; Docker las crea de root `0755` (lo medido en F fuera de ZimaOS) y la pila arranca sana con `PUID=1000`,
  con las dos raíces ya de `1000:1000`. Contraprueba: con un fichero dentro de la carpeta de pistas creada de antemano
  de root, `worker` **no** arranca y da el mensaje de ADR-0051 §4. Es la única e2e que ejercita D10: el arnés de la
  pieza 6 siempre monta carpetas que ya existen.

### 6d. E2E de la red propia — `test-verifier` (tras 6)
- **Tuyo:** `MeloraServer/tests/e2e/test_root_compose_network.py` (nuevo). Sin override de red: ZimaOS **respeta**
  `networks:` (prueba G), así que lo que hace con nuestro compose es arrancarlo **tal cual**, y simular una red puente
  ya no reproduce nada real. (Además, `network_mode: bridge` es excluyente con `networks` en Compose: el override de
  antes no se puede aplicar sobre el compose nuevo.)
- Comprueba lo que motiva ADR-0053 D8: (1) la pila arranca sana y `worker` conecta a la base por el nombre
  `postgres`, **sin `links`**; (2) un contenedor ajeno lanzado en la red puente por defecto (`--network bridge`) **no**
  alcanza `postgres:5432` por la IP del contenedor `postgres` en `melora-net` (tiempo de espera corto y acotado); (3)
  el mismo contenedor unido a `PROYECTO_melora-net` **sí** lo alcanza (control: demuestra que (2) no es vacía).
- Condición de entrega: (2) vista en rojo con una **copia** del compose en el scratchpad que ponga `postgres` también
  en la red puente, salida pegada.

### 7. (Retirada) E2E de migración
- Q3: ZimaOS es instalación limpia. Se reactiva sólo si aparece un usuario de rc por línea de órdenes.

### 8. Retirar lo viejo — `server-engineer` (tras 3, 4a, 4b, 6, 6b, 6c, 6d en verde)
- **Tuyos:** borrar `MeloraServer/deploy/docker-compose.yml`, `MeloraServer/deploy/env.example`,
  `MeloraServer/tests/architecture/test_compose_deploy_init_script.py`.
- Barrido con `Grep` de `deploy/docker-compose`, `env.example` y `_default`; batería `tests/unit tests/architecture`
  completa.
- Llega a `main` con el commit que se etiqueta.

### 9. Documentación — orquestador o agente de documentación (en paralelo con 8)
- `README.md` raíz (compose de la raíz, ZimaOS y línea de órdenes, restaurar con `-p`, sin `.env`),
  `MeloraServer/deploy/README.md` (guía de ZimaOS: la base queda aislada en la red propia; `MELORA_TRUSTED_PROXIES`
  con la IP exacta del proxy y nunca la subred de `melora-net`, ADR-0053 D8; carpetas `/DATA` y lo que hace el
  arranque con una carpeta vacía, D10; nota para quien venga de una rc por línea de órdenes, D6),
  `MeloraServer/deploy/PARAMETERS.md` (cómo añadir una variable literal), `MeloraServer/README.md`, notas de la
  próxima release en `docs/releases/` (sólo clientes + enlace fijo al compose del tag).
- Nota de una línea en ADR-0051 §3 que remite a la enmienda de ADR-0053 D10 (orquestador).

## Paralelismo

```
1 ──── 2 ──┬─ 3 ─────────────────────────┐
           ├─ 4a ────────────────────────┤
           ├─ 4b ────────────────────────┼─ 8 ── revisión + auditoría ── paquete (ZimaOS)
           ├─ 5 ─────────────────────────┤
           └─ 6 ── 6b ── 6c ── 6d ───────┘
1c ─────────────────────┘ (antes del caso nuevo de 6c)
                                           9 (en paralelo con 8)
```

- 1 y 1c en paralelo (ficheros distintos, ninguno usa la base de integración). 2 sólo espera a 1. Tras 2, como
  máximo tres de {3, 4a, 4b, 5, 6} a la vez; ninguna usa la base de integración. 6, 6b, 6c y 6d usan Docker y las
  mismas etiquetas `melora-e2e/*`: en secuencia. 6c necesita 1c comitada para su caso nuevo.
- `code-reviewer` y `security-auditor` pueden ir adelantados sobre el diff comitado.
- **Seguridad a revisar en especial:** la pieza 1c (un `chown` sobre una carpeta del anfitrión: que sea sólo la raíz,
  sólo vacía, sólo de root, nunca siguiendo un enlace, y que §4 siga detrás); ningún servicio gana un montaje de
  `dbsecret-*` o de `keyring` al reescribir sin anclas; la contraseña del Owner sin valor por defecto; que ningún
  servicio quede fuera de `melora-net` ni en la red puente; el aviso de `MELORA_TRUSTED_PROXIES` de la guía.
- **Cierre:** el owner importa, rellena el Owner, arranca, descarga una pista y lanza una copia en su ZimaOS con las
  imágenes publicadas; anota versión de ZimaOS, nombre de proyecto, prefijo de volúmenes y nombre de la red, y copia
  el YAML que ZimaOS guarda tras una edición.
