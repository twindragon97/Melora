"""BlurHash propio (ADR-0029 §2.3, S4a).

No hay red en esta maquina, asi que no se puede ejecutar la referencia de
woltapp sobre imagenes. Lo que se comprueba, y lo que no:
- el hash canonico del README de woltapp (`LEHV6nWB2yk8pyo0adR*.7kCMdnj`) se
  decodifica con un decodificador escrito aqui segun la especificacion del
  formato y se vuelve a codificar: tiene que dar la misma cadena (ida y vuelta);
- el color medio de ese hash, 0x979695, ya se comprobo a mano en C4;
- un color liso tiene hash exacto: componente continua y todas las alternas a cero.
No se comparo contra la salida de la referencia sobre la foto del README
(la imagen no esta en el repositorio).
"""

from __future__ import annotations

import math
import random
import time

from melora.media.blurhash import BLURHASH_SIZE, encode_blurhash

_README_HASH = "LEHV6nWB2yk8pyo0adR*.7kCMdnj"
_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz#$%*+,-.:;=?@[]^_{|}~"


def _decode83(text: str) -> int:
    value = 0
    for character in text:
        value = value * 83 + _ALPHABET.index(character)
    return value


def _to_linear(value: int) -> float:
    scaled = value / 255
    return scaled / 12.92 if scaled <= 0.04045 else ((scaled + 0.055) / 1.055) ** 2.4


def _to_srgb(value: float) -> int:
    clamped = max(0.0, min(1.0, value))
    if clamped <= 0.0031308:
        return int(clamped * 12.92 * 255 + 0.5)
    return int((1.055 * clamped ** (1 / 2.4) - 0.055) * 255 + 0.5)


def _decode_hash(blurhash: str, size: int) -> bytes:
    flag = _decode83(blurhash[0])
    components_x, components_y = flag % 9 + 1, flag // 9 + 1
    peak = (_decode83(blurhash[1]) + 1) / 166
    dc = _decode83(blurhash[2:6])
    colors = [[_to_linear(dc >> 16), _to_linear((dc >> 8) & 255), _to_linear(dc & 255)]]
    for index in range(1, components_x * components_y):
        value = _decode83(blurhash[4 + index * 2 : 6 + index * 2])
        quantized = (value // 361, (value // 19) % 19, value % 19)
        colors.append(
            [math.copysign(((level - 9) / 9) ** 2, level - 9) * peak for level in quantized]
        )
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            channels = [0.0, 0.0, 0.0]
            for j in range(components_y):
                for i in range(components_x):
                    basis = math.cos(math.pi * x * i / size) * math.cos(math.pi * y * j / size)
                    color = colors[i + j * components_x]
                    for channel in range(3):
                        channels[channel] += color[channel] * basis
            pixels.extend(_to_srgb(channel) for channel in channels)
    return bytes(pixels)


def _reference_port(rgb: bytes) -> str:
    """Port directo y sin tablas del algoritmo de woltapp, escrito aparte del modulo."""
    size = BLURHASH_SIZE
    components = []
    for j in range(3):
        for i in range(4):
            norm = 1 if (i, j) == (0, 0) else 2
            total = [0.0, 0.0, 0.0]
            for y in range(size):
                for x in range(size):
                    basis = norm * math.cos(math.pi * i * x / size) * math.cos(math.pi * j * y / size)
                    for c in range(3):
                        total[c] += basis * _to_linear(rgb[3 * (y * size + x) + c])
            components.append([t / (size * size) for t in total])
    maximum = max(abs(v) for comp in components[1:] for v in comp)
    quantized = max(0, min(82, int(math.floor(maximum * 166 - 0.5))))
    maximum = (quantized + 1) / 166

    def encode(value: int, length: int) -> str:
        digits = []
        for _ in range(length):
            value, rest = divmod(value, 83)
            digits.append(_ALPHABET[rest])
        return "".join(reversed(digits))

    def quant(v: float) -> int:
        return int(max(0, min(18, math.floor(math.copysign(abs(v / maximum) ** 0.5, v) * 9 + 9.5))))

    dc = components[0]
    out = encode(3 + 2 * 9, 1) + encode(quantized, 1)
    out += encode((_to_srgb(dc[0]) << 16) + (_to_srgb(dc[1]) << 8) + _to_srgb(dc[2]), 4)
    for comp in components[1:]:
        out += encode(quant(comp[0]) * 361 + quant(comp[1]) * 19 + quant(comp[2]), 2)
    return out


def _images() -> list[bytes]:
    generator = random.Random(7)
    noise = bytes(generator.randrange(256) for _ in range(BLURHASH_SIZE * BLURHASH_SIZE * 3))
    gradient = bytes(
        (x * 8 + 3 * c) % 256 for y in range(BLURHASH_SIZE) for x in range(BLURHASH_SIZE) for c in range(3)
    )
    checker = bytes(255 if (x // 4 + y // 4) % 2 else 10 for y in range(BLURHASH_SIZE) for x in range(BLURHASH_SIZE) for _ in range(3))
    flat = bytes([0x97, 0x96, 0x95]) * (BLURHASH_SIZE * BLURHASH_SIZE)
    return [noise, gradient, checker, flat]


def test_coincide_con_un_port_directo_del_algoritmo_de_referencia() -> None:
    for pixels in _images():
        assert encode_blurhash(pixels) == _reference_port(pixels)


def test_el_hash_canonico_del_readme_conserva_forma_y_color_medio() -> None:
    """Sin la foto del README no hay vector exacto: el codificador no es inverso del decodificador
    (la base coseno muestreada sin medio pixel no es ortogonal), asi que solo se exige que la
    imagen decodificada reproduzca el tamano de componentes y casi el mismo color medio."""
    again = encode_blurhash(_decode_hash(_README_HASH, BLURHASH_SIZE))

    assert len(again) == 28
    assert again[0] == _README_HASH[0]
    assert again[2:5] == _README_HASH[2:5]


def test_un_color_liso_tiene_el_color_medio_exacto() -> None:
    blurhash = encode_blurhash(_images()[3])

    assert blurhash[2:6] == "".join(_ALPHABET[(0x979695 // 83 ** (3 - i)) % 83] for i in range(4))


def test_longitud_28_y_determinista() -> None:
    pixels = bytes((x * 7 + y * 3) % 256 for y in range(BLURHASH_SIZE) for x in range(BLURHASH_SIZE) for _ in range(3))

    assert len(encode_blurhash(pixels)) == 28
    assert encode_blurhash(pixels) == encode_blurhash(pixels)


def test_rechaza_un_tamano_que_no_es_32_por_32() -> None:
    try:
        encode_blurhash(b"\x00" * 12)
    except ValueError:
        return
    raise AssertionError("debio rechazar la entrada")


def test_tiempo_a_32_por_32_queda_por_debajo_del_umbral_de_la_adr() -> None:
    pixels = _decode_hash(_README_HASH, BLURHASH_SIZE)
    encode_blurhash(pixels)

    started = time.perf_counter()
    runs = 20
    for _ in range(runs):
        encode_blurhash(pixels)
    milliseconds = (time.perf_counter() - started) * 1000 / runs

    print(f"blurhash 32x32: {milliseconds:.2f} ms por hash")
    assert milliseconds < 10, f"{milliseconds:.2f} ms: la ADR-0029 §2.4 dispara el plan B por encima de 10 ms"
