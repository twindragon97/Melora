"""Estado de usuario neutro para las pruebas de la fila común de pistas."""

from __future__ import annotations

from melora.library.models import TrackUserState

EMPTY_USER_STATE = TrackUserState(is_liked=False, added_at=None, in_library=False)
