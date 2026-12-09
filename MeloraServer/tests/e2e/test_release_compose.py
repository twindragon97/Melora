"""La pila de la release arranca limpia, atiende a un usuario real y sobrevive a un reinicio.

Cubre, sobre el compose de despliegue tal cual: salud tras un arranque limpio, login del Owner con la contraseña
del env-file (y rechazo de una incorrecta), una lectura autenticada que no sale a internet, el primer evento del
flujo SSE y un reinicio de la pila que conserva lo creado por el usuario.

Lo que NO se repite aquí porque ya vive en `test_restore_fresh_instance.py`: la copia de seguridad real y su
restauración en una instancia nueva.

Lo que se omite a propósito: pedir una descarga. No hay proveedor de descargas falso y la petición real
necesitaría red externa, que una prueba de la release no debe exigir.
"""

from __future__ import annotations

import time
import urllib.request
from contextlib import closing

import pytest

from .secret import Secret
from .test_restore_fresh_instance import http_json, owner_login

pytestmark = pytest.mark.e2e

SSE_FIRST_EVENT_TIMEOUT_SECONDS = 20
PLAYLIST_NAME = "release-compose-smoke"


def login_token(stack) -> Secret:
    status, token = owner_login(stack, stack.owner_username, Secret(stack.owner_password))
    assert status == 200, f"el login del Owner dio {status}"
    assert token, "el login no devolvió access_token"
    return token


def playlist_names(stack, token: Secret) -> list[str]:
    status, body = http_json(f"{stack.base_url}/api/v1/me/playlists", token=token)
    assert status == 200, f"listar playlists dio {status}"
    return [item["name"] for item in body["items"]]


def first_sse_event(stack, token: Secret) -> tuple[str, str]:
    """(tipo, datos) del primer evento del flujo; cierra la conexión siempre."""
    request = urllib.request.Request(
        f"{stack.base_url}/api/v1/events",
        headers={"Authorization": f"Bearer {token.value}", "Accept": "text/event-stream"},
    )
    event_type = ""
    deadline = time.monotonic() + SSE_FIRST_EVENT_TIMEOUT_SECONDS
    # El plazo del socket vale por lectura, no en total: con latidos del servidor cada pocos segundos el
    # bucle puede pasar del plazo como mucho una lectura. Un timeout de socket lanza, así que no se queda colgado.
    with closing(urllib.request.urlopen(request, timeout=SSE_FIRST_EVENT_TIMEOUT_SECONDS)) as response:
        assert response.status == 200
        assert response.headers.get_content_type() == "text/event-stream"
        while time.monotonic() < deadline:
            raw_line = response.readline()
            assert raw_line != b"", "el servidor cerró el flujo SSE antes de entregar ningún evento"
            line = raw_line.decode("utf-8").rstrip("\r\n")
            if line.startswith("event:"):
                event_type = line.partition(":")[2].strip()
            elif line.startswith("data:") and event_type:
                return event_type, line.partition(":")[2].strip()
    raise AssertionError("el flujo SSE no entregó ningún evento a tiempo")


def test_clean_start_is_healthy_and_login_works(compose_stack):
    with urllib.request.urlopen(f"{compose_stack.base_url}/healthz", timeout=10) as response:
        assert response.status == 200

    login_token(compose_stack)

    status, body = http_json(
        f"{compose_stack.base_url}/api/v1/auth/login", method="POST",
        body={"username": compose_stack.owner_username, "password": "contraseña-incorrecta-e2e"},
    )
    assert status == 401, f"una contraseña incorrecta dio {status}"
    # Booleanos fuera del assert: la introspección de pytest volcaría el cuerpo, y con él un token si lo hubiera.
    expected_code = (body or {}).get("code") == "auth.invalid_credentials"
    leaked_token = "access_token" in (body or {})
    assert expected_code, "el rechazo no lleva el código esperado"
    assert not leaked_token, "el rechazo devolvió un token"


def test_authenticated_reads_work_without_internet(compose_stack):
    token = login_token(compose_stack)

    status, summary = http_json(f"{compose_stack.base_url}/api/v1/me/library/summary", token=token)
    assert status == 200, f"el resumen de la biblioteca dio {status}"
    assert isinstance(summary, dict)

    # Llamadas fuera del assert: su introspección volcaría los argumentos, token incluido.
    names = playlist_names(compose_stack, token)
    assert isinstance(names, list)

    status, _ = http_json(f"{compose_stack.base_url}/api/v1/me/library/summary")
    assert status == 401, "una lectura sin token debe rechazarse"


def test_sse_stream_sends_hello(compose_stack):
    event_type, data = first_sse_event(compose_stack, login_token(compose_stack))
    assert event_type == "hello"
    assert data.startswith("{")


def test_restart_keeps_health_login_and_user_data(compose_stack):
    token = login_token(compose_stack)
    status, _ = http_json(
        f"{compose_stack.base_url}/api/v1/me/playlists", method="POST",
        body={"name": PLAYLIST_NAME}, token=token,
    )
    assert status == 201, f"crear la playlist dio {status}"
    names_before = playlist_names(compose_stack, token)
    assert PLAYLIST_NAME in names_before

    # `down` sin `-v` elimina los contenedores y conserva los volúmenes; `up` los recrea, como una actualización.
    compose_stack.compose("down")
    compose_stack.up()

    with urllib.request.urlopen(f"{compose_stack.base_url}/healthz", timeout=10) as response:
        assert response.status == 200
    new_token = login_token(compose_stack)
    names_after = playlist_names(compose_stack, new_token)
    assert PLAYLIST_NAME in names_after
