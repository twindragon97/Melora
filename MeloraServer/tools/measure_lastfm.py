"""Mediciones M1-M12 y M14 de M22 contra la API real de Last.fm. Lo ejecuta el owner a mano.

Las pruebas nunca tocan la red (ver tests/unit/test_measure_lastfm.py). Especificación:
docs/research/lastfm-official/guia-implementacion-m22.md §4.1 y §4.2.

AVISO: M3, M4, M5 y M12 escriben ESCUCHAS PERMANENTES en el perfil público de Last.fm: no hay
método de API para borrarlas. M2, M6 y M7 también, SI Last.fm no filtra "Unknown Artist". M8 deja un "Scrobbling now" un rato y M9 un corazón en la pista
de prueba hasta M11. Por eso esos pasos exigen --acepto-perfil-publico. Los datos de prueba
usan nombres inconfundibles ("Melora Prueba Ñandú", "Canción de prueba N").

Qué imprime: sólo formas (código HTTP, nombres de claves, tipos, longitudes, recuentos, códigos
de error, ignoredMessage, nombres de cabecera) y los nombres de las pistas de prueba. Nunca la
clave de API, el secreto, la sesión (sk), api_sig ni la petición. Única excepción, avisada: la
URL de autorización de la sesión, que hay que abrir en el navegador.

La sesión (sk) vive sólo en memoria. El guion no toca la base de datos, no abre `.env`, no lee
la entrada estándar y se corta solo a los --limite-total-segundos.

Ejecución (PowerShell, desde MeloraServer). La imagen NO incluye `tools/` (el Dockerfile sólo
copia pyproject.toml y README.md; el paquete `melora` va en /app/.venv, que está en el PATH, y
el usuario `melora` puede ejecutar Python), así que hay que copiarlo:

    docker compose -f docker-compose.yml -f docker-compose.dev.yml cp tools/measure_lastfm.py api:/tmp/measure_lastfm.py
    docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api python /tmp/measure_lastfm.py --pasos M1,M2,M7 --acepto-perfil-publico

No hagas `rm` del fichero en /tmp: dentro del contenedor ya falló con "Operation not permitted"
y desaparece al recrear el contenedor. Orden recomendado, en EJECUCIONES SEPARADAS (cada una con
su `exec ... --pasos X`; la bandera --acepto-perfil-publico sólo desde la 2):

    (1) --pasos M1                      sin bandera: no escribe nada
    (2) --pasos M2,M7,M6                puede dejar escuchas sólo si Last.fm no filtra "Unknown Artist"
    (3) --pasos M10,M9,M11              deja un corazón entre M9 y M11
    (4) --pasos M8                      "Scrobbling now" un rato
    (5) --pasos M3,M4,M5                escuchas permanentes

M12 sólo en esa misma ejecución si se quiere (--pasos M3,M4,M5,M12): reenvía la pista de M3, así
que exige M3 antes en la MISMA ejecución. M6 y M7 sueltos salen como saltados (necesitan que M2
haya filtrado en esa misma ejecución). M14 va siempre en su propia ejecución y la última. M13 no
tiene guion; M15 se ve a ojo en la URL de autorización.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import time
import xml.etree.ElementTree as ET  # noqa: S405 - respuestas de Last.fm; sólo se leen etiquetas
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

import httpx

from melora.providers.lastfm_client import API_URL, AUTHORIZE_URL, sign_params

USER_AGENT = "Melora-M22-measure/1.0 (self-hosted; owner-run measurement)"
REQUEST_TIMEOUT = httpx.Timeout(10.0)
DEFAULT_TOTAL_LIMIT_SECONDS = 1500
MAX_TOTAL_LIMIT_SECONDS = 3600
DEFAULT_WAIT_SECONDS = 120
MAX_WAIT_SECONDS = 600
SESSION_POLL_SECONDS = 5
SESSION_POLL_ATTEMPTS = 60  # 5 minutos
BAD_SIGNATURE = "0" * 32
ARTIST_IGNORED_CODE = "1"  # docs/research/lastfm-official/b-scrobbling.md: 1 = artista ignorado/filtrado
# Método -> qué puede quedar si la petición se pierde por tiempo agotado.
LOST_WRITE_EFFECT = {
    "track.scrobble": "la escucha PUDO llegar a Last.fm; mira tu perfil",
    "track.love": "el corazón PUDO quedar puesto; quítalo con --pasos M11",
}
# El ejemplo oficial usa <ignoredmessage> y la documentación del método ignoredMessage; no se sabe
# cuál llega en JSON, así que se busca sin distinguir mayúsculas y se imprime la grafía recibida.
IGNORED_MESSAGE_KEY = "ignoredmessage"
HEART_LEFT_LINE = "quedó un corazón en la pista de prueba; se quita con --pasos M11"
# Fallos en los que la petición ya pudo haber salido y el servidor aplicarla.
MAYBE_DELIVERED_ERRORS = (httpx.TimeoutException, httpx.ReadError, httpx.RemoteProtocolError)
MAX_ITEMS_SHOWN = 12
MAX_DEPTH = 8
LOVED_PAGE_SIZE = 50

TEST_ARTIST = "Melora Prueba Ñandú"
FILTER_ARTIST = "Unknown Artist"
TEST_ALBUM = "Álbum de prueba Melora"


def track_name(number: int) -> str:
    return f"Canción de prueba {number}"


# Únicos textos libres que se imprimen tal cual.
SAFE_STRINGS = frozenset(
    {TEST_ARTIST, FILTER_ARTIST, TEST_ALBUM, *(track_name(n) for n in range(0, 20))}
)
# Claves cuyo valor son recuentos o códigos numéricos; sólo se imprimen si son dígitos.
VALUE_KEYS = frozenset({"accepted", "ignored", "code", "error", "corrected", "status_code"})

WRITE_STEPS: dict[str, str] = {
    "M2": "puede dejar: nada si Last.fm filtra 'Unknown Artist'; si no, una ESCUCHA PERMANENTE en tu perfil público",
    "M6": "puede dejar: nada si Last.fm filtra 'Unknown Artist'; si no, hasta 11 ESCUCHAS PERMANENTES en tu perfil público",
    "M7": "puede dejar: nada si Last.fm filtra 'Unknown Artist'; si no, una ESCUCHA PERMANENTE en tu perfil público",
    "M3": "escribe una ESCUCHA PERMANENTE en tu perfil público de Last.fm (no se puede borrar por API)",
    "M4": "escribe una ESCUCHA PERMANENTE en tu perfil público de Last.fm (no se puede borrar por API)",
    "M5": "escribe DOS ESCUCHAS PERMANENTES en tu perfil público de Last.fm, TRES si Last.fm no filtra 'Unknown Artist' (no se pueden borrar por API)",
    "M8": "muestra 'Scrobbling now' con una pista de prueba en tu perfil un rato",
    "M9": "deja un corazón en una pista de prueba hasta que M11 lo quite",
    "M12": "puede dejar una ESCUCHA DUPLICADA PERMANENTE en tu perfil público",
}
SCRIPTED_STEPS = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "M10", "M11", "M12", "M14")


# --------------------------------------------------------------------------- formas


def _leaf_description(key: str, parent: str, value: Any, echoed: Sequence[str]) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return f"bool={value}"
    if isinstance(value, (int, float)):
        return f"número={value}" if key in VALUE_KEYS else "número"
    if isinstance(value, str):
        if value in SAFE_STRINGS:
            return f"str={value!r}"
        if key in VALUE_KEYS and value.isdigit():
            return f"str={value}"
        # Los valores de SAFE_STRINGS (p. ej. "Unknown Artist") no cuentan como eco: ya se imprimen tal cual.
        unsafe_echoed = [sent for sent in echoed if sent not in SAFE_STRINGS]
        if key == "#text" and parent.lower() == IGNORED_MESSAGE_KEY and not any(sent in value for sent in unsafe_echoed):
            return f"str={value[:80]!r}"
        return f"str(len={len(value)})"
    return type(value).__name__


def shape_lines(value: Any, key: str = "raiz", parent: str = "", depth: int = 0, echoed: Sequence[str] = ()) -> Iterator[str]:
    pad = "    " + "  " * depth
    if isinstance(value, dict):
        yield f"{pad}{key}: objeto({len(value)} claves)"
        if depth < MAX_DEPTH:
            for child_key, child in value.items():
                yield from shape_lines(child, child_key, key, depth + 1, echoed)
    elif isinstance(value, list):
        yield f"{pad}{key}: array(len={len(value)})"
        if depth < MAX_DEPTH:
            for index, item in enumerate(value[:MAX_ITEMS_SHOWN]):
                yield from shape_lines(item, f"[{index}]", key, depth + 1, echoed)
        if len(value) > MAX_ITEMS_SHOWN:
            yield f"{pad}  ... ({len(value) - MAX_ITEMS_SHOWN} más)"
    else:
        yield f"{pad}{key}: {_leaf_description(key, parent, value, echoed)}"


def _xml_value(name: str, value: str) -> str:
    if value in SAFE_STRINGS:
        return repr(value)
    if name in VALUE_KEYS and value.isdigit():
        return value
    if name == "status" and value in {"ok", "failed"}:
        return value
    return f"str(len={len(value)})"


def xml_lines(element: ET.Element, depth: int = 0) -> Iterator[str]:
    pad = "    " + "  " * depth
    attributes = ", ".join(f"{name}={_xml_value(name, value)}" for name, value in element.attrib.items())
    text = (element.text or "").strip()
    line = f"{pad}<{element.tag}"
    if attributes:
        line += f" [{attributes}]"
    if text:
        line += f" texto={repr(text) if text in SAFE_STRINGS else f'str(len={len(text)})'}"
    yield line + ">"
    if depth < MAX_DEPTH:
        children = list(element)
        for child in children[:MAX_ITEMS_SHOWN]:
            yield from xml_lines(child, depth + 1)
        if len(children) > MAX_ITEMS_SHOWN:
            yield f"{pad}  ... ({len(children) - MAX_ITEMS_SHOWN} más)"


# --------------------------------------------------------------------------- respuesta


@dataclass
class Reply:
    http_status: int
    header_names: list[str]
    body: Any  # dict | list (JSON), ET.Element (XML) o None si no se pudo leer
    error_code: int | None
    message_length: int | None
    message_repeats_params: bool
    sent_values: list[str] = field(repr=False)


def _json_error(body: Any) -> tuple[int | None, str | None]:
    if isinstance(body, dict) and "error" in body:
        try:
            code = int(body["error"])
        except (TypeError, ValueError):
            return -1, None
        message = body.get("message")
        return code, message if isinstance(message, str) else None
    return None, None


def _xml_error(root: ET.Element) -> tuple[int | None, str | None]:
    error = root.find("error")
    if root.get("status") != "failed" or error is None:
        return None, None
    try:
        code = int(error.get("code", "-1"))
    except ValueError:
        code = -1
    return code, error.text or ""


def _parse_body(response: httpx.Response, *, xml: bool) -> tuple[Any, int | None, str | None]:
    try:
        if xml:
            root = ET.fromstring(response.content)  # noqa: S314
            return (root, *_xml_error(root))
        body = response.json()
    except (ValueError, ET.ParseError):
        return None, None, None
    return (body, *_json_error(body))


# --------------------------------------------------------------------------- escrobbles


@dataclass
class ScrobbleView:
    attr_present: bool
    accepted: int
    ignored: int
    form: str
    entry_count: int
    names: list[str]
    timestamps: list[str]
    ignored_codes: list[str]
    ignored_spellings: list[str]  # grafías de la clave/etiqueta ignoredMessage vistas, por entrada

    @property
    def code_readable(self) -> bool:
        """Falso si ninguna entrada trajo ignoredMessage: no se puede saber el motivo."""
        return bool(self.ignored_spellings)


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _json_scrobble_view(body: Any) -> ScrobbleView | None:
    scrobbles = body.get("scrobbles") if isinstance(body, dict) else None
    if not isinstance(scrobbles, dict):
        return None
    raw = scrobbles.get("scrobble")
    form = {dict: "objeto", list: "array"}.get(type(raw), "ausente")
    entries = [raw] if isinstance(raw, dict) else [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []
    names, timestamps, ignored_codes, spellings = [], [], [], []
    for entry in entries:
        track = entry.get("track")
        name = track.get("#text") if isinstance(track, dict) else track
        names.append(name if name in SAFE_STRINGS else "?")
        timestamps.append(str(entry.get("timestamp")))
        spelling = next((k for k in entry if isinstance(k, str) and k.lower() == IGNORED_MESSAGE_KEY), None)
        message = entry[spelling] if spelling is not None else None
        if spelling is not None:
            spellings.append(spelling)
        code = message.get("code") if isinstance(message, dict) else None
        if code is not None and str(code) != "0":
            ignored_codes.append(str(code))
    attr = scrobbles.get("@attr")
    attr_accepted = _as_int(attr.get("accepted")) if isinstance(attr, dict) else None
    attr_ignored = _as_int(attr.get("ignored")) if isinstance(attr, dict) else None
    attr_present = attr_accepted is not None and attr_ignored is not None
    return ScrobbleView(
        attr_present=attr_present,
        accepted=attr_accepted if attr_present else len(entries) - len(ignored_codes),
        ignored=attr_ignored if attr_present else len(ignored_codes),
        form=form,
        entry_count=len(entries),
        names=names,
        timestamps=timestamps,
        ignored_codes=ignored_codes,
        ignored_spellings=spellings,
    )


def _xml_scrobble_view(root: Any) -> ScrobbleView | None:
    scrobbles = root.find("scrobbles") if isinstance(root, ET.Element) else None
    if scrobbles is None:
        return None
    entries = scrobbles.findall("scrobble")
    names, timestamps, ignored_codes, spellings = [], [], [], []
    for entry in entries:
        name = entry.findtext("track") or ""
        names.append(name if name in SAFE_STRINGS else "?")
        timestamps.append(entry.findtext("timestamp") or "None")
        message = next((child for child in entry if child.tag.lower() == IGNORED_MESSAGE_KEY), None)
        if message is not None:
            spellings.append(message.tag)
        if message is not None and message.get("code", "0") != "0":
            ignored_codes.append(message.get("code", "0"))
    accepted = _as_int(scrobbles.get("accepted"))
    ignored = _as_int(scrobbles.get("ignored"))
    attr_present = accepted is not None and ignored is not None
    return ScrobbleView(
        attr_present=attr_present,
        accepted=accepted if attr_present else len(entries) - len(ignored_codes),
        ignored=ignored if attr_present else len(ignored_codes),
        form=f"etiquetas repetidas({len(entries)})",
        entry_count=len(entries),
        names=names,
        timestamps=timestamps,
        ignored_codes=ignored_codes,
        ignored_spellings=spellings,
    )


def scrobble_view(reply: Reply) -> ScrobbleView | None:
    if reply.http_status != 200 or reply.error_code is not None:
        return None
    if isinstance(reply.body, ET.Element):
        return _xml_scrobble_view(reply.body)
    return _json_scrobble_view(reply.body)


# --------------------------------------------------------------------------- medidor


class Measurer:
    def __init__(
        self,
        http: httpx.Client,
        api_key: str,
        shared_secret: str,
        *,
        out: Callable[[str], None],
        sleep: Callable[[float], None],
        clock: Callable[[], float],
    ) -> None:
        self._http = http
        self._api_key = api_key
        self._shared_secret = shared_secret
        self._out = out
        self._sleep = sleep
        self._session_key: str | None = None
        self._username: str | None = None
        self._timestamp_cursor = int(clock()) - 15
        self.m2_filtered = False
        self.m3_sent: tuple[str, str, int] | None = None
        self.heart_left = False

    def say(self, line: str) -> None:
        self._out(line)

    def next_timestamp(self) -> int:
        """Recientes (unos segundos) y distintos entre sí."""
        timestamp = self._timestamp_cursor
        self._timestamp_cursor -= 7
        return timestamp

    @property
    def username(self) -> str:
        assert self._username is not None
        return self._username

    def call(
        self,
        label: str,
        method: str,
        params: Mapping[str, str],
        *,
        signed: bool = True,
        with_session: bool = True,
        xml: bool = False,
        bad_signature: bool = False,
        show_body: bool = True,
        quiet: bool = False,
    ) -> Reply | None:
        payload = {"method": method, "api_key": self._api_key, **params}
        if with_session:
            payload["sk"] = self._session_key or ""
        if signed:
            payload["api_sig"] = BAD_SIGNATURE if bad_signature else sign_params(payload, self._shared_secret)
        if not xml:
            payload["format"] = "json"
        try:
            response = self._http.post(API_URL, data=payload, headers={"User-Agent": USER_AGENT})
        except httpx.HTTPError as exc:
            # Sólo la clase: str(exc) puede llevar la URL.
            self.say(f"[{label}] {method}: fallo de red ({type(exc).__name__})")
            if isinstance(exc, MAYBE_DELIVERED_ERRORS) and method in LOST_WRITE_EFFECT:
                self.say(f"  ATENCIÓN: sin respuesta completa; {LOST_WRITE_EFFECT[method]}")
            return None
        body, error_code, message = _parse_body(response, xml=xml)
        echoed = [v for k, v in payload.items() if k not in ("method", "format") and len(v) >= 4]
        reply = Reply(
            http_status=response.status_code,
            header_names=sorted({name.lower() for name in response.headers}),
            body=body,
            error_code=error_code,
            message_length=len(message) if message is not None else None,
            message_repeats_params=message is not None and any(value in message for value in echoed),
            sent_values=echoed,
        )
        if not quiet:
            self._describe(label, method, reply, show_body=show_body)
        return reply

    def _describe(self, label: str, method: str, reply: Reply, *, show_body: bool) -> None:
        self.say(f"[{label}] {method} -> HTTP {reply.http_status}")
        self.say(f"  cabeceras: {', '.join(reply.header_names)}")
        if reply.body is None:
            self.say("  cuerpo: no legible en el formato pedido")
        elif show_body:
            if isinstance(reply.body, ET.Element):
                self.say("  cuerpo XML (etiquetas y atributos):")
                for line in xml_lines(reply.body):
                    self.say(line)
            else:
                kind = "objeto" if isinstance(reply.body, dict) else "array" if isinstance(reply.body, list) else "otro"
                self.say(f"  cuerpo JSON: {kind}")
                for line in shape_lines(reply.body, echoed=reply.sent_values):
                    self.say(line)
        if reply.error_code is not None:
            self.say(
                f"  error de Last.fm: código {reply.error_code}; message: str(len={reply.message_length}); "
                f"message repite parámetros enviados: {'sí' if reply.message_repeats_params else 'no'}"
            )

    def verdict(self, step: str, condition: bool, why: str) -> bool:
        self.say(f"[{step}] {'resultado esperado' if condition else 'INESPERADO: ' + why}")
        return condition

    # ------------------------------------------------------------------ sesión

    def open_session(self) -> bool:
        token_reply = self.call("sesión", "auth.getToken", {}, with_session=False, quiet=True)
        token = token_reply.body.get("token") if token_reply and isinstance(token_reply.body, dict) else None
        if not isinstance(token, str) or not token:
            self.say(self._failure_line("sesión: no se obtuvo token", token_reply))
            return False
        self.say("ATENCIÓN: la línea siguiente es la ÚNICA salida con la clave de API y un token de un solo uso.")
        self.say("Ábrela en el navegador y autoriza. NO pegues esta línea al compartir la salida: pega sólo desde \u201csesión obtenida\u201d.")
        self.say("URL de autorización: " + AUTHORIZE_URL + "?" + urlencode({"api_key": self._api_key, "token": token}))
        self.say(f"Esperando autorización (cada {SESSION_POLL_SECONDS} s, hasta {SESSION_POLL_ATTEMPTS * SESSION_POLL_SECONDS // 60} min)...")
        for attempt in range(SESSION_POLL_ATTEMPTS):
            reply = self.call("sesión", "auth.getSession", {"token": token}, with_session=False, quiet=True)
            session = reply.body.get("session") if reply and isinstance(reply.body, dict) else None
            if isinstance(session, dict) and isinstance(session.get("key"), str) and session.get("key"):
                self._session_key = session["key"]
                self._username = session.get("name") if isinstance(session.get("name"), str) else ""
                self.say("sesión obtenida (la sk queda sólo en memoria)")
                return True
            if reply is None or reply.error_code != 14:
                self.say(self._failure_line("sesión: getSession falló", reply))
                return False
            if attempt + 1 < SESSION_POLL_ATTEMPTS:
                self._sleep(SESSION_POLL_SECONDS)
        self.say("sesión: tiempo agotado sin autorización")
        return False

    @staticmethod
    def _failure_line(text: str, reply: Reply | None) -> str:
        if reply is None:
            return f"{text} (sin respuesta)"
        return f"{text} (HTTP {reply.http_status}, error {reply.error_code})"

    # ------------------------------------------------------------------ escrobbles

    def scrobble(
        self, label: str, items: list[tuple[str, str, int, dict[str, str]]], *, indexed: bool, xml: bool = False
    ) -> tuple[Reply | None, ScrobbleView | None]:
        params: dict[str, str] = {}
        for index, (artist, track, timestamp, extra) in enumerate(items):
            suffix = f"[{index}]" if indexed else ""
            params[f"artist{suffix}"] = artist
            params[f"track{suffix}"] = track
            params[f"timestamp{suffix}"] = str(timestamp)
            params.update({f"{key}{suffix}": value for key, value in extra.items()})
        reply = self.call(label, "track.scrobble", params, xml=xml)
        view = scrobble_view(reply) if reply else None
        if view is not None:
            self._describe_view(view, [str(timestamp) for _, _, timestamp, _ in items])
        return reply, view

    def _describe_view(self, view: ScrobbleView, sent_timestamps: list[str]) -> None:
        attr = f"presente (accepted={view.accepted}, ignored={view.ignored})" if view.attr_present else "ausente"
        self.say(f"  resumen: @attr {attr}; scrobble en forma {view.form}; entradas={view.entry_count}")
        self.say(f"  grafía de ignoredMessage recibida: {sorted(set(view.ignored_spellings)) or 'ninguna'}")
        self.say(f"  orden de las entradas: {view.names}")
        self.say(f"  accepted+ignored suma lo enviado ({len(sent_timestamps)}): {'sí' if view.accepted + view.ignored == len(sent_timestamps) else 'no'}")
        echoed = [("sí" if got == sent else "no") for got, sent in zip(view.timestamps, sent_timestamps)]
        self.say(f"  timestamp devuelto igual al enviado, por entrada: {echoed}")


# --------------------------------------------------------------------------- pasos


def _readable(reply: Reply | None) -> bool:
    return reply is not None and reply.body is not None


def step_m1(m: Measurer) -> bool:
    # unlove y no love: si Last.fm aceptara la firma mala, unlove de una pista nunca amada no deja nada.
    missing = m.call("M1a", "track.unlove", {})
    bad_signature = m.call("M1b", "track.unlove", {"artist": TEST_ARTIST, "track": track_name(9)}, bad_signature=True)
    return m.verdict(
        "M1",
        missing is not None and missing.error_code == 6 and bad_signature is not None and bad_signature.error_code == 13,
        "se esperaba error 6 (sin track) y 13 (firma mala)",
    )


def _note_unreadable_reason(m: Measurer, step: str, view: ScrobbleView | None) -> None:
    if view is not None and not view.code_readable:
        m.say(f"[{step}] no se pudo leer el motivo (ignoredMessage no apareció, con ninguna grafía); no se sabe si Last.fm filtró")


def step_m2(m: Measurer) -> bool:
    _, view = m.scrobble("M2", [(FILTER_ARTIST, track_name(0), m.next_timestamp(), {})], indexed=False)
    _note_unreadable_reason(m, "M2", view)
    m.m2_filtered = (
        view is not None and view.accepted == 0 and view.ignored == 1 and view.ignored_codes == [ARTIST_IGNORED_CODE]
    )
    if view is not None and view.accepted:
        m.say("[M2] AVISO: NO filtró; se creó una escucha de 'Unknown Artist' en tu perfil")
    return m.verdict("M2", m.m2_filtered, "se esperaba 1 ignorada y 0 aceptadas")


def step_m3(m: Measurer) -> bool:
    timestamp = m.next_timestamp()
    _, view = m.scrobble("M3", [(TEST_ARTIST, track_name(1), timestamp, {})], indexed=False)
    m.m3_sent = (TEST_ARTIST, track_name(1), timestamp)
    return m.verdict("M3", view is not None and (view.accepted, view.ignored) == (1, 0), "se esperaba 1 aceptada")


def step_m4(m: Measurer) -> bool:
    _, view = m.scrobble("M4", [(TEST_ARTIST, track_name(2), m.next_timestamp(), {})], indexed=True)
    return m.verdict("M4", view is not None and (view.accepted, view.ignored) == (1, 0), "se esperaba 1 aceptada")


def step_m5(m: Measurer) -> bool:
    items = [
        (TEST_ARTIST, track_name(3), m.next_timestamp(), {}),
        (FILTER_ARTIST, track_name(4), m.next_timestamp(), {}),
        (TEST_ARTIST, track_name(5), m.next_timestamp(), {}),
    ]
    _, view = m.scrobble("M5", items, indexed=True)
    return m.verdict("M5", view is not None and (view.accepted, view.ignored) == (2, 1), "se esperaban 2 aceptadas y 1 ignorada")


def step_m6(m: Measurer) -> bool:
    if not m.m2_filtered:
        m.say("[M6] saltado: M2 no filtró por artista ignorado en esta ejecución y serían 11 escuchas falsas")
        return True
    items = [
        (FILTER_ARTIST, track_name(10 + n), m.next_timestamp(), {"album": TEST_ALBUM, "albumArtist": TEST_ARTIST} if n == 0 else {})
        for n in range(11)
    ]
    reply, view = m.scrobble("M6", items, indexed=True)
    _note_unreadable_reason(m, "M6", view)
    if view is not None and view.accepted:
        m.say(f"[M6] AVISO: {view.accepted} aceptadas; son escuchas falsas en tu perfil")
    ok = reply is not None and reply.error_code is None and view is not None and view.ignored == 11
    return m.verdict("M6", ok, "se esperaban 11 ignoradas y ningún error (el 13 sería firma de lote mala)")


def step_m7(m: Measurer) -> bool:
    if not m.m2_filtered:
        m.say("[M7] saltado: M2 no filtró por artista ignorado en esta ejecución y sería una escucha falsa")
        return True
    _, view = m.scrobble("M7", [(FILTER_ARTIST, track_name(0), m.next_timestamp(), {})], indexed=False, xml=True)
    _note_unreadable_reason(m, "M7", view)
    if view is not None and view.accepted:
        m.say("[M7] AVISO: NO filtró; se creó una escucha de 'Unknown Artist' en tu perfil")
    return m.verdict("M7", view is not None and (view.accepted, view.ignored) == (0, 1), "se esperaba 1 ignorada, como M2")


def step_m8(m: Measurer) -> bool:
    reply = m.call("M8", "track.updateNowPlaying", {"artist": TEST_ARTIST, "track": track_name(7)})
    return m.verdict("M8", reply is not None and reply.http_status == 200 and reply.error_code is None, "se esperaba HTTP 200 sin error")


def _loved_date(m: Measurer, label: str, track: str) -> tuple[Reply | None, bool, str | None]:
    reply = m.call(
        label,
        "user.getLovedTracks",
        {"user": m.username, "limit": str(LOVED_PAGE_SIZE)},
        signed=False,
        with_session=False,
        show_body=False,
    )
    tracks = []
    if reply and isinstance(reply.body, dict) and isinstance(reply.body.get("lovedtracks"), dict):
        raw = reply.body["lovedtracks"].get("track")
        tracks = [raw] if isinstance(raw, dict) else raw if isinstance(raw, list) else []
    for entry in tracks:
        if isinstance(entry, dict) and entry.get("name") == track:
            date = entry.get("date")
            return reply, True, str(date.get("uts")) if isinstance(date, dict) else None
    return reply, False, None


def step_m9(m: Measurer) -> bool:
    track = track_name(8)
    params = {"artist": TEST_ARTIST, "track": track}
    first = m.call("M9 love 1", "track.love", params)
    if not m.verdict("M9", first is not None and first.error_code is None, "el primer love debía dar ok"):
        return False
    m.heart_left = True
    _, present_1, uts_1 = _loved_date(m, "M9 lista 1", track)
    m.say(f"  pista de prueba en los últimos {LOVED_PAGE_SIZE} amados: {'sí' if present_1 else 'no'}")
    second = m.call("M9 love 2", "track.love", params)
    m.say(f"  segundo love: {'error ' + str(second.error_code) if second and second.error_code is not None else 'ok'}")
    _, present_2, uts_2 = _loved_date(m, "M9 lista 2", track)
    m.say(f"  tras el segundo love: presente={'sí' if present_2 else 'no'}; fecha cambió: {'sí' if uts_1 != uts_2 else 'no'}")
    return m.verdict("M9", _readable(second) and present_1, "segundo love ilegible o pista ausente en la lista")


def step_m10(m: Measurer) -> bool:
    reply = m.call("M10", "track.unlove", {"artist": TEST_ARTIST, "track": track_name(9)})
    m.say(f"  unlove de pista nunca amada: {'error ' + str(reply.error_code) if reply and reply.error_code is not None else 'ok'}")
    return m.verdict("M10", _readable(reply), "respuesta ilegible")


def step_m11(m: Measurer) -> bool:
    reply = m.call("M11", "track.unlove", {"artist": TEST_ARTIST, "track": track_name(8)})
    m.heart_left = m.heart_left and not (reply is not None and reply.error_code is None)
    return m.verdict("M11", reply is not None and reply.error_code is None, "se esperaba ok")


def step_m12(m: Measurer) -> bool:
    assert m.m3_sent is not None  # lo garantiza la validación previa
    artist, track, timestamp = m.m3_sent
    _, view = m.scrobble("M12", [(artist, track, timestamp, {})], indexed=False)
    if view is not None:
        m.say(f"  reenvío idéntico: {'deduplicado (ignorada)' if view.ignored else 'aceptado de nuevo (escucha duplicada)'}")
    return m.verdict("M12", view is not None, "respuesta de escrobble ilegible")


STEP_FUNCTIONS: dict[str, Callable[[Measurer], bool]] = {
    "M1": step_m1, "M2": step_m2, "M3": step_m3, "M4": step_m4, "M5": step_m5, "M6": step_m6,
    "M7": step_m7, "M8": step_m8, "M9": step_m9, "M10": step_m10, "M11": step_m11, "M12": step_m12,
}  # fmt: skip


def run_m14(m: Measurer, wait_seconds: int, sleep: Callable[[float], None]) -> bool:
    m.say("M14: REVOCA AHORA la aplicación en last.fm/settings/applications")
    m.say(f"M14: espero {wait_seconds} s y hago UNA llamada. Después habrá que revincular en Melora.")
    sleep(wait_seconds)
    reply = m.call("M14", "track.unlove", {"artist": TEST_ARTIST, "track": track_name(9)}, quiet=True)
    if reply is None:
        m.say("M14: sin respuesta")
        return False
    m.say(f"M14: HTTP {reply.http_status}; error {reply.error_code if reply.error_code is not None else 'ninguno (ok)'}")
    return True


# --------------------------------------------------------------------------- entrada


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Mediciones M22 de Last.fm (ver docstring del fichero).")
    parser.add_argument("--pasos", required=True, help="Pasos en secuencia, p. ej. M1,M2,M7")
    parser.add_argument("--acepto-perfil-publico", action="store_true", help="Permite los pasos que escriben en tu perfil público")
    parser.add_argument("--espera-segundos", type=int, default=DEFAULT_WAIT_SECONDS, help="Espera de M14 (por defecto 120)")
    parser.add_argument("--limite-total-segundos", type=int, default=DEFAULT_TOTAL_LIMIT_SECONDS)
    return parser.parse_args(argv)


def _validate_steps(steps: list[str], accepted: bool, wait_seconds: int, total_limit: int) -> list[str]:
    problems: list[str] = []
    if len(set(steps)) != len(steps):
        problems.append("--pasos tiene pasos repetidos")
    for step in steps:
        if step not in SCRIPTED_STEPS:
            problems.append(f"{step}: sin guion (M13 se hace con tus pistas reales; M15 se ve a ojo en la URL de autorización)")
    if "M14" in steps and steps != ["M14"]:
        problems.append("M14 va siempre solo y en su propia ejecución")
    if "M12" in steps and "M3" not in steps[: steps.index("M12")]:
        problems.append("M12 reenvía la pista de M3: pide M3 antes en --pasos")
    if not accepted:
        problems.extend(f"{step} {WRITE_STEPS[step]}; añade --acepto-perfil-publico" for step in steps if step in WRITE_STEPS)
    if not 1 <= wait_seconds <= MAX_WAIT_SECONDS:
        problems.append(f"--espera-segundos debe estar entre 1 y {MAX_WAIT_SECONDS}")
    if not 1 <= total_limit <= MAX_TOTAL_LIMIT_SECONDS:
        problems.append(f"--limite-total-segundos debe estar entre 1 y {MAX_TOTAL_LIMIT_SECONDS}")
    return problems


def main(
    argv: list[str] | None = None,
    *,
    http_client: httpx.Client | None = None,
    env: Mapping[str, str] | None = None,
    out: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.time,
    arm_watchdog: bool = True,
) -> int:
    args = _parse_args(argv)
    steps = [step.strip().upper() for step in args.pasos.split(",") if step.strip()]
    problems = _validate_steps(steps, args.acepto_perfil_publico, args.espera_segundos, args.limite_total_segundos)
    if not steps or problems:
        for problem in problems or ["--pasos vacío"]:
            out(f"RECHAZADO: {problem}")
        return 2
    environment = os.environ if env is None else env
    api_key = environment.get("MELORA_LASTFM_API_KEY", "")
    shared_secret = environment.get("MELORA_LASTFM_SHARED_SECRET", "")
    if not api_key or not shared_secret:
        out("RECHAZADO: faltan MELORA_LASTFM_API_KEY / MELORA_LASTFM_SHARED_SECRET en el entorno del contenedor")
        return 2

    # httpx registra la URL (con parámetros) a nivel INFO.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    owns_client = http_client is None
    http = http_client or httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=False)
    measurer = Measurer(http, api_key, shared_secret, out=out, sleep=sleep, clock=clock)
    if arm_watchdog:
        watchdog = threading.Timer(
            args.limite_total_segundos, _abort_on_deadline, args=(out, lambda: measurer.heart_left)
        )
        watchdog.daemon = True
        watchdog.start()
    try:
        out("Pasos: " + ", ".join(steps) + (" (perfil público autorizado)" if args.acepto_perfil_publico else ""))
        for step in steps:
            if step in WRITE_STEPS:
                out(f"AVISO DE PERMANENCIA: {step} {WRITE_STEPS[step]}")
        if not measurer.open_session():
            return 1
        if steps == ["M14"]:
            return 0 if run_m14(measurer, args.espera_segundos, sleep) else 1
        for step in steps:
            if not STEP_FUNCTIONS[step](measurer):
                out(f"PARADO: resultado inesperado en {step}; no se ejecutan más pasos")
                if measurer.heart_left:
                    out(f"PARADO: {HEART_LEFT_LINE}")
                return 1
        out("Terminado sin resultados inesperados")
        return 0
    except Exception as exc:  # noqa: BLE001 - un traceback podría imprimir datos de la petición
        out(f"ERROR inesperado del guion ({type(exc).__name__}); no se imprime el detalle")
        if measurer.heart_left:
            out(f"ERROR: {HEART_LEFT_LINE}")
        return 1
    finally:
        if owns_client:
            http.close()


def _abort_on_deadline(out: Callable[[str], None], heart_left: Callable[[], bool] = lambda: False) -> None:
    try:
        out("PARADO: límite total del proceso alcanzado")
        if heart_left():
            out(f"PARADO: {HEART_LEFT_LINE}")
        sys.stdout.flush()
    finally:
        os._exit(3)


if __name__ == "__main__":
    sys.exit(main())
