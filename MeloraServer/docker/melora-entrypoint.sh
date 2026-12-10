#!/bin/sh
# Punto de entrada de las imagenes de Melora: ajusta el usuario `melora` a
# PUID/PGID, deja suyas las carpetas de datos y baja privilegios antes de lanzar
# el comando recibido. Si el contenedor ya arranca sin ser root (`user:` en el
# compose o `--user`), no toca nada y ejecuta el comando tal cual.
set -eu

PROGRAM=melora-entrypoint
# Solo se usa si PUID/PGID llegan vacios.
DEFAULT_ID=999
MAX_ID=2147483647
# Carpetas que solo se re-asignan si son un volumen con nombre de Docker: si son
# un bind del anfitrion, su propietario es del operador y no se toca nunca.
VOLUME_ONLY_PATHS="/data/media /backups"

log() {
    printf '%s: %s\n' "$PROGRAM" "$*" >&2
}

fail() {
    status=$1
    shift
    log "$*"
    exit "$status"
}

if [ "$(id -u)" -ne 0 ]; then
    exec "$@"
fi

# Valida una variable de id (nombre en $1, valor en $2): entero de 1 a MAX_ID.
check_id() {
    case $2 in
        '' | *[!0-9]* | 0*)
            fail 64 "$1 debe ser un entero entre 1 y $MAX_ID, y es '$2'"
            ;;
    esac
    if [ "${#2}" -gt 10 ] || [ "$2" -gt "$MAX_ID" ]; then
        fail 64 "$1 debe ser un entero entre 1 y $MAX_ID, y es '$2'"
    fi
}

requested_uid=${PUID:-}
requested_gid=${PGID:-}
if [ -z "$requested_uid" ] && [ -z "$requested_gid" ]; then
    requested_uid=$DEFAULT_ID
    requested_gid=$DEFAULT_ID
elif [ -z "$requested_uid" ]; then
    requested_uid=$requested_gid
elif [ -z "$requested_gid" ]; then
    requested_gid=$requested_uid
fi
check_id PUID "$requested_uid"
check_id PGID "$requested_gid"
uid=$requested_uid
gid=$requested_gid

# Se reescriben solo las lineas de `melora`; `usermod -u` volveria a asignar el
# propietario de todo el directorio personal (`/app`, que contiene el entorno
# virtual).
rewrite_account_files() {
    scratch_passwd=$(mktemp /etc/passwd.XXXXXX) || return 1
    scratch_group=$(mktemp /etc/group.XXXXXX) || return 1
    sed "s/^melora:\([^:]*\):[0-9]*:[0-9]*:/melora:\1:$uid:$gid:/" /etc/passwd >"$scratch_passwd" || return 1
    sed "s/^melora:\([^:]*\):[0-9]*:/melora:\1:$gid:/" /etc/group >"$scratch_group" || return 1
    chmod 644 "$scratch_passwd" "$scratch_group" || return 1
    mv "$scratch_passwd" /etc/passwd || return 1
    mv "$scratch_group" /etc/group || return 1
}

if ! grep -q '^melora:' /etc/passwd || ! grep -q '^melora:' /etc/group; then
    fail 78 "falta la cuenta melora en /etc/passwd o /etc/group: la imagen esta mal construida"
fi

if [ "$(id -u melora)" != "$uid" ] || [ "$(id -g melora)" != "$gid" ]; then
    if ! rewrite_account_files; then
        rm -f /etc/passwd.?????? /etc/group.??????
        fail 78 "no se puede ajustar el usuario melora a $uid:$gid; arranca el contenedor con user: \"$uid:$gid\" en el compose"
    fi
    log "usuario melora ajustado a $uid:$gid"
fi

# Rellena mount_found (yes, no, unknown), mount_root y mount_opts para la ruta $1.
mount_of() {
    mount_found=no
    mount_root=
    mount_opts=
    if [ ! -r /proc/self/mountinfo ]; then
        mount_found=unknown
        return 0
    fi
    while read -r _ _ _ candidate_root candidate_point candidate_opts _; do
        if [ "$candidate_point" = "$1" ]; then
            mount_found=yes
            mount_root=$candidate_root
            mount_opts=$candidate_opts
        fi
    done </proc/self/mountinfo
}

claim_tree() {
    tree_root=$1
    if [ "$(stat -c %u:%g "$tree_root")" = "$uid:$gid" ]; then
        return 0
    fi
    log "ajustando propietario de $tree_root a $uid:$gid"
    entries=$(find "$tree_root" -xdev -mindepth 1 \( ! -user "$uid" -o ! -group "$gid" \) -print 2>/dev/null | wc -l)
    if ! find "$tree_root" -xdev -mindepth 1 \( ! -user "$uid" -o ! -group "$gid" \) -execdir chown -h "$uid:$gid" {} + ||
        ! chown -h "$uid:$gid" "$tree_root"; then
        fail 78 "no se puede asignar $tree_root a $uid:$gid; arranca el contenedor con user: \"$uid:$gid\" en el compose y deja la carpeta con ese propietario"
    fi
    log "propietario de $tree_root ajustado: $((entries + 1)) entradas"
}

# Una carpeta del anfitrion que Docker crea al montarla nace de root. Si esta
# vacia (ni siquiera entradas ocultas) y es de root, se le asigna solo la raiz al
# usuario elegido para que la comprobacion de acceso posterior no falle en una
# instalacion limpia. Nunca es recursivo, no cambia el modo y no hace nada si la
# carpeta tiene contenido o es de otro usuario.
claim_empty_root() {
    [ "$(stat -c %u "$1")" = "0" ] || return 0
    # Si find falla, su salida vacia no prueba que la carpeta este vacia: no se reclama.
    if ! first_entry=$(find "$1" -mindepth 1 -maxdepth 1 -print -quit); then
        log "no se puede leer la carpeta $1; no se reclama"
        return 0
    fi
    if [ -n "$first_entry" ]; then
        return 0
    fi
    if chown "$uid:$gid" "$1"; then
        log "carpeta vacia del anfitrion $1: propietario 0:0 -> $uid:$gid"
    else
        log "no se puede asignar la carpeta vacia $1 a $uid:$gid"
    fi
}

# Zona de trabajo del contenedor: se vacia en cada arranque, asi que no se
# recorre ni se reasigna su contenido; solo la raiz queda del usuario elegido.
# Por eso no debe montarse ahi una carpeta del anfitrion con contenido que se
# quiera conservar.
reset_scratch() {
    [ -d "$1" ] || return 0
    if ! find "$1" -xdev -mindepth 1 -delete || ! chown -h "$uid:$gid" "$1"; then
        fail 78 "no se puede preparar $1 para $uid:$gid; arranca el contenedor con user: \"$uid:$gid\" en el compose"
    fi
}

# Las carpetas que se reasignan las fija este script segun el comando, no el
# entorno: una variable de entorno no puede ampliar la lista.
owned_paths=
empty_root_paths=
scratch_path=
case "${1:-} ${2:-}" in
    "melora api")
        owned_paths="/data/artwork /data/cache /data/instance /keyring /backups"
        empty_root_paths="/backups"
        scratch_path=/data/tmp
        ;;
    "melora worker")
        owned_paths="/data/toolchain /data/cache /data/media"
        empty_root_paths="/data/media"
        scratch_path=/data/tmp
        ;;
    "melora restore")
        owned_paths="/data/artwork /data/instance /data/media"
        empty_root_paths="/data/media"
        ;;
esac

for owned_path in $owned_paths; do
    [ -e "$owned_path" ] || continue
    mount_of "$owned_path"
    case ",$mount_opts," in
        *,ro,*)
            log "$owned_path esta montada en solo lectura: no se toca"
            continue
            ;;
    esac
    case " $VOLUME_ONLY_PATHS " in
        *" $owned_path "*)
            case $mount_found in
                unknown)
                    log "no se puede leer la tabla de montajes: $owned_path no se toca"
                    continue
                    ;;
                yes)
                    case $mount_root in
                        */volumes/*/_data) ;;
                        *)
                            log "$owned_path es una carpeta del anfitrion: no se toca"
                            case " $empty_root_paths " in
                                *" $owned_path "*) claim_empty_root "$owned_path" ;;
                            esac
                            continue
                            ;;
                    esac
                    ;;
            esac
            ;;
    esac
    claim_tree "$owned_path"
done

if [ -n "$scratch_path" ]; then
    reset_scratch "$scratch_path"
fi

# Docker deja HOME=/root y `setpriv` lo conserva: libpq y las herramientas
# buscan su configuracion en el home del usuario, que debe ser el de `melora`.
HOME=$(getent passwd melora | cut -d: -f6)
export HOME

exec setpriv --reuid="$uid" --regid="$gid" --init-groups --no-new-privs \
    --inh-caps=-all --bounding-set=-all -- "$@"
