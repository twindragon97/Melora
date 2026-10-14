"""`ChoiceBody.video_id` no admite un salto de línea final.

Pydantic valida `pattern` con un motor de regex (Rust) en el que `$` no casa
antes de un `\n` final, a diferencia de `re.match`. Esta prueba lo fija para
que un cambio de motor o de versión no reabra el defecto.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from melora.interfaces.http.routes.matching import ChoiceBody


@pytest.mark.parametrize("video_id", ["iKLU7z_xdYQ\n", "iKLU7z_xdYQ\r\n", "iKLU7z_xdYQ "])
def test_un_video_id_con_resto_final_se_rechaza(video_id: str) -> None:
    with pytest.raises(ValidationError):
        ChoiceBody.model_validate({"video_id": video_id})


def test_un_video_id_valido_y_el_null_se_aceptan() -> None:
    assert ChoiceBody.model_validate({"video_id": "iKLU7z_xdYQ"}).video_id == "iKLU7z_xdYQ"
    assert ChoiceBody.model_validate({"video_id": None}).video_id is None
