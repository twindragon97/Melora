"""Ayuda de pruebas: la forma de una carátula virtual pendiente (D-252, M27 §2.2).

Una fila sin cadena de carátula ya no sale con `"artwork": null`: sale con un
id virtual v8, `state: pending` y sin url ni BlurHash. Las pruebas que sólo
necesitan afirmar esa forma (no el id exacto, que depende del keyring de la
aplicación) usan esta ayuda.
"""

from __future__ import annotations

import uuid

from melora.media.artwork_virtual import is_virtual_artwork_id


def assert_pending_virtual_artwork(element: object) -> None:
    assert isinstance(element, dict), element
    assert is_virtual_artwork_id(uuid.UUID(element["artwork_id"]))
    assert element["state"] == "pending"
    assert element["url"] is None
    assert element["expires_at"] is None
    assert element["blurhash"] is None
    assert element["inherited"] == "none"
