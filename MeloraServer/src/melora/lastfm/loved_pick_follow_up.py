"""Seguimiento de una elección en «Needs your pick» (M22b S7-c1, D-319).

Tras `ResolutionService.choose`, si el expediente es el de un pick de loved del usuario, la elección se refleja
al instante: `CONFIRMED` liquida el pick y da el like; `DISMISSED` lo cierra. Es la misma lógica que el turno del
runner (pasos de liquidar/cerrar/like), adelantada para no esperar al siguiente ciclo.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from uuid import UUID

from melora.lastfm.loved_item_store import LovedItemStore
from melora.lastfm.loved_like_writer import LikeWriteResult, LovedLikeWriter
from melora.matching.service import ChoiceOutcome

_LOGGER = logging.getLogger(__name__)

# Mismo criterio que el conteo del runner (R44): NOT_APPLICABLE y ABORTED_UNLINKED no cambian la tarjeta.
_CHANGES_CARD = frozenset({LikeWriteResult.IMPORTED, LikeWriteResult.ALREADY_LIKED, LikeWriteResult.ABORTED_SIGNAL_GONE})


class LovedPickFollowUp:
    def __init__(
        self,
        item_store: LovedItemStore,
        like_writer: LovedLikeWriter,
        notify: Callable[[UUID], Awaitable[None]],
    ) -> None:
        self._item_store = item_store
        self._like_writer = like_writer
        self._notify = notify

    async def after_choice(self, user_id: UUID, resolution_id: UUID, outcome: ChoiceOutcome) -> None:
        """Refleja la elección en el ítem de loved, si lo hay. Nunca lanza.

        Capturar aquí está justificado: la elección ya está confirmada en su propia transacción y no debe fallar
        por esto; el turno del runner (liquidar/cerrar/like) es la red que lo completa después. El log lleva solo
        el tipo de la excepción (F6): nunca claves ni nombres.
        """
        try:
            keys = await self._item_store.keys_for_resolution(user_id, resolution_id)
            if not keys:
                return
            changed = False
            if outcome is ChoiceOutcome.CONFIRMED:
                changed = await self._item_store.settle_resolved_picks(user_id) > 0
                for artist_key, title_key in keys:
                    result = await self._like_writer.apply_like(user_id, artist_key, title_key)
                    changed |= result in _CHANGES_CARD
            else:
                changed = await self._item_store.close_abandoned_picks(user_id) > 0
            if changed:
                await self._notify(user_id)
        except Exception as error:
            _LOGGER.warning("loved pick follow-up failed: %s", type(error).__name__)
