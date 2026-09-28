"""AT-8: `variant_key` solo puede usar la normalización **congelada**.

`variant_key` es la clave de convergencia de las descargas y parte pública del
contrato (ADR-0001 §3, ADR-0011 §8): **no puede cambiar nunca** para la misma
variante. `normalize_title` y `normalize_name`, en cambio, apuntan a la versión
vigente del normalizador y **van a cambiar** en M11 (extracción de variante,
separación de `feat.`, léxico negativo, `NORMALIZER_VERSION = 2`).

Si `catalog/variant.py` llamara a la versión vigente, el día que M11 la cambie
cambiarían todas las claves ya emitidas para las etiquetas afectadas: la misma
grabación tendría dos identidades de variante y dos jobs que no convergen,
en silencio, y ninguna prueba de M11 tendría motivo para mirar aquí.

### Por qué estática y no de comportamiento

El primer intento de esta prueba sustituía `normalization.normalize_title` en
tiempo de ejecución y comprobaba que la clave no se movía. **Pasaba igual con
el acoplamiento puesto**, porque `variant.py` importa el nombre a su propio
espacio de módulo (`from ... import normalize_title`) y sustituir el atributo
del módulo de origen no toca la referencia ya copiada. Era una comprobación
ciega: aprobaba sin mirar nada, que es exactamente lo que estas pruebas existen
para cazar. El análisis estático sí ve la referencia.
"""

from __future__ import annotations

import ast

from tests.architecture._source_tree import SRC_ROOT

_FROZEN_NORMALIZER = "normalize_v1"
_VERSIONED_NORMALIZERS = frozenset({"normalize_title", "normalize_name"})


def _variant_module() -> ast.Module:
    path = SRC_ROOT / "catalog" / "variant.py"
    assert path.is_file(), f"no existe {path}"
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def test_variant_py_no_menciona_el_normalizador_vigente() -> None:
    tree = _variant_module()

    mentions = sorted(
        {
            node.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Name) and node.id in _VERSIONED_NORMALIZERS
        }
        | {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
            if alias.name in _VERSIONED_NORMALIZERS
        }
    )

    assert not mentions, (
        "catalog/variant.py usa el normalizador vigente "
        f"({', '.join(mentions)}) en vez de {_FROZEN_NORMALIZER}. "
        "variant_key no puede cambiar nunca; la versión vigente sí cambia en M11."
    )


def test_variant_py_usa_la_normalizacion_congelada() -> None:
    """El complemento del anterior: que no mencione la vigente no basta si
    tampoco normaliza. La fórmula de ADR-0001 §3 aplica `normalize` al
    `version_label`, así que la llamada tiene que estar.
    """
    tree = _variant_module()

    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }

    assert _FROZEN_NORMALIZER in called, (
        f"catalog/variant.py no llama a {_FROZEN_NORMALIZER}: la fórmula de "
        "ADR-0001 §3 normaliza `version_label` antes de hashear."
    )
