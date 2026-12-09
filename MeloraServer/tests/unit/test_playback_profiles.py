"""Los perfiles que se pueden pedir son los que se pueden servir."""

from __future__ import annotations

from melora.media.profiles import PLAYBACK_PROFILES


def test_solo_original_y_high_se_publican_hasta_que_vuelva_t2() -> None:
    # `medium`, `low` y `data_saver` no se publican: firmar un ticket de `low`
    # prometería lo que no se sirve.
    assert PLAYBACK_PROFILES == frozenset({"original", "high"})
