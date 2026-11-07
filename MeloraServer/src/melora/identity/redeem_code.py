"""Códigos canjeables de un solo uso (ADR-0039 §2, D-331.2).

Módulo puro, sin E/S. Lo usan las invitaciones (M24a-3) y el reset de
contraseña (M24a-4), así que no sabe nada de invitaciones.

Formato: 128 bits de un CSPRNG en base32 Crockford, 26 caracteres. El hash
es SHA-256 del código normalizado y sin sal: con 128 bits de entropía no hay
diccionario que precalcular, y Argon2 solo añadiría coste a cada canje.
"""

import hashlib
import secrets

CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 26
CODE_ENTROPY_BITS = 128
# 26 caracteres x 5 bits = 130 bits: sobran 2 que van a cero (ver encode).
_PADDING_BITS = CODE_LENGTH * 5 - CODE_ENTROPY_BITS

# Tope de lo que se procesa. Cubre un enlace entero con dominio y ruta largos;
# lo que lo supere no puede ser un código ni un enlace nuestro y se descarta
# antes de recorrerlo.
MAX_RAW_INPUT_LENGTH = 512

# Crockford lee las letras que se confunden con cifras como esas cifras.
_ALIASES = str.maketrans({"O": "0", "I": "1", "L": "1"})
_ALPHABET_SET = frozenset(CODE_ALPHABET)
_INVITE_SEGMENT = "/invite/"

# Grupos de 4 y un último de 2 (26 = 6x4 + 2): el grupo de 4 se dicta y se
# copia a mano con menos errores que uno largo, y el resto corto avisa al
# usuario de que el código termina ahí.
_GROUP_SIZE = 4


def encode_bits(value: int) -> str:
    """Codifica un entero de 128 bits en 26 caracteres Crockford.

    Los 2 bits sobrantes se añaden a la derecha, siempre a cero: la
    codificación es determinista y reversible con `decode_bits`.
    """
    if not 0 <= value < (1 << CODE_ENTROPY_BITS):
        raise ValueError("el valor no cabe en 128 bits")
    padded = value << _PADDING_BITS
    return "".join(
        CODE_ALPHABET[(padded >> (5 * position)) & 0x1F]
        for position in range(CODE_LENGTH - 1, -1, -1)
    )


def decode_bits(code: str) -> int:
    """Inverso de `encode_bits` para un código ya normalizado."""
    if len(code) != CODE_LENGTH or not set(code) <= _ALPHABET_SET:
        raise ValueError("no es un código normalizado")
    padded = 0
    for character in code:
        padded = (padded << 5) | CODE_ALPHABET.index(character)
    return padded >> _PADDING_BITS


def generate_code() -> str:
    """Código nuevo: 128 bits de `secrets`, ya normalizado."""
    return encode_bits(secrets.randbits(CODE_ENTROPY_BITS))


def normalize_code(raw: str) -> str | None:
    """Forma canónica de un código escrito por una persona, o None."""
    if len(raw) > MAX_RAW_INPUT_LENGTH:
        return None
    # isascii antes de upper(): ciertas letras no ASCII pasan a ASCII al
    # cambiar de caja (p. ej. 'ı' -> 'I') y colarían un carácter ajeno.
    if not raw.isascii():
        return None
    compact = "".join(
        character for character in raw if character != "-" and not character.isspace()
    )
    normalized = compact.upper().translate(_ALIASES)
    # Cubre también 'U' (Crockford no la usa) y los caracteres de control.
    if len(normalized) != CODE_LENGTH or not set(normalized) <= _ALPHABET_SET:
        return None
    return normalized


def code_hash(normalized: str) -> bytes:
    """SHA-256 (32 bytes) del código ya normalizado."""
    return hashlib.sha256(normalized.encode("ascii")).digest()


def format_code(code: str) -> str:
    """Código normalizado agrupado con guiones, para mostrarlo."""
    return "-".join(
        code[start : start + _GROUP_SIZE] for start in range(0, len(code), _GROUP_SIZE)
    )


def extract_code(raw: str) -> str | None:
    """Normaliza un código suelto o el de un enlace `…/invite/{código}`.

    No se interpreta el dominio: el cliente puede venir de cualquier base
    (p. ej. 10.0.2.2 en el emulador) y la validez la decide el canje, no la URL.
    """
    if len(raw) > MAX_RAW_INPUT_LENGTH:
        return None
    if _INVITE_SEGMENT in raw:
        tail = raw.rsplit(_INVITE_SEGMENT, 1)[1]
        # Consulta y fragmento no forman parte del código.
        raw = tail.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    return normalize_code(raw)
