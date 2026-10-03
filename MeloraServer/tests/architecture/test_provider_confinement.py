"""AT-10: ninguna biblioteca de proveedor se usa fuera de su adaptador.

ADR-0002 §2.1 y §5: *ningún tipo, campo crudo ni excepción del proveedor cruza
la frontera*. Eso es fácil de escribir y fácil de erosionar -- basta un `import
ytmusicapi` en un caso de uso «solo para esta cosa rápida» y la sustitución del
proveedor deja de ser posible sin tocar medio servidor.

La frontera importa aquí más que en otros sitios porque `ytmusicapi` reconstruye
una API interna por ingeniería inversa (ADR-0002 §2, «API interna frágil»):
cuando cambie -- no si --, lo que haya que arreglar tiene que caber en un módulo.

Se analiza con `ast` y no importando, por el mismo motivo que AT-1..AT-3
(`_source_tree.py`): importar un módulo que rompiera el confinamiento ejecutaría
justo el import que la prueba debe detectar.
"""

from __future__ import annotations

from pathlib import Path

from tests.architecture._source_tree import (
    SRC_ROOT,
    imported_top_level_modules,
    is_under,
    iter_python_files,
    parse,
)

PROVIDERS_ROOT = SRC_ROOT / "providers"

#: Bibliotecas que solo pueden aparecer dentro de `providers/`. Por nombre y una
#: a una, nunca por patrón: la exención por patrón fue por donde la auditoría de
#: M4 burló AT-4.
_PROVIDER_LIBRARIES = frozenset({"ytmusicapi"})


def _offending_files(library: str) -> list[Path]:
    return [
        path
        for path in iter_python_files(SRC_ROOT)
        if not is_under(path, PROVIDERS_ROOT)
        and library in imported_top_level_modules(parse(path))
    ]


def test_ninguna_biblioteca_de_proveedor_se_importa_fuera_de_providers() -> None:
    for library in sorted(_PROVIDER_LIBRARIES):
        offenders = sorted(path.relative_to(SRC_ROOT).as_posix() for path in _offending_files(library))
        assert not offenders, (
            f"`{library}` es una biblioteca de proveedor y solo puede vivir dentro de "
            f"`providers/` (ADR-0002 §2.1). La importan: {offenders}"
        )


def test_la_comprobacion_ve_de_verdad_los_modulos() -> None:
    """Sin esto, la de arriba aprueba igual recorriendo cero ficheros.

    Es la lección de las diez comprobaciones ciegas de este proyecto: un bucle
    sobre una lista vacía pasa cualquier `assert` sin haber mirado nada. Se
    exige un suelo de ficheros y se nombra uno que **tiene** que estar fuera de
    `providers/`.
    """
    fuera = [
        path
        for path in iter_python_files(SRC_ROOT)
        if not is_under(path, PROVIDERS_ROOT)
    ]

    assert len(fuera) >= 40, f"solo se han recorrido {len(fuera)} modulos"
    nombres = {path.relative_to(SRC_ROOT).as_posix() for path in fuera}
    assert "platform/config.py" in nombres, "la deteccion no ve los modulos de siempre"
    # Y que `providers/` exista de verdad: si se renombrara, la prueba de arriba
    # pasaria a no eximir a nadie y seguiria en verde por el motivo equivocado.
    assert iter_python_files(PROVIDERS_ROOT), "no hay ningun modulo en providers/"


def test_el_adaptador_si_puede_usar_su_biblioteca() -> None:
    """La contraprueba: la regla exime a `providers/`, no prohíbe la biblioteca.

    Hoy el adaptador recibe el cliente ya construido y no importa `ytmusicapi`
    en absoluto, que es aún mejor: las pruebas corren sin el paquete instalado.
    Cuando el arranque lo construya, ese import vivirá dentro de `providers/` y
    esta regla seguirá cumpliéndose.
    """
    assert not _offending_files("ytmusicapi"), (
        "alguien fuera de providers/ ya importa la biblioteca"
    )
    adaptador = PROVIDERS_ROOT / "youtube_music.py"
    assert adaptador.is_file(), "falta el adaptador que esta regla protege"
