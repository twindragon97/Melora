"""AT-9: todo ajuste que el proceso lee tiene que llegarle en el despliegue.

El fallo que la motiva, encontrado por el owner el 2026-09-30: M6 añadió
`MELORA_ENVIRONMENT` al código y **no** a `docker-compose.yml`. Compose lee
`.env` solo para sustituir dentro de su propio fichero; lo que el proceso recibe
es exactamente lo que diga su bloque `environment:`. Así que la variable no
llegaba nunca, el entorno declarado era siempre `production`, y el subcomando
`melora seed` -- que solo se registra en desarrollo -- no existía. La guarda
hacía lo correcto con la información que tenía; la información no llegaba.

Al comprobar el resto aparecieron **trece más en el mismo estado**: todos los
ajustes añadidos desde M1 -- TTL del access token, ventanas de refresco,
parámetros de Argon2, nombre del servidor, versión mínima de cliente --
documentados en `README.md` y silenciosamente inconfigurables. No se notaba
porque todos tienen valor por defecto en el código: la configuración *parecía*
existir. `MELORA_ENVIRONMENT` fue el primero cuyo no-paso deja una función
entera del producto inalcanzable, y por eso salió a la luz.

### Límite de esta comprobación, dicho explícitamente

Mira los módulos de `_SETTINGS_MODULES`, hoy tres. **Un módulo nuevo que lea
del entorno y no esté en esa lista no lo verá.** Se escribe así, y se dice, en
vez de insinuar una cobertura total que no tiene: la lección de las nueve
comprobaciones ciegas de este proyecto es que una comprobación vale lo que
cubre, no lo que promete su nombre.

Y el límite no era teórico. La revisión de M5b (CR-F2) encontró que
`identity/bootstrap.py` era ya ese tercer módulo: lee seis variables -- las tres
`MELORA_OWNER_*` de la cuenta Owner y la variante `_FILE` de cada una, que
`_read_secret` deriva como `f"{variable_name}_FILE"` --, no declara
`_ENV_PREFIX`, y de las seis compose pasaba tres. La vía `_FILE` es justo la
que usa un despliegue con secretos de Docker para que la contraseña del Owner
no esté en el entorno (ADR-0006 §7, `docs/specifications/m3-login.md`), y en
Docker no hacía nada. Dos cosas hacían falta: que esta prueba lo mire, y que
compose las pase.

Por eso el prefijo es **opcional**: un módulo puede declarar sus nombres como
literales completos, como hace `bootstrap.py`.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.architecture._source_tree import SRC_ROOT

_COMPOSE = SRC_ROOT.parents[1] / "docker-compose.yml"

#: Módulos que leen ajustes del entorno. El `_ENV_PREFIX` es opcional:
#: `bootstrap.py` declara sus nombres como literales completos.
_SETTINGS_MODULES = (
    SRC_ROOT / "platform" / "config.py",
    SRC_ROOT / "identity" / "passwords.py",
    SRC_ROOT / "identity" / "bootstrap.py",
)

#: Nombres que el código **deriva** de otro en tiempo de ejecución, y que por
#: tanto no aparecen como literal en ningún sitio.
#:
#: `identity/bootstrap.py::_read_secret` admite para cada variable su variante
#: `<NOMBRE>_FILE` (ADR-0006 §7), construida con `f"{variable_name}_FILE"`. Un
#: lector de literales no la ve, así que se declara aquí: por su nombre y una a
#: una, nunca por patrón -- la exención por patrón fue por donde la auditoría de
#: M4 burló AT-4.
_DERIVED_FROM_ANOTHER_NAME = frozenset(
    {
        "MELORA_OWNER_USERNAME_FILE",
        "MELORA_OWNER_EMAIL_FILE",
        "MELORA_OWNER_PASSWORD_FILE",
    }
)

#: Nombres que el proceso **no** lee del entorno aunque aparezcan en el fuente.
#:
#: `MELORA_ENV_FILE` solo se menciona en un comentario de `config.py` (describe
#: una ruta alternativa de `.env` que el código no implementa). Se exime por su
#: nombre y con su motivo, nunca con un comodín: la exención por patrón fue por
#: donde la auditoría de M4 burló AT-4.
_NOT_READ_FROM_ENVIRONMENT = frozenset({"MELORA_ENV_FILE"})


def _env_prefix(source: str) -> str | None:
    match = re.search(r'^_ENV_PREFIX = "([A-Z_]+)"', source, re.MULTILINE)
    return match.group(1) if match else None


def _names_read_by_the_process() -> set[str]:
    names: set[str] = set()
    for path in _SETTINGS_MODULES:
        assert path.is_file(), f"no existe {path}"
        source = path.read_text(encoding="utf-8")
        prefix = _env_prefix(source)

        if prefix is not None:
            # `f"{_ENV_PREFIX}NOMBRE"`, la forma de los módulos con prefijo.
            names.update(
                prefix + suffix
                for suffix in re.findall(r'_ENV_PREFIX\}([A-Z0-9_]+)"', source)
            )
        # Literales completos: los que no pasan por el prefijo, y todo
        # `bootstrap.py`.
        names.update(re.findall(r'"(MELORA_[A-Z0-9_]+)"', source))

    names.update(_DERIVED_FROM_ANOTHER_NAME)

    return {
        name
        for name in names
        # El propio valor del prefijo aparece como literal y no es un ajuste.
        if name not in _NOT_READ_FROM_ENVIRONMENT and not name.endswith("_")
    }


def _names_passed_by_compose() -> set[str]:
    assert _COMPOSE.is_file(), f"no existe {_COMPOSE}"
    return set(
        re.findall(r"^\s*(MELORA_[A-Z0-9_]+)\s*:", _COMPOSE.read_text(encoding="utf-8"), re.MULTILINE)
    )


def test_todo_ajuste_leido_por_el_proceso_se_pasa_en_compose() -> None:
    faltan = sorted(_names_read_by_the_process() - _names_passed_by_compose())

    assert not faltan, (
        "estos ajustes los lee el proceso y `docker-compose.yml` no se los "
        f"pasa, así que definirlos en `.env` no hace nada: {faltan}. "
        "Compose lee `.env` solo para sustituir dentro de su propio fichero."
    )


def test_la_comprobacion_ve_de_verdad_los_nombres() -> None:
    """Sin esto, la prueba de arriba aprueba igual con un conjunto vacío.

    Es la lección de las nueve comprobaciones ciegas: un conjunto vacío menos
    otro conjunto es vacío, y eso pasa el `assert` sin haber mirado nada. Se
    exige un suelo de nombres y se nombran tres que **tienen** que estar --
    uno por cada módulo de ajustes, más el que originó esta prueba.
    """
    leidos = _names_read_by_the_process()

    assert len(leidos) >= 20, f"solo se han detectado {len(leidos)} ajustes"
    for esperado in (
        "MELORA_ENVIRONMENT",
        "MELORA_DB_HOST",
        "MELORA_PASSWORD_ARGON2_MEMORY_KIB",
        # Uno por cada módulo, y uno derivado: los dos casos que CR-F2
        # encontró invisibles.
        "MELORA_OWNER_USERNAME",
        "MELORA_OWNER_PASSWORD_FILE",
    ):
        assert esperado in leidos, f"la detección no ve {esperado}"
