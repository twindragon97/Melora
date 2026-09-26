"""`identity/refresh.py`: lógica pura de formato de token, sin base de datos
(M4 §4.1).

Cubre las piezas de dominio que no necesitan una base real: la forma del
token (`"<session_id sin guiones>.<secreto>"`), su hash y el prefijo que usa
el límite de peticiones por sesión (§7.2). La rotación en sí (§4.2-§4.4)
necesita PostgreSQL de verdad -- la atomicidad es justo lo que no se puede
fingir con un motor falso -- y se prueba en
`tests/integration/test_refresh.py`.
"""

from __future__ import annotations

import hashlib
import uuid

from melora.identity.refresh import (
    build_refresh_token,
    generate_refresh_secret,
    hash_refresh_token,
    refresh_token_session_prefix,
)


def test_generate_refresh_secret_tiene_43_caracteres_base64url_sin_relleno() -> None:
    import base64

    secret = generate_refresh_secret()

    assert len(secret) == 43
    assert "=" not in secret
    padded = secret + "=" * (-len(secret) % 4)
    assert len(base64.urlsafe_b64decode(padded)) == 32


def test_generate_refresh_secret_no_repite_valores() -> None:
    secrets_generated = {generate_refresh_secret() for _ in range(1000)}
    assert len(secrets_generated) == 1000


def test_build_refresh_token_tiene_la_forma_session_id_sin_guiones_punto_secreto() -> None:
    session_id = uuid.uuid4()
    secret = "un-secreto-de-prueba"

    token = build_refresh_token(session_id, secret)

    prefix, _, rest = token.partition(".")
    assert prefix == session_id.hex
    assert "-" not in prefix
    assert rest == secret


def test_hash_refresh_token_es_sha256_de_la_cadena_completa() -> None:
    token = "0123456789abcdef0123456789abcdef.un-secreto"
    assert hash_refresh_token(token) == hashlib.sha256(token.encode("ascii")).digest()


def test_hash_refresh_token_distingue_prefijo_de_secreto() -> None:
    """Manipular el prefijo cambia el hash: el prefijo no es la credencial,
    solo la clave de conteo del límite de peticiones (§4.1).
    """
    session_id = uuid.uuid4()
    other_session_id = uuid.uuid4()
    secret = "mismo-secreto"

    assert hash_refresh_token(build_refresh_token(session_id, secret)) != hash_refresh_token(
        build_refresh_token(other_session_id, secret)
    )


def test_refresh_token_session_prefix_devuelve_la_parte_antes_del_punto() -> None:
    session_id = uuid.uuid4()
    token = build_refresh_token(session_id, "cualquier-secreto")

    assert refresh_token_session_prefix(token) == session_id.hex


def test_refresh_token_session_prefix_de_un_token_sin_punto_es_la_cadena_entera() -> None:
    """Un token malformado no autentica nada, pero sigue necesitando una
    clave de conteo -- se agrupa como una sola clave rara, no se rechaza
    antes de tiempo (eso lo decide la validación de forma en la capa HTTP).
    """
    assert refresh_token_session_prefix("sin-punto-alguno") == "sin-punto-alguno"


def test_hash_refresh_token_acepta_cualquier_cadena_sin_reventar() -> None:
    """Regresión del 500 no autenticado encontrado en la revisión de M4.

    El hash usaba `encode("ascii")`. Como el token que llega es una cadena
    arbitraria de quien llama, un solo carácter fuera del rango levantaba
    `UnicodeEncodeError` -- que nadie captura -- y convertía un token mal
    formado en un `500` con traza en el log, en un endpoint público.
    """
    for entrada in ("ñ.abcdef", "ÿ", "", "🎵.abc", ""):
        digest = hash_refresh_token(entrada)
        assert digest == hashlib.sha256(entrada.encode("utf-8")).digest()


def test_hash_refresh_token_no_cambia_para_un_token_legitimo() -> None:
    """Pasar de ASCII a UTF-8 no invalida ningún token ya emitido.

    Todo token legítimo es ASCII, y para esas entradas los dos códecs
    producen los mismos bytes. Sin esto, la corrección anterior habría
    echado a todo el mundo en el despliegue.
    """
    token = build_refresh_token(uuid.uuid4(), generate_refresh_secret())

    assert hash_refresh_token(token) == hashlib.sha256(token.encode("ascii")).digest()
