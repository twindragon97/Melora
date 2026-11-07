"""Reglas de forma de una cuenta: nombre de usuario y correo.

Se extraen aquí porque **hay dos caminos por los que nace un usuario** y las
reglas tienen que ser las mismas en los dos: el arranque del Owner
(`identity/bootstrap.py`, M3) y el comando de creación de usuarios
(`identity/user_provisioning.py`, M5). Dos copias de la misma regla no
divergen el día que se escriben: divergen el día que alguien arregla una.

Lo que **no** vive aquí son los mensajes de error completos. Cada llamador
dice de dónde venía el dato -- el arranque nombra la variable de entorno, el
comando nombra la opción -- y ese contexto es la mitad de lo que hace útil un
mensaje. Aquí solo está la parte que describe la regla.

La política de contraseñas no está aquí: vive en `identity/passwords.py`
junto al hasheo, porque necesita la lista de contraseñas comunes y el nombre
de la instancia.
"""

from __future__ import annotations

import re
import unicodedata

USERNAME_MAX_LENGTH = 64
EMAIL_MAX_LENGTH = 254
DISPLAY_NAME_MAX_LENGTH = 64

# Cc (control), Cf (formato: ancho cero, marcas bidi), Zl y Zp (separadores de línea y párrafo): nada de
# eso se ve, y dos nombres distintos acabarían iguales en pantalla.
_FORBIDDEN_DISPLAY_NAME_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})

_USERNAME_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")


class InvalidAccountFieldError(ValueError):
    """Un nombre de usuario o un correo que no cumple su forma.

    El mensaje describe **la regla**, no el origen del dato, para que quien
    llama pueda anteponer el suyo sin que la frase quede duplicada.
    """


def validate_username(username: str) -> None:
    """Forma del nombre de usuario, tal y como la fijó M3.

    Sin espacios y con un alfabeto cerrado: el nombre de usuario se compara
    sin distinguir mayúsculas (`ux_app_user_username` es sobre
    `lower(username)`), y admitir espacios o caracteres invisibles haría que
    dos cuentas distintas se vieran iguales en pantalla.

    **No recorta.** Quien llama decide si recortar antes: el endpoint HTTP lo
    hace y el comando de consola también. El mensaje decía "tras recortar
    espacios" y era mentira -- lo señaló la revisión de M5 --, y una regla
    que describe mal lo que hace es peor que una regla estricta.
    """
    if not (1 <= len(username) <= USERNAME_MAX_LENGTH):
        raise InvalidAccountFieldError(
            f"debe tener entre 1 y {USERNAME_MAX_LENGTH} caracteres."
        )
    if not _USERNAME_PATTERN.fullmatch(username):
        raise InvalidAccountFieldError(
            "solo admite letras, dígitos, `.`, `_` y `-`, sin espacios."
        )
    if username.isdigit():
        raise InvalidAccountFieldError("no puede ser solo dígitos.")


def validate_display_name(display_name: str) -> None:
    """Nombre para mostrar, ya recortado por quien llama (como `validate_username`, no recorta)."""
    if not (1 <= len(display_name) <= DISPLAY_NAME_MAX_LENGTH):
        raise InvalidAccountFieldError(
            f"debe tener entre 1 y {DISPLAY_NAME_MAX_LENGTH} caracteres."
        )
    if any(
        unicodedata.category(character) in _FORBIDDEN_DISPLAY_NAME_CATEGORIES
        for character in display_name
    ):
        raise InvalidAccountFieldError("no puede contener caracteres de control o invisibles.")


def validate_email(email: str) -> None:
    """Comprobación deliberadamente mínima.

    No se valida contra una gramática de correo completa a propósito: en v1 no
    hay SMTP (D-75), así que el correo no se usa para enviar nada y una
    validación estricta solo serviría para rechazar direcciones válidas y
    raras. Lo que se comprueba es que tenga la forma que una persona espera
    ver.
    """
    if len(email) > EMAIL_MAX_LENGTH:
        raise InvalidAccountFieldError(f"supera los {EMAIL_MAX_LENGTH} caracteres.")
    if email.count("@") != 1:
        raise InvalidAccountFieldError("debe contener exactamente un `@`.")
    local_part, _, domain_part = email.partition("@")
    if not local_part or not domain_part:
        raise InvalidAccountFieldError(
            "debe tener una parte local y un dominio no vacíos."
        )
