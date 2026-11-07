"""Rutas de la foto de perfil (M24a-1b S4) sin base: motor doble y disco real en `tmp_path`.

La integración (filas reales, auditoría en la base) es una pieza aparte.
"""

from __future__ import annotations

import io
import os
import time
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image
from sqlalchemy.exc import OperationalError

from melora.identity import avatar_change as module
from melora.identity.avatar_sweep import AvatarOrphanSweeper
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.request_body_limit import RaisedRouteLimit, RequestBodyLimitMiddleware
from melora.interfaces.http.routes import me_avatar as route_module
from melora.interfaces.http.routes.me_avatar import ME_AVATAR_PATH, build_me_avatar_router
from melora.media.artwork_files import InvalidArtworkPathError, derivative_path, original_path
from melora.media.avatar_files import (
    InvalidAvatarKeyError,
    avatar_path,
    avatars_directory,
    delete_avatar_file,
    read_avatar_file,
    write_avatar_file,
)
from melora.media.avatar_key import avatar_version_of, new_avatar_file_key
from melora.media.image_cpu import ImageCpu
from melora.media.image_decode import AVATAR_MAX_BYTES, AvatarRejected, AvatarRejection
from melora.platform.errors import DatabaseUnavailableError

_USER_ID = uuid.uuid4()
_OTHER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_CHUNK = 64 * 1024


def _png_bytes(size: int = 64) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (size, size), (200, 20, 20)).save(buffer, format="PNG")
    return buffer.getvalue()


class _Rows:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def mappings(self) -> "_Rows":
        return self

    def first(self) -> dict | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list:
        return [tuple(row.values()) for row in self._rows]


class _Connection:
    def __init__(self, engine: "_Engine") -> None:
        self._engine = engine

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        yield self
        if self._engine.fail_commit is not None:
            raise self._engine.fail_commit  # el COMMIT se pidió y no se sabe si llegó
        self._engine.commit()

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        engine = self._engine
        engine.calls.append((statement, params))
        if statement is module._LOCK_USER_SQL:
            return _Rows([] if engine.user_row is None else [engine.user_row])
        if statement is module._SELECT_CURRENT_FOR_UPDATE_SQL:
            return _Rows([] if engine.stored is None else [{"file_key": engine.stored[0]}])
        if statement is module._UPSERT_SQL:
            if engine.fail_upsert is not None:
                raise engine.fail_upsert
            engine.pending = (params["file_key"], params["content_type"])
            return _Rows([])
        if statement is module._DELETE_RETURNING_SQL:
            engine.pending_delete = engine.stored is not None
            return _Rows([] if engine.stored is None else [{"file_key": engine.stored[0]}])
        if statement is module._SELECT_FOR_READ_SQL:
            if engine.stored is None:
                return _Rows([])
            return _Rows([{"file_key": engine.stored[0], "content_type": engine.stored[1]}])
        raise AssertionError(f"sentencia inesperada: {statement}")


class _Engine:
    def __init__(self, avatars_dir) -> None:  # type: ignore[no-untyped-def]
        self._avatars_dir = avatars_dir
        self.calls: list[tuple[object, dict | None]] = []
        self.user_row: dict | None = {"status": "active"}
        self.stored: tuple[str, str] | None = None
        self.pending: tuple[str, str] | None = None
        self.pending_delete = False
        self.fail_upsert: Exception | None = None
        self.fail_commit: Exception | None = None
        self.fail_on_close: Exception | None = None
        self.files_at_commit: list[list[str]] = []

    def commit(self) -> None:
        self.files_at_commit.append(
            sorted(os.listdir(self._avatars_dir)) if self._avatars_dir.is_dir() else []
        )
        if self.pending is not None:
            self.stored, self.pending = self.pending, None
        if self.pending_delete:
            self.stored, self.pending_delete = None, False

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)
        if self.fail_on_close is not None:
            raise self.fail_on_close


class _PermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self.permissions = permissions
        self.loads = 0

    async def load(self, user_id, role):  # type: ignore[no-untyped-def]
        self.loads += 1
        return SimpleNamespace(permissions=self.permissions, version=1)


class _Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
        self.root = tmp_path
        self.avatars = avatars_directory(tmp_path)
        self.engine = _Engine(self.avatars)
        self.recorded: list[object] = []
        self.permission_store = _PermissionStore(frozenset())

        async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
            self.recorded.append(entry)

        async def fake_actor(connection, *, user_id, session_id):  # type: ignore[no-untyped-def]
            from melora.audit.entry import AuditActor
            from melora.identity.permissions import Role

            return AuditActor.user(
                user_id=user_id, display_name="Ana", role=Role.LISTENER, session_id=session_id
            )

        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(module, "load_audit_actor", fake_actor)
        self.service = module.AvatarService(engine=self.engine, artwork_root=tmp_path)  # type: ignore[arg-type]
        self.image_cpu = ImageCpu()
        self.upload_limiter = RefreshSessionRateLimiter(limit_per_minute=100)

    def client(self, *, authenticated: bool = True) -> httpx.AsyncClient:
        app = FastAPI()
        app.include_router(
            build_me_avatar_router(
                self.service, self.image_cpu, self.permission_store, self.upload_limiter  # type: ignore[arg-type]
            )
        )
        if authenticated:
            app.dependency_overrides[require_session] = lambda: _SESSION
        install_error_handlers(app)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    def files(self) -> list[str]:
        return sorted(os.listdir(self.avatars)) if self.avatars.is_dir() else []


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch, tmp_path) -> _Harness:  # type: ignore[no-untyped-def]
    return _Harness(monkeypatch, tmp_path)


async def _put(harness: _Harness, content: bytes = b"") -> httpx.Response:
    async with harness.client() as http:
        return await http.put(ME_AVATAR_PATH, content=content or _png_bytes())


# --- PUT ----------------------------------------------------------------------------------------------


async def test_put_writes_the_file_and_the_row_audits_and_returns_a_version(harness: _Harness) -> None:
    response = await _put(harness)
    assert response.status_code == 200
    (name,) = harness.files()
    assert response.json() == {"avatar_version": avatar_version_of(name)}
    assert name not in response.text
    assert harness.engine.stored is not None and harness.engine.stored[0] == name
    assert harness.engine.stored[1] == "image/jpeg"
    assert not [f for f in harness.files() if f.startswith(".tmp-")]
    (entry,) = harness.recorded
    assert entry.action.value == "users.profile.changed"
    assert entry.change_summary.as_json() == {"field": "avatar", "changed": True}


async def test_the_declared_content_type_does_not_decide_the_type(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.put(
            ME_AVATAR_PATH, content=b"GIF89a" + b"\x00" * 64, headers={"content-type": "image/png"}
        )
    assert response.status_code == 415
    assert response.json()["code"] == "users.avatar_unsupported"
    assert harness.files() == [] and harness.engine.calls == []


@pytest.mark.parametrize(
    ("rejection", "status_code"),
    [
        (AvatarRejection.TOO_LARGE, 413),
        (AvatarRejection.UNSUPPORTED, 415),
        (AvatarRejection.TOO_MANY_PIXELS, 422),
    ],
)
async def test_each_rejection_maps_to_its_status_and_code(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, rejection: AvatarRejection, status_code: int
) -> None:
    async def rejecting(image_cpu, content):  # type: ignore[no-untyped-def]
        raise AvatarRejected(rejection)

    monkeypatch.setattr(route_module, "process_avatar", rejecting)
    response = await _put(harness)
    assert response.status_code == status_code
    assert response.json()["code"] == rejection.value
    assert harness.files() == [] and harness.engine.calls == []


async def test_the_body_is_cut_at_the_limit_without_reading_the_rest(harness: _Harness) -> None:
    total_chunks = 100
    pulled = 0

    async def body():  # type: ignore[no-untyped-def]
        nonlocal pulled
        for _ in range(total_chunks):
            pulled += 1
            yield b"x" * _CHUNK

    async with harness.client() as http:
        response = await http.put(ME_AVATAR_PATH, content=body())
    assert response.status_code == 413
    assert response.json()["code"] == "users.avatar_too_large"
    assert pulled <= AVATAR_MAX_BYTES // _CHUNK + 2
    assert pulled < total_chunks
    assert harness.files() == [] and harness.engine.calls == []


async def test_a_declared_length_over_the_limit_is_413_without_processing(harness: _Harness) -> None:
    response = await _put(harness, b"x" * (AVATAR_MAX_BYTES + 1))
    assert response.status_code == 413
    assert response.json()["code"] == "users.avatar_too_large"
    assert harness.files() == []


async def test_second_upload_deletes_the_old_file_only_after_the_commit(harness: _Harness) -> None:
    assert (await _put(harness)).status_code == 200
    (old_name,) = harness.files()
    assert (await _put(harness)).status_code == 200
    (new_name,) = harness.files()
    assert new_name != old_name
    # En el commit de la segunda subida los dos ficheros existían; el viejo se borró después.
    assert harness.engine.files_at_commit[-1] == sorted([old_name, new_name])
    assert harness.engine.stored is not None and harness.engine.stored[0] == new_name


async def test_a_failed_transaction_keeps_the_old_file_and_removes_the_new_one(harness: _Harness) -> None:
    assert (await _put(harness)).status_code == 200
    (old_name,) = harness.files()
    harness.engine.fail_upsert = OperationalError("INSERT", {"x": 1}, Exception("refused"))
    response = await _put(harness)
    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert harness.files() == [old_name]
    assert harness.engine.stored is not None and harness.engine.stored[0] == old_name


async def test_a_failure_after_the_commit_keeps_the_new_file_and_still_succeeds(harness: _Harness) -> None:
    assert (await _put(harness)).status_code == 200
    (old_name,) = harness.files()
    harness.engine.fail_on_close = OperationalError("CLOSE", {}, Exception("reset"))
    response = await _put(harness)
    # Definido: 200, porque el avatar quedó guardado; el viejo se borra igualmente.
    assert response.status_code == 200
    (new_name,) = harness.files()
    assert new_name != old_name
    assert response.json() == {"avatar_version": avatar_version_of(new_name)}
    assert harness.engine.stored is not None and harness.engine.stored[0] == new_name


async def test_an_ambiguous_commit_deletes_nothing(harness: _Harness) -> None:
    assert (await _put(harness)).status_code == 200
    (old_name,) = harness.files()
    harness.engine.fail_commit = OperationalError("COMMIT", {}, Exception("lost"))
    response = await _put(harness)
    assert response.status_code == 503
    # Ni el viejo ni el nuevo: la fila podría apuntar a cualquiera de los dos; decide el barrido.
    assert len(harness.files()) == 2 and old_name in harness.files()


async def test_the_per_account_upload_limit_answers_429_before_reading_the_body(harness: _Harness) -> None:
    harness.upload_limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    pulled = 0

    async def body():  # type: ignore[no-untyped-def]
        nonlocal pulled
        pulled += 1
        yield _png_bytes()

    async with harness.client() as http:
        assert (await http.put(ME_AVATAR_PATH, content=_png_bytes())).status_code == 200
        response = await http.put(ME_AVATAR_PATH, content=body())
    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"
    assert "retry-after" in response.headers
    assert pulled == 0
    assert len(harness.files()) == 1


async def test_inactive_account_is_401_and_leaves_no_file(harness: _Harness) -> None:
    harness.engine.user_row = {"status": "disabled"}
    response = await _put(harness)
    assert response.status_code == 401
    assert harness.files() == []


async def test_without_a_session_the_existing_dependency_answers_401(harness: _Harness) -> None:
    async with harness.client(authenticated=False) as http:
        response = await http.put(ME_AVATAR_PATH, content=_png_bytes())
    assert response.status_code == 401
    assert harness.engine.calls == []


# --- DELETE -------------------------------------------------------------------------------------------


async def test_delete_without_avatar_is_204_and_audits_nothing(harness: _Harness) -> None:
    async with harness.client() as http:
        first = await http.delete(ME_AVATAR_PATH)
        second = await http.delete(ME_AVATAR_PATH)
    assert first.status_code == second.status_code == 204
    assert harness.recorded == []


async def test_delete_removes_row_and_file_after_commit_and_audits_once(harness: _Harness) -> None:
    assert (await _put(harness)).status_code == 200
    (name,) = harness.files()
    harness.recorded.clear()
    async with harness.client() as http:
        first = await http.delete(ME_AVATAR_PATH)
        second = await http.delete(ME_AVATAR_PATH)
    assert first.status_code == second.status_code == 204
    assert harness.engine.files_at_commit[-2] == [name]
    assert harness.files() == [] and harness.engine.stored is None
    assert len(harness.recorded) == 1


# --- GET ----------------------------------------------------------------------------------------------


async def test_get_without_avatar_is_404(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.get(ME_AVATAR_PATH)
    assert response.status_code == 404


async def test_get_serves_the_stored_bytes_with_the_safe_headers(harness: _Harness) -> None:
    assert (await _put(harness)).status_code == 200
    async with harness.client() as http:
        response = await http.get(ME_AVATAR_PATH)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-cache"
    assert response.content == read_avatar_file(harness.root, harness.files()[0])
    assert Image.open(io.BytesIO(response.content)).size[0] > 0


async def test_a_row_without_its_file_is_404(harness: _Harness) -> None:
    harness.engine.stored = (new_avatar_file_key(), "image/jpeg")
    async with harness.client() as http:
        response = await http.get(ME_AVATAR_PATH)
    assert response.status_code == 404


async def test_a_tampered_file_key_never_reaches_path_composition(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    composed: list[str] = []
    real = module.read_avatar_file
    monkeypatch.setattr(module, "read_avatar_file", lambda root, key: (composed.append(key), real(root, key))[1])
    harness.engine.stored = ("../../secret", "image/jpeg")
    async with harness.client() as http:
        response = await http.get(ME_AVATAR_PATH)
    assert response.status_code == 404
    assert composed == ["../../secret"]  # llegó a la función, que la rechazó antes de componer nada


@pytest.mark.parametrize(
    "bad_key",
    ["../x", "..\\x", "a" * 31 + "\n", "A" * 32, "a" * 31, "a" * 33, "a/" + "b" * 30, "", "%2e%2e" + "a" * 26],
)
def test_file_functions_validate_the_key_before_any_path(tmp_path, bad_key: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(InvalidAvatarKeyError):
        avatar_path(tmp_path, bad_key)
    with pytest.raises(InvalidAvatarKeyError):
        write_avatar_file(tmp_path, bad_key, b"x")
    with pytest.raises(InvalidAvatarKeyError):
        read_avatar_file(tmp_path, bad_key)
    with pytest.raises(InvalidAvatarKeyError):
        delete_avatar_file(tmp_path, bad_key)
    assert list(tmp_path.iterdir()) == []


def test_write_is_atomic_and_leaves_no_temporary(tmp_path) -> None:  # type: ignore[no-untyped-def]
    key = new_avatar_file_key()
    write_avatar_file(tmp_path, key, b"abc")
    assert os.listdir(avatars_directory(tmp_path)) == [key]
    assert read_avatar_file(tmp_path, key) == b"abc"


# --- GET /users/{id}/avatar ---------------------------------------------------------------------------


def _store_avatar_of(harness: _Harness, user_id: uuid.UUID) -> None:
    """El motor doble sólo conoce un avatar; para estas pruebas es el del usuario pedido."""
    key = new_avatar_file_key()
    write_avatar_file(harness.root, key, _png_bytes())
    harness.engine.stored = (key, "image/png")


async def test_other_user_with_users_read_gets_the_image(harness: _Harness) -> None:
    _store_avatar_of(harness, _OTHER_ID)
    harness.permission_store.permissions = frozenset({Permission.USERS_READ})
    async with harness.client() as http:
        response = await http.get(f"/api/v1/users/{_OTHER_ID}/avatar")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_missing_permission_is_404_with_the_same_body_as_a_real_404(harness: _Harness) -> None:
    _store_avatar_of(harness, _OTHER_ID)
    async with harness.client() as http:
        denied = await http.get(f"/api/v1/users/{_OTHER_ID}/avatar")
        harness.engine.stored = None
        harness.permission_store.permissions = frozenset({Permission.USERS_READ})
        absent = await http.get(f"/api/v1/users/{_OTHER_ID}/avatar")
    assert denied.status_code == absent.status_code == 404
    assert denied.json() == absent.json()
    assert denied.content != b""


async def test_own_id_is_allowed_without_asking_for_permissions(harness: _Harness) -> None:
    _store_avatar_of(harness, _USER_ID)
    async with harness.client() as http:
        response = await http.get(f"/api/v1/users/{_USER_ID}/avatar")
    assert response.status_code == 200
    assert harness.permission_store.loads == 0


async def test_a_malformed_user_id_is_404(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.get("/api/v1/users/not-a-uuid/avatar")
    assert response.status_code == 404


# --- artwork no puede servir avatars/ -----------------------------------------------------------------


def test_the_artwork_paths_cannot_name_anything_under_avatars(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from melora.interfaces.http.routes import media_artwork

    key = new_avatar_file_key()
    for candidate in ("avatars", f"avatars/{key}", "../avatars/" + key, key):
        with pytest.raises(InvalidArtworkPathError):
            original_path(tmp_path, candidate, "jpg")
        with pytest.raises(InvalidArtworkPathError):
            derivative_path(tmp_path, candidate, "thumbnail")
        assert media_artwork._CONTENT_HASH_PATTERN.fullmatch(candidate) is None
    # Un hash válido empieza por dos hexadecimales: nunca puede ser el directorio `av...`.
    assert original_path(tmp_path, "ab" + "0" * 62, "jpg").parts[-3] == "ab"


# --- barrido ------------------------------------------------------------------------------------------


class _SweepEngine:
    def __init__(self, referenced: set[str]) -> None:
        self.referenced = referenced

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        referenced = self.referenced

        class _Connection:
            async def execute(self, statement, params):  # type: ignore[no-untyped-def]
                return _Rows([{"file_key": k} for k in params["keys"] if k in referenced])

        yield _Connection()


def _aged(path, age_seconds: float) -> None:  # type: ignore[no-untyped-def]
    moment = time.time() - age_seconds
    os.utime(path, (moment, moment))


async def test_sweep_deletes_old_orphans_and_keeps_referenced_young_and_foreign_files(tmp_path) -> None:  # type: ignore[no-untyped-def]
    directory = avatars_directory(tmp_path)
    keys = {name: new_avatar_file_key() for name in ("orphan", "referenced", "young")}
    for key in keys.values():
        write_avatar_file(tmp_path, key, b"x")
    _aged(directory / keys["orphan"], 7200)
    _aged(directory / keys["referenced"], 7200)
    stale_temp = directory / ".tmp-stale"
    young_temp = directory / ".tmp-young"
    foreign = directory / "notes.txt"
    for path in (stale_temp, young_temp, foreign):
        path.write_bytes(b"x")
    _aged(stale_temp, 7200)
    _aged(foreign, 7200)

    sweeper = AvatarOrphanSweeper(
        engine=_SweepEngine({keys["referenced"]}),  # type: ignore[arg-type]
        artwork_root=tmp_path,
        grace_seconds=3600,
    )
    removed = await sweeper.sweep_once()

    assert removed == 2
    assert sorted(os.listdir(directory)) == sorted(
        [keys["referenced"], keys["young"], ".tmp-young", "notes.txt"]
    )


async def test_sweep_without_the_directory_is_a_no_op(tmp_path) -> None:  # type: ignore[no-untyped-def]
    sweeper = AvatarOrphanSweeper(engine=_SweepEngine(set()), artwork_root=tmp_path)  # type: ignore[arg-type]
    assert await sweeper.sweep_once() == 0


async def test_sweep_continues_after_one_undeletable_file(  # type: ignore[no-untyped-def]
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.identity import avatar_sweep

    directory = avatars_directory(tmp_path)
    keys = [new_avatar_file_key() for _ in range(3)]
    for key in keys:
        write_avatar_file(tmp_path, key, b"x")
        _aged(directory / key, 7200)
    stuck = ".tmp-stuck"
    (directory / stuck).write_bytes(b"x")
    _aged(directory / stuck, 7200)
    real_delete = avatar_sweep.delete_avatar_file
    real_delete_temporary = avatar_sweep.delete_temporary_avatar_file

    def failing_temporary(root, name):  # type: ignore[no-untyped-def]
        if name == stuck:
            raise PermissionError("busy")
        real_delete_temporary(root, name)

    def failing_delete(root, key):  # type: ignore[no-untyped-def]
        if key == sorted(keys)[0]:
            raise PermissionError("busy")
        real_delete(root, key)

    monkeypatch.setattr(avatar_sweep, "delete_temporary_avatar_file", failing_temporary)
    monkeypatch.setattr(avatar_sweep, "delete_avatar_file", failing_delete)
    sweeper = AvatarOrphanSweeper(engine=_SweepEngine(set()), artwork_root=tmp_path, grace_seconds=3600)  # type: ignore[arg-type]
    removed = await sweeper.sweep_once()

    assert removed == 2
    assert sorted(os.listdir(directory)) == sorted([stuck, sorted(keys)[0]])


async def test_sweep_database_down_deletes_old_temporaries_but_keeps_key_files(tmp_path) -> None:  # type: ignore[no-untyped-def]
    key = new_avatar_file_key()
    write_avatar_file(tmp_path, key, b"x")
    _aged(avatars_directory(tmp_path) / key, 7200)
    stale_temp = avatars_directory(tmp_path) / ".tmp-stale"
    stale_temp.write_bytes(b"x")
    _aged(stale_temp, 7200)

    class _Down:
        @asynccontextmanager
        async def connect(self):  # type: ignore[no-untyped-def]
            raise OperationalError("SELECT", {}, Exception("refused"))
            yield

    sweeper = AvatarOrphanSweeper(engine=_Down(), artwork_root=tmp_path, grace_seconds=3600)  # type: ignore[arg-type]
    with pytest.raises(DatabaseUnavailableError):
        await sweeper.sweep_once()
    assert os.listdir(avatars_directory(tmp_path)) == [key]


# --- bootstrap ----------------------------------------------------------------------------------------


def _bootstrap_client(avatar_version: str | None) -> httpx.AsyncClient:
    from datetime import datetime, timezone

    from melora.identity.permissions import Role
    from melora.identity.profile import UserProfile
    from melora.interfaces.http.routes.me import build_me_router

    class _Reader:
        async def load(self, user_id):  # type: ignore[no-untyped-def]
            return UserProfile(
                id=user_id,
                username="ana",
                display_name="Ana",
                email=None,
                role=Role.LISTENER,
                created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                avatar_version=avatar_version,
            )

    app = FastAPI()
    app.include_router(build_me_router(_PermissionStore(frozenset()), _Reader()))  # type: ignore[arg-type]
    app.dependency_overrides[require_session] = lambda: _SESSION
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.mark.parametrize("version", ["abc123", None])
async def test_bootstrap_includes_avatar_version(version: str | None) -> None:
    async with _bootstrap_client(version) as http:
        response = await http.get("/api/v1/me/bootstrap")
    assert response.status_code == 200
    assert response.json()["user"]["avatar_version"] == version


async def test_profile_reader_derives_the_version_from_the_joined_file_key() -> None:
    from datetime import datetime, timezone

    from melora.identity.profile import ProfileReader

    key = new_avatar_file_key()

    def make_engine(file_key: str | None):  # type: ignore[no-untyped-def]
        row = {
            "id": _USER_ID,
            "username": "ana",
            "display_name": "Ana",
            "email": None,
            "role": "listener",
            "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
            "avatar_file_key": file_key,
        }

        class _Engine2:
            @asynccontextmanager
            async def connect(self):  # type: ignore[no-untyped-def]
                class _C:
                    async def execute(self, statement, params):  # type: ignore[no-untyped-def]
                        return _Rows([row])

                yield _C()

        return _Engine2()

    with_avatar = await ProfileReader(make_engine(key)).load(_USER_ID)  # type: ignore[arg-type]
    without = await ProfileReader(make_engine(None)).load(_USER_ID)  # type: ignore[arg-type]
    assert with_avatar.avatar_version == avatar_version_of(key) and key not in with_avatar.avatar_version
    assert without.avatar_version is None


# --- tope del cuerpo ----------------------------------------------------------------------------------


async def test_body_limit_middleware_raises_the_limit_only_for_the_avatar_route() -> None:
    app = FastAPI()

    @app.put(ME_AVATAR_PATH)
    async def avatar() -> dict:
        return {"ok": True}

    @app.put("/api/v1/other")
    async def other() -> dict:
        return {"ok": True}

    app.add_middleware(
        RequestBodyLimitMiddleware,
        max_body_bytes=64 * 1024,
        raised_limits={("PUT", ME_AVATAR_PATH): RaisedRouteLimit(AVATAR_MAX_BYTES, "users.avatar_too_large")},
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as http:
        big = b"x" * (200 * 1024)
        assert (await http.put(ME_AVATAR_PATH, content=big)).status_code == 200
        other_response = await http.put("/api/v1/other", content=big)
        too_big = await http.put(ME_AVATAR_PATH, content=b"x" * (AVATAR_MAX_BYTES + 1))
    assert other_response.status_code == 413
    assert other_response.json()["code"] == "request.body_too_large"
    assert too_big.status_code == 413
    assert too_big.json()["code"] == "users.avatar_too_large"
