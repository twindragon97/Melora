"""M20 SF6 (H2): pedir las descargas de una importación re-comprueba `downloads.request`.

Un `/track` reutiliza el expediente abierto de la importación y `resolve_queued` pide las descargas
de ésta; quien perdió el permiso después de importar rellena las filas pero no descarga.
"""

from __future__ import annotations

import uuid

import pytest

from melora.acquisition import bulk_store, import_batch
from melora.identity.permission_store import EffectivePermissions, PermissionStore, UnknownUserError
from melora.identity.permissions import Permission
from melora.matching.service import ResolutionService

USER_ID = uuid.uuid4()
TRACK_ID = uuid.uuid4()


def _service() -> ResolutionService:
    return ResolutionService(
        engine=object(),  # type: ignore[arg-type]
        provider_factory=lambda: None,  # type: ignore[arg-type,return-value]
        target_source=None,  # type: ignore[arg-type]
        settings=None,  # type: ignore[arg-type]
        acquisition=object(),  # type: ignore[arg-type]
    )


def _wire(monkeypatch: pytest.MonkeyPatch, *, standing, permissions) -> list[uuid.UUID]:
    requested: list[uuid.UUID] = []

    async def read_user_standing(connection, *, user_id):
        return standing

    async def load(self, user_id, role):
        if permissions is None:
            raise UnknownUserError
        return EffectivePermissions(permissions=frozenset(permissions), version=1)

    async def request_resolved_downloads(acquisition, connection, *, targets, track_id, user_id):
        requested.append(user_id)

    monkeypatch.setattr(bulk_store, "read_user_standing", read_user_standing)
    monkeypatch.setattr(PermissionStore, "load", load)
    monkeypatch.setattr(import_batch, "request_resolved_downloads", request_resolved_downloads)
    return requested


async def _request(service: ResolutionService) -> None:
    await service._request_import_downloads(  # noqa: SLF001
        object(), [object()], track_id=TRACK_ID, user_id=USER_ID  # type: ignore[arg-type,list-item]
    )


async def test_con_el_permiso_pide_las_descargas(monkeypatch: pytest.MonkeyPatch) -> None:
    requested = _wire(monkeypatch, standing=("listener", "active"), permissions={Permission.DOWNLOADS_REQUEST})
    await _request(_service())
    assert requested == [USER_ID]


async def test_con_el_permiso_revocado_no_pide_descargas(monkeypatch: pytest.MonkeyPatch) -> None:
    requested = _wire(monkeypatch, standing=("listener", "active"), permissions=set())
    await _request(_service())
    assert requested == []


@pytest.mark.parametrize(
    "standing", [None, ("listener", "disabled")], ids=["cuenta_borrada", "cuenta_no_activa"]
)
async def test_cuenta_borrada_o_no_activa_no_pide_descargas(
    monkeypatch: pytest.MonkeyPatch, standing
) -> None:
    requested = _wire(monkeypatch, standing=standing, permissions={Permission.DOWNLOADS_REQUEST})
    await _request(_service())
    assert requested == []


async def test_usuario_que_desaparece_al_leer_permisos_no_pide_descargas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested = _wire(monkeypatch, standing=("listener", "active"), permissions=None)
    await _request(_service())
    assert requested == []
