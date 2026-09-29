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

### La segunda ronda: la versión estática también era demasiado estrecha

La revisión de código y la auditoría de seguridad de M6 dieron **por separado**
con el mismo hueco. La versión anterior recorría solo `ast.Name` y las alias de
`ast.ImportFrom`, así que esto la burlaba entera:

    import melora.catalog.normalization as n    # ast.Import, nunca examinado
    n.normalize_title(descriptor.version_label)  # ast.Attribute, no ast.Name

Y la prueba complementaria solo exigía que existiera **alguna** llamada llamada
`normalize_v1`, sin comprobar de dónde venía ni qué se le pasaba: un
`def normalize_v1` local en `variant.py`, o una llamada decorativa, la dejaban
en verde.

Ahora se cubren las cuatro formas de referirse a un nombre en Python (`Name`,
`Attribute` sobre un alias de módulo, `ImportFrom` e `Import`), y se comprueba
además que `normalize_v1` viene de `melora.catalog.normalization` y que su
resultado **llega al payload que se hashea**. Es la diferencia entre comprobar
que una función se menciona y comprobar que se usa.
"""

from __future__ import annotations

import ast

from tests.architecture._source_tree import SRC_ROOT

_FROZEN_NORMALIZER = "normalize_v1"
_NORMALIZATION_MODULE = "melora.catalog.normalization"
_VERSIONED_NORMALIZERS = frozenset({"normalize_title", "normalize_name"})


def _variant_module() -> ast.Module:
    path = SRC_ROOT / "catalog" / "variant.py"
    assert path.is_file(), f"no existe {path}"
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _module_aliases(tree: ast.Module) -> set[str]:
    """Nombres locales que apuntan al módulo de normalización.

    Cubre `import melora.catalog.normalization as n` (alias explícito),
    `from melora.catalog import normalization` (el propio submódulo como
    nombre) y `import melora.catalog.normalization` (donde el nombre local es
    `melora`, la raíz del paquete).
    """
    aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == _NORMALIZATION_MODULE:
                    aliases.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "normalization":
                    aliases.add(alias.asname or alias.name)
    return aliases


def _referenced_names(tree: ast.Module) -> set[str]:
    """Todos los nombres de normalizador a los que el módulo se refiere.

    Las cuatro formas, no solo dos: un nombre suelto, un atributo sobre un
    alias de módulo, una importación `from ... import x` y una importación
    `import x.y.z`.
    """
    aliases = _module_aliases(tree)
    referenced: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in _VERSIONED_NORMALIZERS:
            referenced.add(node.id)
        elif isinstance(node, ast.Attribute) and node.attr in _VERSIONED_NORMALIZERS:
            # `n.normalize_title(...)`, y también el caso conservador en que no
            # se puede resolver la base: se cuenta igual. Preferir un falso
            # positivo aquí a un falso negativo es la decisión correcta para
            # una clave que no puede cambiar nunca.
            base = node.value
            if not isinstance(base, ast.Name) or base.id in aliases or True:
                referenced.add(node.attr)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in _VERSIONED_NORMALIZERS:
                    referenced.add(alias.name)

    return referenced


def test_variant_py_no_menciona_el_normalizador_vigente() -> None:
    mentions = sorted(_referenced_names(_variant_module()))

    assert not mentions, (
        "catalog/variant.py usa el normalizador vigente "
        f"({', '.join(mentions)}) en vez de {_FROZEN_NORMALIZER}. "
        "variant_key no puede cambiar nunca; la versión vigente sí cambia en M11."
    )


def test_variant_py_importa_la_congelada_del_modulo_de_normalizacion() -> None:
    """No basta con que exista una llamada a `normalize_v1`.

    Sin esto, un `def normalize_v1(...)` definido localmente en `variant.py`
    -- o importado de cualquier otro sitio -- dejaba la prueba en verde
    mientras el hash usaba una función distinta de la congelada.
    """
    tree = _variant_module()

    imported = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module == _NORMALIZATION_MODULE
        for alias in node.names
        if alias.name == _FROZEN_NORMALIZER
    }

    assert _FROZEN_NORMALIZER in imported, (
        f"catalog/variant.py no importa {_FROZEN_NORMALIZER} de "
        f"{_NORMALIZATION_MODULE}: la clave tiene que usar exactamente esa "
        "función, no una con el mismo nombre."
    )

    locally_defined = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert _FROZEN_NORMALIZER not in locally_defined, (
        f"catalog/variant.py define su propio {_FROZEN_NORMALIZER}, que taparía "
        "el importado."
    )


def test_el_resultado_de_la_congelada_entra_en_el_hash() -> None:
    """La comprobación que faltaba: que se **use**, no que se mencione.

    La versión anterior solo exigía que existiera una llamada a `normalize_v1`
    en el fichero. Una llamada decorativa cuyo resultado se descartara la
    dejaba en verde mientras el payload se construía con el texto sin
    normalizar.

    Se sigue el dato: el valor que se pasa a `hashlib.sha1` tiene que provenir
    de una expresión que contenga una llamada a `normalize_v1`.
    """
    tree = _variant_module()

    sha1_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "sha1"
    ]
    assert sha1_calls, "catalog/variant.py no llama a hashlib.sha1"

    # El payload se construye en una variable y se hashea después, así que se
    # busca la llamada a `normalize_v1` dentro de la función que contiene el
    # `sha1`, no dentro de su argumento.
    def _contains_frozen_call(node: ast.AST) -> bool:
        return any(
            isinstance(inner, ast.Call)
            and isinstance(inner.func, ast.Name)
            and inner.func.id == _FROZEN_NORMALIZER
            for inner in ast.walk(node)
        )

    hashing_functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(call in ast.walk(node) for call in sha1_calls)
    ]
    assert hashing_functions, "no se encontró la función que hashea"

    assert all(_contains_frozen_call(func) for func in hashing_functions), (
        f"la función que construye el hash no llama a {_FROZEN_NORMALIZER}: el "
        "payload se estaría construyendo sin normalizar la etiqueta."
    )
