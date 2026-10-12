"""Los perfiles que se pueden pedir son los que se pueden servir (D-120, ADR-0011 §7.2)."""

from __future__ import annotations

from melora.media.profiles import PLAYBACK_PROFILES


def test_solo_original_y_high_se_publican_hasta_que_vuelva_t2() -> None:
    # `medium`, `low` y `data_saver` son T2 por la regla 3 de ADR-0008 §5.1 y D-120
    # saca T2 de M17: firmar un ticket de `low` prometería lo que no se sirve.
    assert PLAYBACK_PROFILES == frozenset({"original", "high"})
