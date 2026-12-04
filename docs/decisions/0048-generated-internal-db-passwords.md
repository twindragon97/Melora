# ADR-0048: Contraseñas internas de la base generadas en el primer arranque

- Status: Accepted (2026-12-04, D-435)
- Date: 2026-12-04
- Complementa: ADR-0004 §7.1 (roles de la base). No cambia los roles ni sus privilegios.

## Context
D-433.3 pide que el usuario no escriba ninguna contraseña de la base. Hoy el compose de despliegue exige cinco con
`${VAR:?}`: `MELORA_DB_SUPERUSER_PASSWORD` y las de `melora_owner`, `melora_app`, `melora_worker` y `melora_backup`.
Además, `01-init-roles.sh` crea los roles sólo cuando `pgdata` está vacío, así que cambiar una contraseña después no
tiene efecto. Esa es la fragilidad 1 del descubrimiento de M26.

ADR-0004 §7.1 exige que cada servicio reciba sólo las credenciales de su rol: `worker` sólo `melora_worker`, y `api`
las de owner, app y backup, nunca la de worker. El importador de ZimaOS importa únicamente el compose, por eso se
descartó `env_file`. No está verificado que admita `depends_on: condition: service_completed_successfully`. Hay
instalaciones existentes (la del owner, entre ellas) con roles creados desde `.env`.

## Options considered
1. Un servicio de una sola ejecución (`secrets-init`) que genera los ficheros antes de `postgres`.
2. Un envoltorio del punto de entrada de `postgres` que genera los ficheros que falten y luego ejecuta el
   `docker-entrypoint.sh` oficial con `POSTGRES_PASSWORD_FILE`.
3. Un único volumen de secretos montado en todos los servicios.

## Decision
Se elige la opción 2, con **un volumen con nombre por rol**: `dbsecret-superuser`, `dbsecret-owner`, `dbsecret-app`,
`dbsecret-worker` y `dbsecret-backup`. Cada uno guarda un fichero `password`.

- **Generación.** El envoltorio genera con `/dev/urandom` sólo los ficheros que falten.
- **Montajes.** `postgres` monta los cinco. `api` monta owner, app y backup en sólo lectura. `worker` monta sólo el
  suyo y `restore` sólo el de owner. La separación la dan los montajes; los permisos del fichero sólo tienen que
  permitir que lo lea el UID de la imagen de Melora.
- **Alineación en cada arranque.** Con el servidor ya levantado, el envoltorio fija por el socket local
  `ALTER ROLE … PASSWORD` con el valor de cada fichero. Así:
  - una instalación existente **se adopta** sin pasos manuales: los ficheros se generan y los roles pasan a usarlos;
  - y desaparece el desajuste entre `pgdata` y los secretos.

  **Supuesto a verificar en M26 P7a:** que el socket local de la imagen oficial `postgres:16-alpine` acepta conexiones
  `trust`. Si no lo hace, se vuelve a este ADR antes de implementar.
- **Lado de la aplicación.** Lee `MELORA_DB_<ROL>_PASSWORD` si está definida y no está vacía; si no, el fichero de su
  rol. La variable sólo sirve para despliegues sin estos volúmenes; con el compose de despliegue no se usa.
- **Restauración (ADR-0044).** Un volcado no lleva roles ni contraseñas, así que la instancia que restaura conserva las
  suyas. Es una inferencia; la mide M26 P9b.

## Rationale
- **Opción 3:** repartiría todas las contraseñas a todos los servicios, justo lo que §7.1 evita.
- **Opción 1:** añade un servicio y depende de una condición de `depends_on` sin verificar en ZimaOS.
- **Opción 2:** no añade servicios y sólo usa lo que el compose actual ya emplea (`configs.content` y volúmenes con
  nombre). Además, `api` y `worker` ya esperan a que `postgres` esté sano. La alineación en cada arranque resuelve con
  el mismo mecanismo la adopción y la fragilidad 1.

## Consequences
### Positive
- Despliegue sin contraseñas escritas, con los roles separados como hoy.
- Las instalaciones existentes se actualizan sin intervención.

### Negative / trade-offs
- Hay cinco volúmenes pequeños más. Mover la instancia exige copiarlos junto con `pgdata`; si se pierden, se regeneran
  y se realinean.
- Hay más shell en la copia incrustada del init, vigilada por la prueba de arquitectura de las copias.
- La separación protege frente a la aplicación, no frente a quien controla el anfitrión (igual que §7.1).
- Si se introduce `PUID`/`PGID` (pregunta Q4 de M26), hay que revisar el propietario de los ficheros.

## Validation / revisit trigger
Se revisa si se da alguno de estos casos:
- el socket local no es `trust`;
- ZimaOS no importa `configs.content` o los volúmenes por rol;
- P9b mide que una restauración arrastra contraseñas.
