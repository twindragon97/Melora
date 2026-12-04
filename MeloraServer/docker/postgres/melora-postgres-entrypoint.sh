#!/usr/bin/env bash
set -Eeuo pipefail

# Envoltorio del punto de entrada oficial de `postgres`. Cuando la orden arranca
# el servidor (`postgres ...`, igual que decide el oficial), en cada arranque:
#   1. genera, si faltan, las contraseñas internas de la base (un fichero por rol);
#   2. si el volumen de datos ya existe, alinea los roles con esos ficheros
#      (creando los que falten) con un servidor temporal sin red;
#   3. cede el control al `docker-entrypoint.sh` oficial.
# Con cualquier otra orden (`psql`, `bash`, `postgres --version`...) no toca nada
# y cede el control directamente: así un `docker compose run` no puede levantar un
# segundo servidor sobre un volumen que usa el servicio en marcha.
#
# Ficheros: `${MELORA_DB_SECRETS_DIR:-/run/melora/db}/<rol>/password`, con <rol> =
# superuser, owner, app, worker o backup. Nunca se regenera uno que ya tenga
# contenido. Una variable `MELORA_DB_<ROL>_PASSWORD` (o POSTGRES_PASSWORD) definida
# y no vacía gana sobre el fichero de su rol, y entonces no se genera ninguno.
# Si el directorio de secretos es de sólo lectura y los ficheros ya están, se usan
# tal cual.
#
# Ninguna contraseña pasa por `argv`, ni se imprime: los ficheros se escriben desde
# una tubería con `umask` restrictivo, y quien las aplica es `01-init-roles.sh`,
# que las lee desde psql. Sobre un volumen ya creado, las variables
# `MELORA_DB_*_PASSWORD` y `POSTGRES_PASSWORD` se retiran del entorno antes de ceder
# el control, para que no queden legibles en el entorno del servidor definitivo; en
# el primer arranque las necesita el script de inicialización del oficial y se
# conservan. Si la del superusuario viene de fichero, el oficial la vuelve a
# exportar en cada arranque y desde aquí no se puede evitar.

SECRETS_DIR="${MELORA_DB_SECRETS_DIR:-/run/melora/db}"
OFFICIAL_ENTRYPOINT=/usr/local/bin/docker-entrypoint.sh
ROLES_SCRIPT="${MELORA_ROLES_SCRIPT:-/docker-entrypoint-initdb.d/01-init-roles.sh}"
export PGDATA="${PGDATA:-/var/lib/postgresql/data}"
export POSTGRES_USER="${POSTGRES_USER:-postgres}"

declare -A PASSWORD_VARIABLE=(
    [superuser]=POSTGRES_PASSWORD
    [owner]=MELORA_DB_OWNER_PASSWORD
    [app]=MELORA_DB_APP_PASSWORD
    [worker]=MELORA_DB_WORKER_PASSWORD
    [backup]=MELORA_DB_BACKUP_PASSWORD
)
ROLE_NAMES=(superuser owner app worker backup)

# La condición del oficial para preparar el entorno (la orden es `postgres` y no se
# pide ayuda ni versión), más `-C`, que consulta un valor sin arrancar el servidor.
should_prepare_server() {
    local argument
    if [ "${1:-}" != postgres ]; then
        return 1
    fi
    for argument in "$@"; do
        case "$argument" in
            -'?' | --help | --describe-config | -V | --version | -C) return 1 ;;
        esac
    done
    return 0
}

# Devuelve 0 si la variable cuyo nombre se pasa tiene valor. La traza (`bash -x`,
# `SHELLOPTS=xtrace`) se apaga dentro: `${!nombre}` se imprimiría expandido.
variable_has_value() {
    local variable_name="$1" trace_on=0 has_value=1
    case $- in *x*) trace_on=1 ;; esac
    { set +x; } 2>/dev/null
    if [ -n "${!variable_name:-}" ]; then
        has_value=0
    fi
    if [ "$trace_on" = 1 ]; then
        set -x
    fi
    return "$has_value"
}

# Crea el directorio si falta y le da 0755 si se puede escribir en él: un montaje
# de sólo lectura con los ficheros ya puestos no debe tumbar el arranque.
prepare_directory() {
    local directory="$1"
    if [ ! -d "$directory" ]; then
        mkdir -p "$directory"
    fi
    if [ -w "$directory" ]; then
        chmod 0755 "$directory"
    fi
}

# 32 bytes aleatorios en hexadecimal, sin salto de línea. Se escribe a un
# temporal del mismo directorio y se renombra, para que nadie lea un fichero a medias.
generate_password_file() {
    local role="$1" directory password_file temporary
    directory="${SECRETS_DIR}/${role}"
    password_file="${directory}/password"
    prepare_directory "$directory"
    if [ -w "$directory" ]; then
        # Restos de un arranque que murió entre crear el temporal y renombrarlo.
        find "$directory" -maxdepth 1 -name '.password.*' -mmin +1 -delete
    fi
    if grep -q '[^[:space:]]' "$password_file" 2>/dev/null; then
        return
    fi
    if [ ! -w "$directory" ]; then
        echo "error: ${password_file} no existe o está vacío y ${directory} no es escribible" >&2
        exit 1
    fi
    temporary="$(umask 077 && mktemp "${directory}/.password.XXXXXX")"
    head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$temporary"
    chmod 0444 "$temporary"
    mv -f "$temporary" "$password_file"
    echo "contraseña de ${role}: generada"
}

ensure_password_files() {
    local role variable_name
    for role in "${ROLE_NAMES[@]}"; do
        variable_name="${PASSWORD_VARIABLE[$role]}"
        if variable_has_value "$variable_name"; then
            continue
        fi
        if [ "$role" = superuser ] && [ -n "${POSTGRES_PASSWORD_FILE:-}" ]; then
            continue
        fi
        generate_password_file "$role"
    done
    if ! variable_has_value POSTGRES_PASSWORD && [ -z "${POSTGRES_PASSWORD_FILE:-}" ]; then
        export POSTGRES_PASSWORD_FILE="${SECRETS_DIR}/superuser/password"
    fi
}

socket_directory=""
temporary_server_running=0

stop_temporary_server() {
    local pending
    pending="$(jobs -p)"
    if [ -n "$pending" ]; then
        kill $pending 2> /dev/null || true
    fi
    if [ "$temporary_server_running" = 1 ]; then
        temporary_server_running=0
        gosu postgres pg_ctl -D "$PGDATA" -m fast -w stop > /dev/null 2>&1 || true
    fi
    if [ -n "$socket_directory" ]; then
        rm -rf "$socket_directory"
    fi
}

# Ejecuta la orden en segundo plano y espera: así un TERM de `docker stop` se
# atiende en el momento y no cuando la orden termine.
run_interruptible() {
    "$@" &
    wait "$!"
}

# Servidor temporal solo por socket, en un directorio propio: el healthcheck
# consulta el socket por defecto, así que no da el servicio por sano mientras se alinea.
align_roles_with_files() {
    local official_functions="source ${OFFICIAL_ENTRYPOINT}"
    trap stop_temporary_server EXIT
    trap 'exit 143' TERM INT
    # Deja PGDATA y /var/run/postgresql con el propietario que espera el servidor.
    bash -c "${official_functions}; docker_create_db_directories"
    socket_directory="$(mktemp -d)"
    chown postgres "$socket_directory"
    chmod 0700 "$socket_directory"

    temporary_server_running=1
    run_interruptible gosu postgres bash -c \
        "${official_functions}; docker_temp_server_start postgres -c unix_socket_directories=\"\$1\"" \
        melora-align "$socket_directory" > /dev/null

    if ! run_interruptible gosu postgres psql -X -w -h "$socket_directory" -U "$POSTGRES_USER" -d postgres -tAc 'SELECT 1' > /dev/null; then
        echo "error: el socket local de PostgreSQL no admite al superusuario '${POSTGRES_USER}' sin contraseña." >&2
        echo "Causas posibles: pg_hba.conf no permite 'trust' o 'peer' por socket local, o ese rol no existe en el clúster (revisa POSTGRES_USER)." >&2
        echo "Sin eso no se pueden alinear las contraseñas de los roles con sus ficheros." >&2
        exit 1
    fi

    run_interruptible gosu postgres env PGHOST="$socket_directory" MELORA_ROLES_ALIGN=1 bash "$ROLES_SCRIPT"
    stop_temporary_server
    trap - EXIT TERM INT
}

if [ "$#" -eq 0 ]; then
    set -- postgres
fi
# Igual que el oficial: un primer argumento que empieza por `-` son opciones de postgres.
if [ "${1:0:1}" = '-' ]; then
    set -- postgres "$@"
fi

if should_prepare_server "$@"; then
    prepare_directory "$SECRETS_DIR"
    ensure_password_files
    if [ -s "${PGDATA}/PG_VERSION" ]; then
        align_roles_with_files
        # Ya alineado y sin script de inicialización por delante: no hacen falta.
        unset MELORA_DB_OWNER_PASSWORD MELORA_DB_APP_PASSWORD \
            MELORA_DB_WORKER_PASSWORD MELORA_DB_BACKUP_PASSWORD POSTGRES_PASSWORD
    fi
fi
exec "$OFFICIAL_ENTRYPOINT" "$@"
