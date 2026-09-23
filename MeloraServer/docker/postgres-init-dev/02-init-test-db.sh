#!/usr/bin/env bash
set -euo pipefail

# Base de datos para la batería de pruebas. **Solo desarrollo**: la monta
# `docker-compose.dev.yml` en `/dev-init`, y se ejecuta a mano una vez:
#
#   docker compose exec postgres bash /dev-init/02-init-test-db.sh
#
# Existe separada de la base de desarrollo para que `pytest` pueda aplicar
# migraciones, simular esquemas desalineados y empezar siempre del mismo
# sitio, sin tocar lo que estés probando a mano en la otra. Es idempotente.

: "${MELORA_TEST_DB_NAME:?falta MELORA_TEST_DB_NAME}"
: "${MELORA_DB_OWNER_USER:?falta MELORA_DB_OWNER_USER}"
: "${MELORA_DB_APP_USER:?falta MELORA_DB_APP_USER}"
: "${MELORA_DB_WORKER_USER:?falta MELORA_DB_WORKER_USER}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v db_name="$MELORA_TEST_DB_NAME" -v owner_user="$MELORA_DB_OWNER_USER" <<-'SQL'
    SELECT format('CREATE DATABASE %I OWNER %I', :'db_name', :'owner_user')
    WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db_name');
    \gexec
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v db_name="$MELORA_TEST_DB_NAME" -v app_user="$MELORA_DB_APP_USER" \
    -v worker_user="$MELORA_DB_WORKER_USER" <<-'SQL'
    SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db_name', :'app_user');
    \gexec
    SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db_name', :'worker_user');
    \gexec
SQL
