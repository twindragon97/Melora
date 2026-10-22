#!/usr/bin/env bash
set -euo pipefail

# Crea los tres roles de PostgreSQL de Melora (ADR-0004 §7.1) y la base de
# datos de la instancia, si no existen ya.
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
# Las entrega docker-compose.yml al contenedor `postgres`; salen, en última
# instancia, del `.env` del operador, que nunca se versiona.

: "${MELORA_DB_NAME:?falta MELORA_DB_NAME}"
: "${MELORA_DB_OWNER_USER:?falta MELORA_DB_OWNER_USER}"
: "${MELORA_DB_OWNER_PASSWORD:?falta MELORA_DB_OWNER_PASSWORD}"
: "${MELORA_DB_APP_USER:?falta MELORA_DB_APP_USER}"
: "${MELORA_DB_APP_PASSWORD:?falta MELORA_DB_APP_PASSWORD}"
: "${MELORA_DB_WORKER_USER:?falta MELORA_DB_WORKER_USER}"
: "${MELORA_DB_WORKER_PASSWORD:?falta MELORA_DB_WORKER_PASSWORD}"

# Los valores viajan como **variables de psql** y se convierten en sentencias
# con `format()` + `\gexec`. Nunca se expanden dentro del texto SQL: una
# contraseña con una comilla simple, interpolada a mano, cerraría la cadena y
# dejaría ejecutar SQL arbitrario como superusuario, y psql imprimiría la
# sentencia rota —con la contraseña en claro— en los logs del contenedor.
#
# Tampoco pueden ir dentro de un bloque `DO $$ ... $$`: psql **no** sustituye
# variables dentro de un entrecomillado por dólar, y la sentencia llega literal
# con los dos puntos, que es un error de sintaxis.
create_role() {
    local role_name="$1" role_password="$2"
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
        -v role_name="$role_name" -v role_password="$role_password" <<-'SQL'
        SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'role_name', :'role_password')
        WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'role_name');
        \gexec
SQL
}

# `melora_owner` es el propietario del esquema (único con permiso de
# ALTER TABLE / DISABLE TRIGGER); `melora_app` y `melora_worker` solo
# necesitan poder conectar y autenticarse aquí. El resto de sus privilegios
# (DML tabla a tabla) los concede cada migración según van llegando las
# tablas, no este script (ADR-0004 §7.1).
create_role "$MELORA_DB_OWNER_USER" "$MELORA_DB_OWNER_PASSWORD"
create_role "$MELORA_DB_APP_USER" "$MELORA_DB_APP_PASSWORD"
create_role "$MELORA_DB_WORKER_USER" "$MELORA_DB_WORKER_PASSWORD"

# `CREATE DATABASE` no admite `IF NOT EXISTS`, de ahí el `WHERE NOT EXISTS`.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v db_name="$MELORA_DB_NAME" -v owner_user="$MELORA_DB_OWNER_USER" <<-'SQL'
    SELECT format('CREATE DATABASE %I OWNER %I', :'db_name', :'owner_user')
    WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db_name');
    \gexec
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v db_name="$MELORA_DB_NAME" -v app_user="$MELORA_DB_APP_USER" \
    -v worker_user="$MELORA_DB_WORKER_USER" <<-'SQL'
    SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db_name', :'app_user');
    \gexec
    SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db_name', :'worker_user');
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
