"""Mide qué pasa al cambiar `MELORA_PUBLIC_URL` después del primer arranque del compose de despliegue.

Un único par de comillas iguales alrededor del valor se acepta; unas comillas desparejadas se rechazan
y el error las rechaza sin repetir el valor recibido.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

import pytest

from tests.e2e.conftest import ComposeStack
from tests.e2e.secret import Secret

pytestmark = pytest.mark.e2e

INVITATION_CLIENT_BASE = "http://10.9.9.9:9000"
SETTLE_TIMEOUT_SECONDS = 120
WORKER_STABLE_SECONDS = 15
FAILED_STATES = ("exited", "restarting", "dead")

PER_SERVICE_OVERRIDE = """\
services:
  api:
    environment:
      MELORA_PUBLIC_URL: "${E2E_API_PUBLIC_URL:-}"
  worker:
    environment:
      MELORA_PUBLIC_URL: "${E2E_WORKER_PUBLIC_URL:-}"
"""


@dataclass
class Outcome:
    api_state: str
    api_health: str
    worker_state: str
    api_log: str
    worker_log: str
    invitation_link: str | None = None
    link_uses_public_url: bool | None = None

    @property
    def api_up(self) -> bool:
        return self.api_state == "running" and self.api_health in ("healthy", "")

    @property
    def worker_up(self) -> bool:
        return self.worker_state == "running"


def _service_states(stack: ComposeStack) -> dict[str, dict[str, str]]:
    output = stack.compose("ps", "--all", "--format", "json", check=False).stdout
    states: dict[str, dict[str, str]] = {}
    for line in output.splitlines():
        if line.strip().startswith("{"):
            row = json.loads(line)
            states[row["Service"]] = row
    return states


def _tail(stack: ComposeStack, service: str) -> str:
    text = stack.compose("logs", "--no-color", "--tail", "12", service, check=False).stdout
    return "\n".join(line.split("|", 1)[-1].strip() for line in text.splitlines())


def _post_json(url: str, body: dict, token: Secret | None = None) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token.value}"
    # Un `Secret` dentro del cuerpo se serializa con su valor, pero en una traza de pytest sale como `<***>`.
    request = urllib.request.Request(
        url, data=json.dumps(body, default=lambda secret: secret.value).encode(), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, {}


def _find_token(payload: dict) -> Secret | None:
    access_token = payload.get("access_token")
    if isinstance(access_token, str):
        return Secret(access_token) if access_token else None
    for value in payload.values():
        if isinstance(value, dict):
            found = _find_token(value)
            if found:
                return found
    return None


def _create_invitation(stack: ComposeStack) -> tuple[str | None, bool | None]:
    status, login = _post_json(
        f"{stack.base_url}/api/v1/auth/login",
        {"username": stack.owner_username, "password": Secret(stack.owner_password)},
    )
    token = _find_token(login)
    login_succeeded = status == 200 and token is not None
    assert login_succeeded, f"login del Owner devolvió {status}"
    status, created = _post_json(
        f"{stack.base_url}/api/v1/admin/invitations",
        {"role": "listener", "expires_in_days": 1, "client_base_url": INVITATION_CLIENT_BASE},
        token,
    )
    assert status == 201, f"crear invitación devolvió {status}"
    return created["link"], created["link_uses_public_url"]


def apply_and_measure(stack: ComposeStack, **env: str | None) -> Outcome:
    """Cambia el env-file, recrea la pila sin esperar salud y mide cómo queda."""
    stack.rewrite_env(**env)
    stack.compose("up", "-d", check=False)
    started = time.monotonic()
    while True:
        states = _service_states(stack)
        api = states.get("api", {})
        worker = states.get("worker", {})
        api_state, api_health = api.get("State", ""), api.get("Health", "")
        worker_state = worker.get("State", "")
        api_settled = api_state in FAILED_STATES or (api_state == "running" and api_health != "starting")
        elapsed = time.monotonic() - started
        worker_settled = worker_state in FAILED_STATES or (
            worker_state == "running" and elapsed > WORKER_STABLE_SECONDS
        )
        if (api_settled and worker_settled) or elapsed > SETTLE_TIMEOUT_SECONDS:
            break
        time.sleep(2)
    outcome = Outcome(
        api_state=api_state,
        api_health=api_health,
        worker_state=worker_state,
        api_log=_tail(stack, "api"),
        worker_log=_tail(stack, "worker"),
    )
    if outcome.api_up:
        outcome.invitation_link, outcome.link_uses_public_url = _create_invitation(stack)
    return outcome


@pytest.fixture(scope="module")
def stack(compose_stack_factory: Callable[..., ComposeStack]) -> ComposeStack:
    return compose_stack_factory()


@pytest.fixture(scope="module")
def per_service_stack(
    compose_stack_factory: Callable[..., ComposeStack], tmp_path_factory: pytest.TempPathFactory
) -> ComposeStack:
    override = tmp_path_factory.mktemp("url-override") / "per-service.yml"
    override.write_text(PER_SERVICE_OVERRIDE, encoding="utf-8")
    return compose_stack_factory(extra_compose_files=(override,))


def _report(name: str, outcome: Outcome) -> None:
    print(
        f"\n[{name}] api={outcome.api_state}/{outcome.api_health} worker={outcome.worker_state} "
        f"link={outcome.invitation_link and outcome.invitation_link.split('?')[0][:80]} "
        f"uses_public={outcome.link_uses_public_url}\n  api_log: {outcome.api_log[-400:]!r}"
        f"\n  worker_log: {outcome.worker_log[-400:]!r}"
    )


INVALID_URL_EXPECTATION = "esperaba algo como http://192.168.1.10:8000"
# Las comillas simples externas las consume el env-file: al contenedor llegan las dobles.
LITERAL_QUOTES = "'\"http://192.168.1.50:8000\"'"
UNBALANCED_QUOTES = "'\"http://192.168.1.50:8000'"
# Un valor que no es una URL http(s) limpia no se repite: el error lo enmascara.
RECEIVED_UNBALANCED_VALUE = "recibido <***>"
RAW_UNBALANCED_VALUE = '"http://192.168.1.50:8000'
# La comilla inicial impide reconocer el esquema: el motivo se fija para que otro rechazo no pase por éste.
SCHEME_REJECTION_REASON = "el esquema debe ser http o https"
VALID_BASE = "http://192.168.1.50:8000"


def _assert_both_up(outcome: Outcome, expected_link_base: str, *, uses_public_url: bool) -> None:
    assert outcome.api_up and outcome.worker_up
    assert outcome.invitation_link is not None
    assert outcome.invitation_link.startswith(f"{expected_link_base}/invite/")
    assert outcome.link_uses_public_url is uses_public_url


def _assert_rejected_scheme(outcome: Outcome, service: str) -> None:
    log = outcome.api_log if service == "api" else outcome.worker_log
    assert SCHEME_REJECTION_REASON in log
    assert RECEIVED_UNBALANCED_VALUE in log
    assert RAW_UNBALANCED_VALUE not in log
    assert INVALID_URL_EXPECTATION in log
    # El proceso sale con código 2 y el compose lo reinicia en bucle.
    state = outcome.api_state if service == "api" else outcome.worker_state
    assert state == "restarting"


def test_arranque_sano_sin_la_variable(stack: ComposeStack) -> None:
    outcome = apply_and_measure(stack, MELORA_PUBLIC_URL=None)
    _report("sin variable", outcome)
    _assert_both_up(outcome, INVITATION_CLIENT_BASE, uses_public_url=False)


@pytest.mark.parametrize(
    "name, value, expected_link_base",
    [
        ("anadida", "http://192.168.1.50:8000", "http://192.168.1.50:8000"),
        ("otro_puerto", "http://192.168.1.50:9000", "http://192.168.1.50:9000"),
        ("barra_final", "http://192.168.1.50:8000/", "http://192.168.1.50:8000"),
        ("subdirectorio", "https://host.example/melora", "https://host.example/melora"),
        ("https", "https://melora.example", "https://melora.example"),
        # Las comillas simples externas las consume el env-file; las dobles llegan al contenedor.
        ("espacios", "'  http://192.168.1.50:8000  '", "http://192.168.1.50:8000"),
    ],
)
def test_valores_aceptados(stack: ComposeStack, name: str, value: str, expected_link_base: str) -> None:
    outcome = apply_and_measure(stack, MELORA_PUBLIC_URL=value)
    _report(name, outcome)
    _assert_both_up(outcome, expected_link_base, uses_public_url=True)


def test_vaciar_la_variable_vuelve_a_la_base_del_cliente(stack: ComposeStack) -> None:
    outcome = apply_and_measure(stack, MELORA_PUBLIC_URL="")
    _report("vacia", outcome)
    _assert_both_up(outcome, INVITATION_CLIENT_BASE, uses_public_url=False)


def test_comillas_literales_se_aceptan(stack: ComposeStack) -> None:
    outcome = apply_and_measure(stack, MELORA_PUBLIC_URL=LITERAL_QUOTES)
    _report("comillas_literales", outcome)
    _assert_both_up(outcome, VALID_BASE, uses_public_url=True)


def test_comillas_desparejadas_impiden_arrancar_la_api(stack: ComposeStack) -> None:
    outcome = apply_and_measure(stack, MELORA_PUBLIC_URL=UNBALANCED_QUOTES)
    _report("comillas_desparejadas", outcome)
    _assert_rejected_scheme(outcome, "api")
    # El worker depende de que la api esté sana, así que ni siquiera llega a crearse.
    assert outcome.worker_state == "created"
    assert outcome.worker_log == ""
    assert outcome.invitation_link is None


def test_api_con_comillas_y_worker_valida(per_service_stack: ComposeStack) -> None:
    outcome = apply_and_measure(
        per_service_stack,
        E2E_API_PUBLIC_URL=LITERAL_QUOTES,
        E2E_WORKER_PUBLIC_URL=VALID_BASE,
    )
    _report("api con comillas / worker valida", outcome)
    _assert_both_up(outcome, VALID_BASE, uses_public_url=True)


def test_api_valida_y_worker_con_comillas(per_service_stack: ComposeStack) -> None:
    outcome = apply_and_measure(
        per_service_stack,
        E2E_API_PUBLIC_URL=VALID_BASE,
        E2E_WORKER_PUBLIC_URL=LITERAL_QUOTES,
    )
    _report("api valida / worker con comillas", outcome)
    _assert_both_up(outcome, VALID_BASE, uses_public_url=True)


def test_api_valida_y_worker_con_comillas_desparejadas(per_service_stack: ComposeStack) -> None:
    outcome = apply_and_measure(
        per_service_stack,
        E2E_API_PUBLIC_URL=VALID_BASE,
        E2E_WORKER_PUBLIC_URL=UNBALANCED_QUOTES,
    )
    _report("api valida / worker desparejada", outcome)
    # La api sigue sirviendo y emite enlaces; sólo el worker cae en bucle.
    assert outcome.api_up
    assert outcome.invitation_link is not None
    assert outcome.invitation_link.startswith(f"{VALID_BASE}/invite/")
    _assert_rejected_scheme(outcome, "worker")


def test_api_y_worker_con_valores_validos_distintos(per_service_stack: ComposeStack) -> None:
    outcome = apply_and_measure(
        per_service_stack,
        E2E_API_PUBLIC_URL="http://192.168.1.50:8000",
        E2E_WORKER_PUBLIC_URL="http://192.168.1.60:8000",
    )
    _report("api y worker validas distintas", outcome)
    # Arrancan los dos sin avisar de la discrepancia; el enlace usa el valor de la api.
    _assert_both_up(outcome, "http://192.168.1.50:8000", uses_public_url=True)
