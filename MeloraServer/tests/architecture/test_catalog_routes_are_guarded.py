"""Las tres rutas de catálogo **están** en el registro que recorren AT-4/6/7.

AT-4, AT-6 y AT-7 recorren las rutas de la app y afirman que no hay
violaciones. Eso es necesario y no es suficiente: **una ruta que no está
registrada no puede violar nada**, así que "cero violaciones" se cumple igual
de bien con la app vacía. Es la forma más pura del defecto que este proyecto
lleva siete veces cazando -- una comprobación que aprueba porque no está
mirando nada -- y la auditoría de seguridad de M6 lo dejó como su único punto
abierto sobre estas rutas: no pudo confirmar que aparecieran en el registro
recorrido.

Aquí se confirma nombrándolas. Si mañana alguien dejara de registrar el router
de catálogo, AT-4 seguiría en verde y esta prueba se pondría roja.

**Se recorre con `walk_routes`, la misma maquinaria que usan las tres
comprobaciones**, y no con un recorrido propio de `app.routes`. La primera
versión de esta prueba filtraba por `isinstance(route, APIRoute)` sobre
`app.routes` y encontraba **cero rutas**: en esta versión de FastAPI los
routers incluidos aparecen como `_IncludedRouter`, no como `APIRoute`. Es
decir, la prueba que iba a comprobar que nada estaba ciego estuvo ciega
durante su primera ejecución. Afirmar sobre un registro distinto del que
recorre la comprobación real no demuestra nada sobre la comprobación real.
"""

from __future__ import annotations

from melora.interfaces.http._route_registry import AuditedRoute, walk_routes
from melora.interfaces.http.app import create_app
from melora.interfaces.http.capability import CAPABILITY_MARKER, SESSION_ONLY

_EXPECTED_CATALOG_PATHS = {
    "/api/v1/artists",
    "/api/v1/artists/{artist_id}",
    "/api/v1/albums/{album_id}",
}


def _audited_paths() -> dict[str, object]:
    """Camino -> capacidad declarada, tal y como lo ve el registro auditado."""
    app = create_app()
    declared: dict[str, object] = {}
    for item in walk_routes(app.routes, ""):
        if not isinstance(item, AuditedRoute):
            continue
        extra = getattr(item.route, "openapi_extra", None) or {}
        declared[item.path] = extra.get(CAPABILITY_MARKER)
    return declared


def test_las_tres_rutas_de_catalogo_estan_en_el_registro_auditado() -> None:
    declared = _audited_paths()
    missing = sorted(_EXPECTED_CATALOG_PATHS - set(declared))

    assert not missing, (
        "estas rutas de catálogo no están en el registro que recorren "
        f"AT-4/AT-6/AT-7: {missing}. Con la ruta ausente esas tres "
        "comprobaciones siguen en verde sin haber mirado nada."
    )


def test_las_tres_declaran_session_only_y_no_un_permiso() -> None:
    """Y declaran exactamente `session-only`, no "alguna" capacidad.

    Leer el catálogo no exige ninguno de los 25 permisos congelados (ADR-0006
    §1 no tiene `catalog.read`). Si alguien le pusiera un permiso encima, la
    ruta dejaría de funcionar para las cuentas que hoy la leen, y la prueba de
    AT-4 no lo notaría: para ella, declarar un permiso también es declarar.
    """
    declared = _audited_paths()

    for path in sorted(_EXPECTED_CATALOG_PATHS):
        assert declared[path] == SESSION_ONLY, (
            f"{path} declara {declared[path]!r} en vez de {SESSION_ONLY!r}."
        )
