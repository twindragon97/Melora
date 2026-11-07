"""Foto de perfil de punta a punta contra `melora_ci` y un sistema de ficheros real (M24a-1b I1, parte 2).

Pasa por la app completa (`create_app`), asi que corren el middleware de tope de cuerpo y los limitadores
de verdad. La raiz de caratulas es un directorio de `tmp_path`; nunca se toca `/data/artwork`. Reutiliza el
entorno de `test_me_password_end_to_end.py` (diario desviado a `tmp_path`, tablas vaciadas, incluida
`user_avatar`).

Cada test crea su propia app, asi que los limitadores (10/min por IP y 10/min por cuenta en la subida)
empiezan a cero.
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from melora.identity.avatar_sweep import AvatarOrphanSweeper
from melora.identity.user_deletion import delete_user
from melora.interfaces.http.app import create_app
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixture: pytest la resuelve por nombre)
    _Account,
    _Env,
    _account,
    _fetch,
    env,
)
from tests.support.subject_digest import TEST_KEYRING

_AVATAR_PATH = "/api/v1/me/avatar"
_BOOTSTRAP_PATH = "/api/v1/me/bootstrap"
_PROFILE_PATH = "/api/v1/me/profile"
_TIMEOUT_SECONDS = 60.0
_TWO_MIB = 2 * 1024 * 1024
_FILE_KEY = re.compile(r"^[0-9a-f]{32}$")
_EXIF_ORIENTATION = 0x0112
_EXIF_GPS_IFD = 0x8825


class _Ctx:
    def __init__(self, application, root: Path, env: _Env) -> None:
        self.application = application
        self.root = root
        self.env = env
        self.avatars = root / "avatars"
        self._clients: list[httpx.AsyncClient] = []

    def client_from(self, ip: str) -> httpx.AsyncClient:
        http_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.application, client=(ip, 50000)),
            base_url="http://testserver",
        )
        self._clients.append(http_client)
        return http_client

    async def aclose(self) -> None:
        for http_client in self._clients:
            await http_client.aclose()
        await self.application.state.login_service.aclose()

    def files(self) -> list[str]:
        """Los ficheros de `avatars/` que no son temporales."""
        if not self.avatars.is_dir():
            return []
        return sorted(p.name for p in self.avatars.iterdir() if not p.name.startswith(".tmp-"))


@pytest.fixture
async def ctx(env: _Env, tmp_path: Path):
    application = create_app(settings=env.settings, keyring=TEST_KEYRING, artwork_root=tmp_path / "artwork")
    context = _Ctx(application, tmp_path / "artwork", env)
    try:
        yield context
    finally:
        await context.aclose()


@pytest.fixture
def client(ctx: _Ctx) -> httpx.AsyncClient:
    return ctx.client_from("127.0.0.1")


def _jpeg_with_exif() -> bytes:
    image = Image.new("RGB", (1500, 1000), (200, 40, 40))
    image.paste((20, 200, 20), (0, 0, 750, 500))
    exif = Image.Exif()
    exif[_EXIF_ORIENTATION] = 6
    gps = exif.get_ifd(_EXIF_GPS_IFD)
    gps[1] = "N"
    gps[2] = (40.0, 26.0, 46.0)
    gps[3] = "W"
    gps[4] = (79.0, 58.0, 56.0)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    return buffer.getvalue()


def _transparent_png() -> bytes:
    image = Image.new("RGBA", (600, 600), (10, 120, 220, 0))
    image.paste((10, 120, 220, 255), (100, 100, 500, 500))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _noise_png_just_under_two_mib() -> bytes:
    side = 810
    buffer = io.BytesIO()
    Image.frombytes("RGB", (side, side), os.urandom(side * side * 3)).save(
        buffer, format="PNG", compress_level=1
    )
    return buffer.getvalue()


async def _put(client: httpx.AsyncClient, who: _Account, content: bytes, path: str = _AVATAR_PATH):
    return await asyncio.wait_for(
        client.put(path, headers={**who.headers, "content-type": "application/octet-stream"}, content=content),
        _TIMEOUT_SECONDS,
    )


async def _avatar_row(env: _Env, user_id: uuid.UUID) -> dict[str, Any] | None:
    rows = await _fetch(
        env,
        "SELECT file_key, content_type, width, height, bytes FROM user_avatar WHERE user_id = :id",
        {"id": user_id},
    )
    return rows[0] if rows else None


async def _avatar_audit(env: _Env) -> list[dict[str, Any]]:
    return await _fetch(
        env,
        "SELECT change_summary, actor_user_id, "
        "(to_jsonb(a) - 'actor_display_name' - 'target_display_name')::text AS doc "
        "FROM audit_event a WHERE action = 'users.profile.changed' ORDER BY occurred_at",
        {},
    )


def _comparable_problem(response: httpx.Response) -> dict[str, Any]:
    """El cuerpo de un problema sin lo que es propio de cada peticion."""
    body = dict(response.json())
    for key in [k for k in body if "request" in k or k == "instance"]:
        body.pop(key)
    return body


def _comparable_headers(response: httpx.Response) -> dict[str, str]:
    """Las cabeceras sin las propias de cada peticion (id, fecha) ni las que dependen del cuerpo."""
    per_request = {"date", "content-length", "x-request-id", "traceparent"}
    return {k: v for k, v in response.headers.items() if k not in per_request and "request" not in k}


async def test_put_jpeg_end_to_end_row_file_get_bootstrap_and_audit(ctx: _Ctx, client) -> None:
    me = await _account(ctx.env, "listener")

    response = await _put(client, me, _jpeg_with_exif())

    assert response.status_code == 200, response.text
    version = response.json()["avatar_version"]
    assert list(response.json()) == ["avatar_version"]
    row = await _avatar_row(ctx.env, me.user_id)
    assert row is not None
    assert _FILE_KEY.match(row["file_key"])
    assert row["content_type"] == "image/jpeg"
    assert (row["width"], row["height"]) == (512, 512)
    assert ctx.files() == [row["file_key"]]
    stored = (ctx.avatars / row["file_key"]).read_bytes()
    assert row["bytes"] == len(stored)

    served = await client.get(_AVATAR_PATH, headers=me.headers)
    assert served.status_code == 200
    assert served.content == stored
    assert served.headers["content-type"] == row["content_type"]
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["cache-control"] == "private, no-cache"
    decoded = Image.open(io.BytesIO(served.content))
    assert len(decoded.getexif()) == 0
    assert b"Exif" not in served.content and b"GPS" not in served.content
    assert decoded.size == (512, 512)

    bootstrap = await client.get(_BOOTSTRAP_PATH, headers=me.headers)
    assert bootstrap.json()["user"]["avatar_version"] == version

    audit = await _avatar_audit(ctx.env)
    assert len(audit) == 1
    assert audit[0]["change_summary"] == {"field": "avatar", "changed": True}
    assert audit[0]["actor_user_id"] == me.user_id
    assert row["file_key"] not in audit[0]["doc"] and version not in audit[0]["doc"]


async def test_second_put_png_replaces_row_and_removes_the_previous_file(ctx: _Ctx, client) -> None:
    me = await _account(ctx.env, "listener")
    first = await _put(client, me, _jpeg_with_exif())
    assert first.status_code == 200, first.text
    old_key = (await _avatar_row(ctx.env, me.user_id))["file_key"]

    second = await _put(client, me, _transparent_png())

    assert second.status_code == 200, second.text
    assert second.json()["avatar_version"] != first.json()["avatar_version"]
    row = await _avatar_row(ctx.env, me.user_id)
    assert row["file_key"] != old_key
    assert row["content_type"] == "image/png"
    assert not (ctx.avatars / old_key).exists()
    assert ctx.files() == [row["file_key"]]
    served = await client.get(_AVATAR_PATH, headers=me.headers)
    assert served.headers["content-type"] == "image/png"
    assert served.content == (ctx.avatars / row["file_key"]).read_bytes()


async def test_two_concurrent_puts_leave_exactly_the_file_the_row_points_to(ctx: _Ctx, client) -> None:
    me = await _account(ctx.env, "listener")
    second_client = ctx.client_from("127.0.0.2")

    responses = await asyncio.wait_for(
        asyncio.gather(_put(client, me, _jpeg_with_exif()), _put(second_client, me, _transparent_png())),
        _TIMEOUT_SECONDS,
    )

    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    row = await _avatar_row(ctx.env, me.user_id)
    assert ctx.files() == [row["file_key"]]
    # La version devuelta por la subida que gano es la de la fila.
    bootstrap = await client.get(_BOOTSTRAP_PATH, headers=me.headers)
    assert bootstrap.json()["user"]["avatar_version"] in {r.json()["avatar_version"] for r in responses}


async def test_delete_removes_row_and_file_and_is_idempotent(ctx: _Ctx, client) -> None:
    me = await _account(ctx.env, "listener")
    assert (await _put(client, me, _jpeg_with_exif())).status_code == 200

    first = await client.delete(_AVATAR_PATH, headers=me.headers)

    assert first.status_code == 204, first.text
    assert await _avatar_row(ctx.env, me.user_id) is None
    assert ctx.files() == []
    assert (await client.get(_AVATAR_PATH, headers=me.headers)).status_code == 404
    assert len(await _avatar_audit(ctx.env)) == 2  # subir y quitar

    second = await client.delete(_AVATAR_PATH, headers=me.headers)

    assert second.status_code == 204, second.text
    assert len(await _avatar_audit(ctx.env)) == 2  # quitar de nuevo no cambia nada: sin auditoria


async def test_body_limits_with_the_full_app(ctx: _Ctx, client) -> None:
    me = await _account(ctx.env, "listener")

    almost_two_mib = _noise_png_just_under_two_mib()
    assert 64 * 1024 < len(almost_two_mib) <= _TWO_MIB
    passes = await _put(client, me, almost_two_mib)
    assert passes.status_code == 200, passes.text

    too_big = await _put(client, me, b"\x00" * (_TWO_MIB + 1))
    assert too_big.status_code == 413
    assert too_big.json()["code"] == "users.avatar_too_large"

    other_route = await client.patch(
        _PROFILE_PATH, headers=me.headers, content=b"x" * (64 * 1024 + 1)
    )
    assert other_route.status_code == 413
    assert other_route.json()["code"] == "request.body_too_large"

    # La barra final es otra ruta exacta: no hereda el permiso de 2 MiB.
    slash = await _put(client, me, b"\x00" * (100 * 1024), path=_AVATAR_PATH + "/")
    assert slash.status_code == 413
    assert slash.json()["code"] == "request.body_too_large"


async def test_user_avatar_route_hides_existence_behind_identical_404(ctx: _Ctx, client) -> None:
    owner = await _account(ctx.env, "owner")
    mine = await _account(ctx.env, "listener")
    other_with_avatar = await _account(ctx.env, "listener")
    other_without_avatar = await _account(ctx.env, "listener")
    jpeg = _jpeg_with_exif()
    assert (await _put(client, mine, jpeg)).status_code == 200
    assert (await _put(ctx.client_from("127.0.0.3"), other_with_avatar, jpeg)).status_code == 200
    own_row = await _avatar_row(ctx.env, mine.user_id)
    other_row = await _avatar_row(ctx.env, other_with_avatar.user_id)

    own = await client.get(f"/api/v1/users/{mine.user_id}/avatar", headers=mine.headers)
    assert own.status_code == 200
    assert own.content == (ctx.avatars / own_row["file_key"]).read_bytes()

    forbidden = await client.get(f"/api/v1/users/{other_with_avatar.user_id}/avatar", headers=mine.headers)
    no_avatar = await client.get(f"/api/v1/users/{other_without_avatar.user_id}/avatar", headers=mine.headers)
    random_id = await client.get(f"/api/v1/users/{uuid.uuid4()}/avatar", headers=mine.headers)
    real_404 = await client.get(_AVATAR_PATH, headers=other_without_avatar.headers)
    assert real_404.status_code == 404
    for response in (forbidden, no_avatar, random_id):
        assert response.status_code == 404
        assert _comparable_problem(response) == _comparable_problem(real_404)
        assert _comparable_headers(response) == _comparable_headers(real_404)
        assert response.content != jpeg

    allowed = await client.get(f"/api/v1/users/{other_with_avatar.user_id}/avatar", headers=owner.headers)
    assert allowed.status_code == 200
    assert allowed.content == (ctx.avatars / other_row["file_key"]).read_bytes()


@pytest.mark.parametrize("hostile_key", ["../x", "A" * 32, "a" * 31, "g" * 32, "a" * 33])
async def test_hostile_file_key_is_rejected_by_the_check(ctx: _Ctx, hostile_key: str) -> None:
    me = await _account(ctx.env, "listener")

    with pytest.raises(IntegrityError, match="ck_user_avatar_file_key"):
        async with ctx.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO user_avatar (user_id, file_key, content_type, width, height, bytes) "
                    "VALUES (:id, :key, 'image/png', 512, 512, 10)"
                ),
                {"id": me.user_id, "key": hostile_key},
            )

    assert await _avatar_row(ctx.env, me.user_id) is None


async def test_gif_content_type_is_rejected_by_the_check(ctx: _Ctx) -> None:
    me = await _account(ctx.env, "listener")

    with pytest.raises(IntegrityError, match="ck_user_avatar_content_type"):
        async with ctx.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO user_avatar (user_id, file_key, content_type, width, height, bytes) "
                    "VALUES (:id, :key, 'image/gif', 512, 512, 10)"
                ),
                {"id": me.user_id, "key": uuid.uuid4().hex},
            )

    assert await _avatar_row(ctx.env, me.user_id) is None


async def test_grants_app_role_has_crud_and_worker_role_has_nothing(ctx: _Ctx) -> None:
    async def privilege(role: str, name: str) -> bool:
        rows = await _fetch(
            ctx.env, "SELECT has_table_privilege(:role, 'user_avatar', :priv) AS granted", {"role": role, "priv": name}
        )
        return bool(rows[0]["granted"])

    app_role = ctx.env.settings.db_app.user
    worker_role = ctx.env.settings.db_worker.user
    for name in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        assert await privilege(app_role, name), f"{app_role} sin {name}"
        assert not await privilege(worker_role, name), f"{worker_role} con {name}"


async def test_deleting_the_user_cascades_the_row_and_the_sweeper_removes_the_orphan_file(
    ctx: _Ctx, client
) -> None:
    doomed = await _account(ctx.env, "listener")
    survivor = await _account(ctx.env, "listener")
    jpeg = _jpeg_with_exif()
    assert (await _put(client, doomed, jpeg)).status_code == 200
    assert (await _put(ctx.client_from("127.0.0.4"), survivor, jpeg)).status_code == 200
    doomed_key = (await _avatar_row(ctx.env, doomed.user_id))["file_key"]
    survivor_key = (await _avatar_row(ctx.env, survivor.user_id))["file_key"]

    # El camino real de borrado (pseudonimiza la auditoria de la subida, que referencia al usuario).
    await delete_user(ctx.env.settings, TEST_KEYRING, doomed.username)

    assert await _avatar_row(ctx.env, doomed.user_id) is None
    assert (ctx.avatars / doomed_key).exists()  # la CASCADE no toca el disco
    # Un temporal propio y viejo tambien se recoge; uno ajeno no.
    (ctx.avatars / ".tmp-deadbeef").write_bytes(b"x")
    (ctx.avatars / "notes.txt").write_bytes(b"x")

    sweeper = AvatarOrphanSweeper(
        engine=ctx.env.app_engine,
        artwork_root=ctx.root,
        grace_seconds=0,
        clock=lambda: time.time() + 5,  # los ficheros acaban de crearse: el margen evita depender de la resolucion del mtime
    )
    removed = await asyncio.wait_for(sweeper.sweep_once(), _TIMEOUT_SECONDS)

    assert removed == 2
    assert not (ctx.avatars / doomed_key).exists()
    assert not (ctx.avatars / ".tmp-deadbeef").exists()
    assert (ctx.avatars / survivor_key).exists()
    assert (ctx.avatars / "notes.txt").exists()


async def test_raw_delete_of_app_user_cascades_the_avatar_row(ctx: _Ctx) -> None:
    me = await _account(ctx.env, "listener")
    async with ctx.env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO user_avatar (user_id, file_key, content_type, width, height, bytes) "
                "VALUES (:id, :key, 'image/png', 512, 512, 10)"
            ),
            {"id": me.user_id, "key": uuid.uuid4().hex},
        )
    assert await _avatar_row(ctx.env, me.user_id) is not None

    async with ctx.env.owner_engine.begin() as connection:
        await connection.execute(text("DELETE FROM app_user WHERE id = :id"), {"id": me.user_id})

    assert await _avatar_row(ctx.env, me.user_id) is None


async def test_eleventh_put_in_a_minute_for_one_account_is_429_before_the_body_is_read(ctx: _Ctx) -> None:
    me = await _account(ctx.env, "listener")
    tiny_invalid = b"not an image"
    # La undecima lleva una imagen valida: de leerse el cuerpo antes de limitar daria 200, no 429.
    # (Un cuerpo de 2 MiB + 1 no sirve: el middleware global lo corta con 413 antes de llegar a la ruta.)
    valid_image = _jpeg_with_exif()

    # Una IP distinta por peticion: el limitador por IP (10/min) no interviene; solo el de la cuenta.
    statuses = []
    for index in range(11):
        body = valid_image if index == 10 else tiny_invalid
        response = await _put(ctx.client_from(f"127.0.1.{index + 1}"), me, body)
        statuses.append(response.status_code)

    assert statuses[:10] == [415] * 10, statuses  # llegaron a leer el cuerpo
    assert statuses[10] == 429, statuses
    assert response.json()["code"] == "rate_limited"
    assert "retry-after" in response.headers
    assert ctx.files() == []
