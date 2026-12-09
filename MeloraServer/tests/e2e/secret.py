"""Token o contraseña que viaja entre helpers sin que ninguna traza de pytest lo imprima."""

from __future__ import annotations


class Secret:
    """Envuelve un valor sensible para que ninguna traza de pytest lo muestre.

    Pytest vuelca los argumentos de los marcos de una traza con `repr`; con un `str` saldría el valor en claro.
    No es un dataclass a propósito: ante un `assert a == b` fallido pytest explica la diferencia campo a campo
    y leería `value` sin pasar por `__repr__`. Un `Secret` vacío es falso, para que un token ausente no cuente
    como válido.
    """

    __slots__ = ("value",)

    def __init__(self, value: str) -> None:
        self.value = value

    def __repr__(self) -> str:
        return "<***>"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and self.value == other.value

    def __hash__(self) -> int:
        return hash(self.value)

    def __bool__(self) -> bool:
        return bool(self.value)
