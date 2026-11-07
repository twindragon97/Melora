"""`PATCH /me/profile` (M24a-1b S2) sin base: motor doble que registra sentencias.

La integración (fila real, auditoría en la base) es una pieza aparte.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.identity import profile_change as module
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.me_profile import ME_PROFILE_PATH, build_me_profile_router

_USER_ID = uuid.uuid4()
_SESSION_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=_SESSION_ID, role="listener", remember_device=False
)
_USERNAME = "ana"
_NEW_NAME = "Ana María"


class _Rows:
    def __init__(self, row: dict | None) -> None:
        self._row = row

    def mappings(self) -> "_Rows":
        return self

    def first(self) -> dict | None:
        return self._row


class _Connection:
    def __init__(self, engine: "_Engine") -> None:
        self._engine = engine

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        yield self

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        self._engine.calls.append((statement, params))
        if self._engine.fail_with is not None:
            raise self._engine.fail_with
        if statement is module._LOCK_USER_SQL:
            return _Rows(self._engine.user_row)
        if statement is module._UPDATE_DISPLAY_NAME_SQL and self._engine.user_row is not None:
            self._engine.user_row["display_name"] = params["display_name"]
        return _Rows(None)


class _Engine:
    def __init__(self) -> None:
        self.calls: list[tuple[object, dict | None]] = []
        self.user_row: dict | None = {
            "username": _USERNAME,
            "display_name": "Old name",
            "status": "active",
        }
        self.fail_with: Exception | None = None

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)


class _Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.engine = _Engine()
        self.recorded: list[object] = []

        async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
            self.recorded.append(entry)

        async def fake_actor(connection, *, user_id, session_id):  # type: ignore[no-untyped-def]
            from melora.audit.entry import AuditActor
            from melora.identity.permissions import Role

            # Como la consulta real: lee el nombre que la fila tiene en este momento de la transaccion.
            return AuditActor.user(
                user_id=user_id,
                display_name=self.engine.user_row["display_name"],  # type: ignore[index]
                role=Role.LISTENER,
                session_id=session_id,
            )

        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(module, "load_audit_actor", fake_actor)
        self.service = module.ProfileChangeService(engine=self.engine)  # type: ignore[arg-type]

    def client(self, *, authenticated: bool = True, limit: int = 100) -> httpx.AsyncClient:
        app = FastAPI()
        app.include_router(
            build_me_profile_router(self.service, RefreshSessionRateLimiter(limit_per_minute=limit))
        )
        if authenticated:
            app.dependency_overrides[require_session] = lambda: _SESSION
        install_error_handlers(app)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    def update(self) -> dict | None:
        return next((p for s, p in self.engine.calls if s is module._UPDATE_DISPLAY_NAME_SQL), None)


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> _Harness:
    return _Harness(monkeypatch)


async def test_success_trims_updates_own_row_and_audits_without_values(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": f"  {_NEW_NAME}  "})
    assert response.status_code == 204
    assert response.headers["cache-control"] == "no-store"
    update = harness.update()
    assert update is not None
    assert update["display_name"] == _NEW_NAME and update["user_id"] == _USER_ID
    assert len(harness.recorded) == 1
    entry = harness.recorded[0]
    assert entry.action.value == "users.profile.changed"
    assert entry.change_summary.as_json() == {"field": "display_name", "changed": True}
    assert _NEW_NAME not in repr(entry)


async def test_audit_snapshot_carries_the_name_before_the_change(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": _NEW_NAME})
    assert response.status_code == 204
    assert harness.engine.user_row["display_name"] == _NEW_NAME  # type: ignore[index]
    entry = harness.recorded[0]
    assert "Old name" in repr(entry)
    assert _NEW_NAME not in repr(entry)


async def test_null_resets_to_the_username(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": None})
    assert response.status_code == 204
    update = harness.update()
    assert update is not None and update["display_name"] == _USERNAME
    assert len(harness.recorded) == 1


async def test_unchanged_value_is_204_and_writes_nothing(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": " Old name "})
    assert response.status_code == 204
    assert harness.update() is None
    assert harness.recorded == []


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "x" * 65,
        "con\ncontrol",
        "tab\taqui",
        "nul\x00o",
        "zero​width",
        "bidi‮flip",
        "line sep",
    ],
)
async def test_invalid_display_name_is_400_and_never_touches_the_database(
    harness: _Harness, bad: str
) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": bad})
    assert response.status_code == 400
    assert response.json()["code"] == "users.display_name_invalid"
    assert harness.engine.calls == []
    assert harness.recorded == []
    assert not bad.strip() or bad not in response.text


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "͸",
        "Ana‍",
        "‍Ana",
        "a‍b",
        "\U0001F468‍‍\U0001F469",
        "\U000e0067",
    ],
)
async def test_surrogates_private_use_and_stray_joiners_are_400_not_500(
    harness: _Harness, bad: str
) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": bad})
    assert response.status_code == 400
    assert response.json()["code"] == "users.display_name_invalid"
    assert harness.engine.calls == []


@pytest.mark.parametrize("bad", ["^‍\U0001F600", "`‍\U0001F600", "Ana‍"])
async def test_zwj_after_a_non_emoji_modifier_symbol_is_400(harness: _Harness, bad: str) -> None:
    # `^` es Sk como los tonos de piel, pero no compone emoji: solo U+1F3FB..U+1F3FF valen.
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": bad})
    assert response.status_code == 400
    assert response.json()["code"] == "users.display_name_invalid"
    assert harness.engine.calls == []


@pytest.mark.parametrize("escaped", [r"\ud800", r"ab\udc00"])
async def test_lone_surrogate_in_the_json_body_is_400_not_500(harness: _Harness, escaped: str) -> None:
    # Un cliente httpx no puede codificar un sustituto suelto: se manda el JSON ya escapado, como un cliente hostil.
    raw = ('{"display_name": "' + escaped + '"}').encode("ascii")
    async with harness.client() as http:
        response = await http.patch(
            ME_PROFILE_PATH, content=raw, headers={"content-type": "application/json"}
        )
    assert response.status_code == 400
    assert response.json()["code"] == "users.display_name_invalid"
    assert harness.engine.calls == []


@pytest.mark.parametrize(
    "emoji_name",
    [
        "\U0001F468‍\U0001F469‍\U0001F467",  # familia
        "\U0001F3F3️‍\U0001F308",  # bandera arcoíris
        "\U0001F9D1\U0001F3FD‍\U0001F91D‍\U0001F9D1",  # con tono de piel
        "Ana ❤️",
    ],
)
async def test_composed_emoji_names_are_accepted(harness: _Harness, emoji_name: str) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": emoji_name})
    assert response.status_code == 204
    update = harness.update()
    assert update is not None and update["display_name"] == emoji_name


async def test_profile_rate_limit_per_account_returns_429(harness: _Harness) -> None:
    async with harness.client(limit=2) as http:
        codes = [
            (await http.patch(ME_PROFILE_PATH, json={"display_name": f"Nombre {n}"})).status_code
            for n in range(3)
        ]
    assert codes == [204, 204, 429]
    assert len(harness.recorded) == 2


async def test_exactly_64_characters_is_accepted(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": "x" * 64})
    assert response.status_code == 204


async def test_inactive_account_is_401_and_writes_nothing(harness: _Harness) -> None:
    harness.engine.user_row = {"username": _USERNAME, "display_name": "Old", "status": "disabled"}
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": _NEW_NAME})
    assert response.status_code == 401
    assert harness.update() is None
    assert harness.recorded == []


async def test_database_down_is_503_without_leaking_the_value(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    harness.engine.fail_with = OperationalError(
        "UPDATE app_user SET display_name = $1", {"display_name": _NEW_NAME}, Exception("refused")
    )
    async with harness.client() as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": _NEW_NAME})
    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert _NEW_NAME not in response.text and _NEW_NAME not in caplog.text


async def test_without_a_session_the_existing_dependency_answers_401(harness: _Harness) -> None:
    async with harness.client(authenticated=False) as http:
        response = await http.patch(ME_PROFILE_PATH, json={"display_name": _NEW_NAME})
    assert response.status_code == 401
    assert harness.engine.calls == []
