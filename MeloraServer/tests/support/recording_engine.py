"""Doble del motor para las ordenes que dejan el estado pendiente de la restauracion (M25 P9). Sin base.

Un solo cuerpo para las pruebas de reconstruccion y de importacion: modela la semantica del `UPDATE` real, y si
cambia hay que cambiarla aqui y en ningun otro sitio."""

from __future__ import annotations

from typing import Any


class StateResult:
    def __init__(self, state: str | None) -> None:
        self._state = state

    def scalar_one_or_none(self) -> str | None:
        return self._state


class RecordingEngine:
    """Anota en `events` cada `UPDATE` que la orden intenta; `fail_with` lo hace fallar.

    Modela la fila unica: `state=None` es «la fila no esta en el volcado» (el `UPDATE` no afecta a nada); el `UPDATE`
    real solo mueve `idle` a `pending`, como el SQL de produccion. `state` queda al final para que la prueba lo lea."""

    def __init__(self, events: list[str], fail_with: BaseException | None = None, state: str | None = "idle") -> None:
        self.events = events
        self.fail_with = fail_with
        self.state = state

    def begin(self) -> Any:
        return self

    async def __aenter__(self) -> RecordingEngine:
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def execute(self, statement: object) -> StateResult:
        if str(statement).startswith("UPDATE"):
            self.events.append("update")
            if self.fail_with is not None:
                raise self.fail_with
            if self.state == "idle":
                self.state = "pending"
        return StateResult(self.state)
