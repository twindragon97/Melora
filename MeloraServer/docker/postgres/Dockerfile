# Imagen de PostgreSQL de Melora: la oficial más el envoltorio del punto de entrada
# (genera las contraseñas de los roles y las alinea) y el script que crea roles y base.
# Contexto de construcción: MeloraServer/docker.
FROM postgres:16-alpine

COPY --chmod=0555 postgres/melora-postgres-entrypoint.sh /usr/local/bin/melora-postgres-entrypoint.sh
COPY --chmod=0555 postgres-init/01-init-roles.sh /docker-entrypoint-initdb.d/01-init-roles.sh

ENTRYPOINT ["bash", "/usr/local/bin/melora-postgres-entrypoint.sh"]
CMD ["postgres"]
