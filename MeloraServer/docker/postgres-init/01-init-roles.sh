#!/usr/bin/env bash
set -euo pipefail

# Crea los cuatro roles de PostgreSQL de Melora (los tres de ADR-0004 §7.1 más
# el de copias de seguridad, ADR-0044) y la base de datos de la instancia, si
# no existen ya.
#
# Docker solo ejecuta los scripts de /docker-entrypoint-initdb.d la primera
# vez que arranca con el volumen de datos vacío. Los guardas son para que,
# además, sea seguro volver a ejecutarlo a mano
# (`docker compose exec postgres bash /docker-entrypoint-initdb.d/01-init-roles.sh`)
# sin que falle ni duplique nada.
#
# Variables de entorno requeridas (nombres, nunca valores en este repositorio):
#   MELORA_DB_NAME
#   MELORA_DB_OWNER_USER, MELORA_DB_OWNER_PASSWORD
#   MELORA_DB_APP_USER,   MELORA_DB_APP_PASSWORD
#   MELORA_DB_WORKER_USER, MELORA_DB_WORKER_PASSWORD
#   MELORA_DB_BACKUP_PASSWORD
# Las entrega docker-compose.yml al contenedor `postgres`; salen, en última
# instancia, del `.env` del operador, que nunca se versiona.

: "${MELORA_DB_NAME:?falta MELORA_DB_NAME}"
: "${MELORA_DB_OWNER_USER:?falta MELORA_DB_OWNER_USER}"
: "${MELORA_DB_OWNER_PASSWORD:?falta MELORA_DB_OWNER_PASSWORD}"
: "${MELORA_DB_APP_USER:?falta MELORA_DB_APP_USER}"
: "${MELORA_DB_APP_PASSWORD:?falta MELORA_DB_APP_PASSWORD}"
: "${MELORA_DB_WORKER_USER:?falta MELORA_DB_WORKER_USER}"
: "${MELORA_DB_WORKER_PASSWORD:?falta MELORA_DB_WORKER_PASSWORD}"
# El nombre del rol de copia es canónico y no configurable: vive también en
# `src/melora/platform/config.py` (BACKUP_USER) y en la migración 0076, que lo
# escribe literal. Si se cambia aquí hay que cambiarlo en los tres. La
# contraseña sí es variable, porque sin ella no se puede crear el rol.
BACKUP_ROLE_NAME="melora_backup"
: "${MELORA_DB_BACKUP_PASSWORD:?falta MELORA_DB_BACKUP_PASSWORD}"

# El nombre del rol viaja como **variable de psql** y la contraseña como
# **variable de entorno** que psql lee con `\getenv`; ambas se convierten en
# sentencias con `format()` + `\gexec`. Nunca se expanden dentro del texto SQL:
# una contraseña con una comilla simple, interpolada a mano, cerraría la cadena
# y dejaría ejecutar SQL arbitrario como superusuario.
#
# La contraseña NO va con `-v`: eso la pondría en `argv`, visible con `ps` o
# `docker top` mientras corre. Y si el `CREATE ROLE` fallara, PostgreSQL
# registra la sentencia fallida —con la clave— en su propio log, donde `\o` no
# llega; `\getenv` no lo evita del todo, pero al menos la clave no está en argv.
#
# Tampoco pueden ir dentro de un bloque `DO $$ ... $$`: psql **no** sustituye
# variables dentro de un entrecomillado por dólar, y la sentencia llega literal
# con los dos puntos, que es un error de sintaxis.
#
# **La fuga la causaba el `;`, no `\gexec`.** Con `SELECT format(...);` seguido
# de `\gexec`, psql imprime el resultado del SELECT —la sentencia entera, con la
# contraseña— y además la ejecuta, o sea que la consulta corre dos veces. Sin el
# `;`, solo con `\gexec`, la sentencia generada no se imprime. Medido el
# 2026-11-20. Por eso la sentencia no lleva `;`: no lo repongas.
# `\o /dev/null` se deja como segunda línea de defensa, para que, si alguien
# repone un `;`, la clave siga sin salir por la consola.
#
# Este script es idempotente y por tanto **no rota contraseñas**: un rol que ya
# existe conserva la que tenía. Por eso la línea de salida distingue «creado» de
# «ya existía»; el nombre del rol no es secreto, la contraseña sí.
create_role() {
    local role_name="$1" role_password="$2" role_exists
    role_exists=$(psql -tA -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
        -v role_name="$role_name" <<-'SQL'
        SELECT 1 FROM pg_roles WHERE rolname = :'role_name'
SQL
    )
    if [ -n "$role_exists" ]; then
        echo "rol ${role_name}: ya existía (contraseña sin cambios)"
        return
    fi
    MELORA_ROLE_PASSWORD="$role_password" \
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
        -v role_name="$role_name" <<-'SQL'
        \getenv role_password MELORA_ROLE_PASSWORD
        \o /dev/null
        SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'role_name', :'role_password')
        \gexec
        \o
SQL
    echo "rol ${role_name}: creado"
}

# `melora_owner` es el propietario del esquema (único con permiso de
# ALTER TABLE / DISABLE TRIGGER); `melora_app` y `melora_worker` solo
# necesitan poder conectar y autenticarse aquí. El resto de sus privilegios
# (DML tabla a tabla) los concede cada migración según van llegando las
# tablas, no este script (ADR-0004 §7.1).
create_role "$MELORA_DB_OWNER_USER" "$MELORA_DB_OWNER_PASSWORD"
create_role "$MELORA_DB_APP_USER" "$MELORA_DB_APP_PASSWORD"
create_role "$MELORA_DB_WORKER_USER" "$MELORA_DB_WORKER_PASSWORD"
# `melora_backup` solo lee (ADR-0044). Aquí se **crea** y se le da CONNECT, y nada
# más: su SELECT lo concede la migración 0076 con `ON ALL TABLES` más
# privilegios por omisión, no tabla a tabla como a los otros dos. Crearlo no puede ir en una migración (`melora_owner` no tiene CREATEROLE),
# pero conceder SELECT sobre objetos de `melora_owner` sí.
#
# Aquí tuvo `GRANT pg_read_all_data` y se retiró el 2026-11-19 (ADR-0044 §1): ese
# rol predefinido es **global al clúster** y alcanza `pg_authid.rolpassword` y
# `pg_shadow`, o sea los verificadores SCRAM de todos los roles, el superusuario
# incluido. Medido, no supuesto. Un rol que existe para leer datos de la copia no
# debe poder leer credenciales, y revocar CONNECT no lo cierra porque `pg_authid`
# no pertenece a ninguna base.
create_role "$BACKUP_ROLE_NAME" "$MELORA_DB_BACKUP_PASSWORD"

# `CREATE DATABASE` no admite `IF NOT EXISTS`, de ahí el `WHERE NOT EXISTS`.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v db_name="$MELORA_DB_NAME" -v owner_user="$MELORA_DB_OWNER_USER" <<-'SQL'
    SELECT format('CREATE DATABASE %I OWNER %I', :'db_name', :'owner_user')
    WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db_name');
    \gexec
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v db_name="$MELORA_DB_NAME" -v app_user="$MELORA_DB_APP_USER" \
    -v worker_user="$MELORA_DB_WORKER_USER" \
    -v backup_user="$BACKUP_ROLE_NAME" <<-'SQL'
    SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db_name', :'app_user');
    \gexec
    SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db_name', :'worker_user');
    \gexec
    SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db_name', :'backup_user');
    \gexec
SQL

# Límites de tiempo del rol del worker (ADR-0028 §2.7). No pueden ir en una
# migración: `melora_owner` no es superusuario ni tiene CREATEROLE. El motor del
# worker (`create_worker_engine`) fija los mismos valores al conectar, que es lo
# que cubre un volumen ya creado donde este script no vuelve a ejecutarse.
# `ALTER ROLE ... SET` es idempotente.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v worker_user="$MELORA_DB_WORKER_USER" <<-'SQL'
    SELECT format('ALTER ROLE %I SET statement_timeout = %L', :'worker_user', '30s');
    \gexec
    SELECT format('ALTER ROLE %I SET idle_in_transaction_session_timeout = %L', :'worker_user', '10s');
    \gexec
SQL
