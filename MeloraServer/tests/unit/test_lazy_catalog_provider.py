"""`LazyCatalogProvider` delega a mano cada método del protocolo; que falte uno
solo rompe el worker en producción (M23b: faltaba `duration_of`)."""

from __future__ import annotations

import asyncio
from typing import Any, cast

from melora.providers.catalog import MusicCatalogProvider
from melora.providers.lazy import LazyCatalogProvider


def test_lazy_provider_defines_every_public_protocol_method() -> None:
    protocol_methods = {
        name for name in vars(MusicCatalogProvider) if not name.startswith("_")
    }
    missing = {name for name in protocol_methods if not hasattr(LazyCatalogProvider, name)}
    assert protocol_methods, "el protocolo no expone métodos públicos: la prueba no comprueba nada"
    assert missing == set()


def test_duration_of_delegates_to_factory_provider() -> None:
    class FakeProvider:
        def __init__(self) -> None:
            self.asked: list[str] = []

        async def duration_of(self, video_id: str) -> int | None:
            self.asked.append(video_id)
            return 215

    fake = FakeProvider()
    lazy = LazyCatalogProvider(lambda: cast(Any, fake))

    assert asyncio.run(lazy.duration_of("abc123")) == 215
    assert fake.asked == ["abc123"]
