"""Codificador de BlurHash propio (ADR-0029 §2, m27-artwork §1.4).

Portado de la referencia MIT de woltapp/blurhash (Copyright (c) 2018 Wolt
Enterprises, https://github.com/woltapp/blurhash). Solo existe la variante que
usamos: 4 x 3 componentes sobre una imagen RGB de 32 x 32, 28 caracteres.

Recibe pixeles ya decodificados, no bytes comprimidos, asi que no es otra
superficie de ataque. Retiene el GIL unos milisegundos (ADR-0029 §2.4).
"""

from __future__ import annotations

import math
from typing import Final

BLURHASH_SIZE: Final = 32
COMPONENTS_X: Final = 4
COMPONENTS_Y: Final = 3

_BASE83: Final = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz#$%*+,-.:;=?@[]^_{|}~"
_MAX_AC_QUANTIZED: Final = 82
_AC_LEVELS: Final = 19


def _srgb_to_linear(value: int) -> float:
    scaled = value / 255
    if scaled <= 0.04045:
        return scaled / 12.92
    return ((scaled + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(value: float) -> int:
    clamped = max(0.0, min(1.0, value))
    if clamped <= 0.0031308:
        return int(clamped * 12.92 * 255 + 0.5)
    return int((1.055 * clamped ** (1 / 2.4) - 0.055) * 255 + 0.5)


def _base83(value: int, length: int) -> str:
    return "".join(_BASE83[(value // 83 ** (length - 1 - index)) % 83] for index in range(length))


def _sign_pow(value: float, exponent: float) -> float:
    return math.copysign(abs(value) ** exponent, value)


def _build_tables() -> tuple[list[float], list[list[float]], list[list[float]]]:
    to_linear = [_srgb_to_linear(value) for value in range(256)]
    cos_x = [
        [math.cos(math.pi * i * x / BLURHASH_SIZE) for x in range(BLURHASH_SIZE)]
        for i in range(COMPONENTS_X)
    ]
    cos_y = [
        [math.cos(math.pi * j * y / BLURHASH_SIZE) for y in range(BLURHASH_SIZE)]
        for j in range(COMPONENTS_Y)
    ]
    return to_linear, cos_x, cos_y


_TO_LINEAR, _COS_X, _COS_Y = _build_tables()


def encode_blurhash(rgb: bytes) -> str:
    """`rgb`: 32 x 32 x 3 bytes, fila a fila. Determinista."""
    if len(rgb) != BLURHASH_SIZE * BLURHASH_SIZE * 3:
        raise ValueError("el BlurHash se calcula sobre 32 x 32 RGB")
    linear = [_TO_LINEAR[value] for value in rgb]

    factors: list[tuple[float, float, float]] = []
    for j in range(COMPONENTS_Y):
        for i in range(COMPONENTS_X):
            red = green = blue = 0.0
            for y in range(BLURHASH_SIZE):
                cos_y = _COS_Y[j][y]
                row = y * BLURHASH_SIZE * 3
                for x in range(BLURHASH_SIZE):
                    weight = _COS_X[i][x] * cos_y
                    offset = row + x * 3
                    red += weight * linear[offset]
                    green += weight * linear[offset + 1]
                    blue += weight * linear[offset + 2]
            scale = (1 if i == 0 and j == 0 else 2) / (BLURHASH_SIZE * BLURHASH_SIZE)
            factors.append((red * scale, green * scale, blue * scale))

    direct, alternating = factors[0], factors[1:]
    peak = max(abs(channel) for factor in alternating for channel in factor)
    quantized_peak = max(0, min(_MAX_AC_QUANTIZED, math.floor(peak * 166 - 0.5)))
    real_peak = (quantized_peak + 1) / 166

    size_flag = (COMPONENTS_X - 1) + (COMPONENTS_Y - 1) * 9
    parts = [_base83(size_flag, 1), _base83(quantized_peak, 1)]
    parts.append(
        _base83(
            (_linear_to_srgb(direct[0]) << 16)
            + (_linear_to_srgb(direct[1]) << 8)
            + _linear_to_srgb(direct[2]),
            4,
        )
    )
    for factor in alternating:
        red, green, blue = (
            max(0, min(_AC_LEVELS - 1, math.floor(_sign_pow(channel / real_peak, 0.5) * 9 + 9.5)))
            for channel in factor
        )
        parts.append(_base83(red * _AC_LEVELS * _AC_LEVELS + green * _AC_LEVELS + blue, 2))
    return "".join(parts)
