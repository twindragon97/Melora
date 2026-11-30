"""M24a-1a S3: formato `v:1` del diario de seguridad (funciones puras)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID

import pytest

from melora.platform.security_journal.format import (
    GENESIS_PREV,
    JournalFormatError,
    build_line,
    canonical_json,
    parse_line,
    validate_chain,
)
from tests.support.forged_journal_line import forged_line

INSTANCE = UUID("11111111-2222-3333-4444-555555555555")
DIGEST = bytes(range(32))
AT = datetime(2026, 11, 6, 10, 0, 0, tzinfo=UTC)


def _line(generation: int, prev: str, kind: str = "user_disabled", payload: dict | None = None) -> tuple[str, str]:
    initial = kind == "journal_initialized"
    return build_line(
        kind=kind,
        instance_id=INSTANCE,
        generation=generation,
        at=AT,
        subject_digest=None if initial else DIGEST,
        digest_key_version=None if initial else 1,
        payload=payload or {},
        prev=prev,
    )


def _chain(count: int = 3) -> list[str]:
    lines: list[str] = []
    prev = GENESIS_PREV
    for generation in range(1, count + 1):
        kind = "journal_initialized" if generation == 1 else "user_disabled"
        line, prev = _line(generation, prev, kind)
        lines.append(line)
    return lines


def test_cadena_valida_devuelve_ultima_generacion_y_hash() -> None:
    lines = _chain(3)
    last_generation, last_hash = validate_chain(lines)
    assert last_generation == 3
    assert last_hash == json.loads(lines[-1])["sha256"]


def test_primera_linea_encadena_con_64_ceros() -> None:
    assert json.loads(_chain(1)[0])["prev"] == "0" * 64


def test_cada_prev_es_el_sha256_de_la_anterior() -> None:
    lines = _chain(3)
    parsed = [json.loads(line) for line in lines]
    assert parsed[1]["prev"] == parsed[0]["sha256"]
    assert parsed[2]["prev"] == parsed[1]["sha256"]


def test_alterar_una_linea_rompe_la_validacion() -> None:
    lines = _chain(3)
    tampered = json.loads(lines[1])
    tampered["payload"] = {"x": 1}
    lines[1] = canonical_json(tampered)
    with pytest.raises(JournalFormatError, match="linea 2"):
        validate_chain(lines)


def test_rehacer_el_hash_de_una_linea_alterada_rompe_el_encadenado() -> None:
    lines = _chain(3)
    forged, _ = _line(2, GENESIS_PREV, payload={"x": 1})  # hash propio valido, prev equivocado
    lines[1] = forged
    with pytest.raises(JournalFormatError, match="linea 2"):
        validate_chain(lines)


def test_quitar_una_linea_rompe_la_validacion() -> None:
    lines = _chain(3)
    with pytest.raises(JournalFormatError):
        validate_chain([lines[0], lines[2]])


def test_serializacion_estable_y_canonica() -> None:
    first, _ = _line(2, GENESIS_PREV, payload={"b": 1, "a": {"z": "ñ", "y": 2}})
    second, _ = _line(2, GENESIS_PREV, payload={"a": {"y": 2, "z": "ñ"}, "b": 1})
    assert first == second
    assert " " not in first.replace("ñ", "")
    assert "\n" not in first
    assert '"payload":{"a":{"y":2,"z":"ñ"},"b":1}' in first
    assert first.startswith('{"at":"2026-11-06T10:00:00.000000Z","digest_key_version":1,')
    assert f'"subject_digest":"{DIGEST.hex()}"' in first


def test_linea_no_canonica_se_rechaza() -> None:
    line = _chain(1)[0]
    spaced = json.dumps(json.loads(line))
    with pytest.raises(JournalFormatError):
        validate_chain([spaced])


@pytest.mark.parametrize(
    "key", ["user_id", "username", "email", "password", "password_hash", "hash", "Email", "USER_ID"]
)
def test_payload_con_clave_prohibida_se_rechaza(key: str) -> None:
    with pytest.raises(JournalFormatError, match="prohibida"):
        _line(2, GENESIS_PREV, payload={key: "x"})


def test_clave_prohibida_anidada_se_rechaza() -> None:
    with pytest.raises(JournalFormatError, match="prohibida"):
        _line(2, GENESIS_PREV, payload={"changes": [{"detail": {"email": "a@b.c"}}]})


def test_clave_prohibida_se_nombra_normalizada_y_por_posicion() -> None:
    with pytest.raises(JournalFormatError) as raised:
        _line(2, GENESIS_PREV, payload={"a": 1, "User_ID": "x"})
    assert str(raised.value) == "payload{1}: clave prohibida en el diario (user_id)"


_HOSTILE_KEYS = [
    pytest.param("ab" * 32, id="hex64"),
    pytest.param("k" * 5000, id="5000"),
    pytest.param("linea1\nlinea2", id="salto"),
]


def _hostile_payloads(key: str) -> list[tuple[dict, str]]:
    """(payload con un fallo bajo `key`, ruta esperada). El fallo es un float: `key` es solo el camino."""
    return [
        ({key: 1.5}, "payload{0}: tipo no admitido en el diario (float)"),
        ({"ok": 1, key: {"x": 1.5}}, "payload{1}{0}: tipo no admitido en el diario (float)"),
        ({"l": [{key: 1.5}]}, "payload{0}[0]{0}: tipo no admitido en el diario (float)"),
        ({key: 2**60}, "payload{0}: entero fuera del rango seguro"),
        ({key: "a\u0000b"}, "payload{0}: el texto lleva \\u0000, que jsonb no admite"),
    ]


@pytest.mark.parametrize("key", _HOSTILE_KEYS)
def test_ruta_de_tipo_no_admitido_no_copia_la_clave(key: str) -> None:
    for payload, expected in _hostile_payloads(key):
        with pytest.raises(JournalFormatError) as raised:
            _line(2, GENESIS_PREV, payload=payload)
        message = str(raised.value)
        assert message == expected
        assert key not in message


@pytest.mark.parametrize("key", _HOSTILE_KEYS)
def test_ruta_de_clave_prohibida_anidada_no_copia_claves_ajenas(key: str) -> None:
    payloads = [
        ({key: {"email": "x"}}, "payload{0}{0}: clave prohibida en el diario (email)"),
        ({"l": [{key: 1, "token": "x"}]}, "payload{0}[0]{1}: clave prohibida en el diario (token)"),
    ]
    for payload, expected in payloads:
        with pytest.raises(JournalFormatError) as raised:
            _line(2, GENESIS_PREV, payload=payload)
        message = str(raised.value)
        assert message == expected
        assert key not in message


@pytest.mark.parametrize(
    "payload",
    [
        {"ratio": 1.5},
        {"ratio": 1e30},
        {"anidado": {"lista": [1, {"x": 2.0}]}},
        {"grande": 2**53},
        {"pequeno": -(2**53)},
        {"anidado": [{"n": 2**60}]},
        {"texto": "a\u0000b"},
        {"lista": ["ok", "a\u0000b"]},
        {"tupla": (1, 2)},
        {"conjunto": {1}},
        {1: "clave entera"},
    ],
)
def test_payload_con_tipos_no_admitidos_se_rechaza(payload: dict) -> None:
    with pytest.raises(JournalFormatError):
        _line(2, GENESIS_PREV, payload=payload)


def test_payload_con_tipos_admitidos_se_acepta() -> None:
    payload = {"via": "self", "n": 2**53 - 1, "m": -(2**53 - 1), "ok": True, "nada": None, "l": [1, "é", {"a": False}]}
    line, _ = _line(2, GENESIS_PREV, payload=payload)
    assert json.loads(line)["payload"] == payload
    assert _line(2, GENESIS_PREV, payload={"via": "self"})


def test_ninguna_linea_generada_contiene_identidad() -> None:
    line, _ = _line(2, GENESIS_PREV, kind="role_changed", payload={"old_role": "member", "new_role": "admin"})
    for forbidden in ("user_id", "username", "email", "password", "hash"):
        assert forbidden not in line


def test_solo_journal_initialized_va_sin_sujeto() -> None:
    with pytest.raises(JournalFormatError):
        build_line(
            kind="user_disabled", instance_id=INSTANCE, generation=2, at=AT,
            subject_digest=None, digest_key_version=None, payload={}, prev=GENESIS_PREV,
        )
    with pytest.raises(JournalFormatError):
        build_line(
            kind="journal_initialized", instance_id=INSTANCE, generation=1, at=AT,
            subject_digest=DIGEST, digest_key_version=1, payload={}, prev=GENESIS_PREV,
        )


@pytest.mark.parametrize("forged", ["a1" * 32, "x" * 5000, "user_disabled\nFALSO"])
def test_kind_desconocido_no_copia_el_texto_de_la_linea(forged: str) -> None:
    with pytest.raises(JournalFormatError) as raised:
        _line(2, GENESIS_PREV, kind=forged)
    message = str(raised.value)
    assert forged not in message
    assert f"texto de {len(forged)} caracteres" in message
    assert "user_disabled" in message  # el catalogo si se nombra
    assert len(message) < 400


def test_kind_desconocido_sigue_siendo_util_para_un_error_de_programacion() -> None:
    with pytest.raises(JournalFormatError, match="kind desconocido.*catalogo: journal_initialized"):
        _line(2, GENESIS_PREV, kind="user_disbled")


@pytest.mark.parametrize("forged", ["a1" * 32, "x" * 5000, 2, 10**40, ["a1" * 32]])
def test_version_no_soportada_no_copia_el_valor_de_la_linea(forged: object) -> None:
    fields = json.loads(_chain(1)[0])
    fields["v"] = forged
    with pytest.raises(JournalFormatError) as raised:
        parse_line(json.dumps(fields))
    message = str(raised.value)
    assert "version no soportada" in message
    assert str(forged) not in message
    assert "se soporta 1" in message
    assert len(message) < 200


def _self_consistent_line(generation: object) -> str:
    # El forjado vive en `tests/support/forged_journal_line.py`, en UN solo cuerpo, porque la prueba del escritor
    # necesita exactamente la misma linea: si el forjado deja de ser fiel, las dos se vuelven vacuas a la vez.
    return forged_line(generation, instance_id=INSTANCE, subject_digest=DIGEST)


@pytest.mark.parametrize("generation", [0, -1, -(10**6)])
def test_parse_line_rechaza_una_generacion_menor_que_1(generation: int) -> None:
    with pytest.raises(JournalFormatError, match="^generation empieza en 1$"):
        parse_line(_self_consistent_line(generation))


@pytest.mark.parametrize("generation", ["7", "abc", 1.0, None, [1]])
def test_parse_line_rechaza_una_generacion_que_no_es_entero(generation: object) -> None:
    with pytest.raises(JournalFormatError, match="generation debe ser un entero"):
        parse_line(_self_consistent_line(generation))


def test_parse_line_no_deja_pasar_un_bool_como_generacion_1() -> None:
    with pytest.raises(JournalFormatError, match="generation debe ser un entero"):
        parse_line(_self_consistent_line(True))


def _forged_with(**overrides: object) -> str:
    return forged_line(1, instance_id=INSTANCE, subject_digest=DIGEST, overrides=overrides)


@pytest.mark.parametrize("version", [True, 1.0])
def test_parse_line_no_deja_pasar_v_que_es_igual_a_1_pero_no_es_entero(version: object) -> None:
    # `True != 1` y `1.0 != 1` son False: la comparacion de version los daba por buenos.
    with pytest.raises(JournalFormatError, match="^v debe ser un entero"):
        parse_line(_forged_with(v=version))


@pytest.mark.parametrize("version", ["1", None])
def test_parse_line_da_version_no_soportada_para_v_distinta_de_1(version: object) -> None:
    with pytest.raises(JournalFormatError, match="^version no soportada"):
        parse_line(_forged_with(v=version))


def test_parse_line_sigue_dando_version_no_soportada_para_v_2() -> None:
    with pytest.raises(JournalFormatError, match="^version no soportada"):
        parse_line(_forged_with(v=2))


@pytest.mark.parametrize("name", ["kind", "instance_id", "at", "prev"])
@pytest.mark.parametrize("value", [123, None, ["x"], True])
def test_parse_line_exige_texto_en_los_campos_de_texto(name: str, value: object) -> None:
    with pytest.raises(JournalFormatError, match=f"^{name} debe ser texto"):
        parse_line(_forged_with(**{name: value}))


@pytest.mark.parametrize("value", [123, True, ["ab"], {"a": 1}, 1.5])
def test_parse_line_exige_subject_digest_texto_o_nulo(value: object) -> None:
    with pytest.raises(JournalFormatError, match="^subject_digest debe ser texto o nulo"):
        parse_line(_forged_with(subject_digest=value))


@pytest.mark.parametrize("value", ["1", True, 1.0, [1], {"a": 1}])
def test_parse_line_exige_digest_key_version_entero_o_nulo(value: object) -> None:
    with pytest.raises(JournalFormatError, match="^digest_key_version debe ser un entero o nulo"):
        parse_line(_forged_with(digest_key_version=value))


@pytest.mark.parametrize("value", [None, [], "texto", 7, [{"a": 1}]])
def test_parse_line_exige_payload_diccionario(value: object) -> None:
    with pytest.raises(JournalFormatError, match="^payload debe ser un diccionario"):
        parse_line(_forged_with(payload=value))


def test_el_mensaje_de_tipo_no_lleva_el_valor_crudo() -> None:
    # El `match` no es adorno: sin el, la prueba pasaria por CUALQUIER rechazo de `parse_line` --y entonces el
    # «no lleva el valor» seria cierto por no haber llegado al mensaje de tipo, no por estar acotado.
    with pytest.raises(JournalFormatError, match="^kind debe ser texto") as raised:
        parse_line(_forged_with(kind=123456789))
    assert "123456789" not in str(raised.value)


@pytest.mark.parametrize("broken_sha", ["0" * 64, 123], ids=["texto_que_no_cuadra", "que_no_es_texto"])
def test_el_sha_se_comprueba_ANTES_que_los_tipos(broken_sha: object) -> None:
    """Fija el ORDEN, que es un requisito explicito del arreglo de tipos: no cambiar ningun rechazo anterior.

    Ninguna prueba pinchaba que el bloque de tipos siga DESPUES del sha y de la forma canonica (lo señalo la
    revision). Aqui la linea trae a la vez un `kind` mal tipado y un sha roto: tiene que hablar el sha. Y el segundo
    caso cubre de paso que un `sha256` que no es texto se niega por ahi y no necesita atarse en el bloque de tipos,
    porque `_line_hash` siempre devuelve texto y la igualdad nunca cuadra.
    """
    fields = json.loads(_forged_with(kind=123))
    fields["sha256"] = broken_sha
    with pytest.raises(JournalFormatError, match="^sha256 no coincide con el contenido$"):
        parse_line(canonical_json(fields))


def test_validate_chain_da_journal_format_error_y_no_type_error_con_subject_digest_que_no_es_texto() -> None:
    # El agujero real: `validate_chain` hacia `bytes.fromhex(123)` -> TypeError, que su `except` no capturaba, y
    # `journal_import` solo captura `JournalFormatError`: una exportacion forjada salia como traza.
    with pytest.raises(JournalFormatError, match=r"^linea 1: subject_digest debe ser texto o nulo"):
        validate_chain([_forged_with(subject_digest=123)])


def test_forged_line_es_byte_a_byte_la_linea_que_emite_build_line() -> None:
    real, _ = build_line(
        kind="user_disabled", instance_id=INSTANCE, generation=1, at=AT,
        subject_digest=DIGEST, digest_key_version=1, payload={}, prev=GENESIS_PREV,
    )
    assert forged_line(1, instance_id=INSTANCE, subject_digest=DIGEST) == real


def test_parse_line_acepta_la_generacion_1_sembrada_a_mano() -> None:
    assert parse_line(_self_consistent_line(1))["generation"] == 1


def _lone_surrogate_line() -> str:
    """Todos los campos de v:1 y un sustituto solitario en `kind`: llega a `_line_hash` sin hash valido."""
    fields = json.loads(_self_consistent_line(1))
    fields["kind"] = "\ud800"
    fields["sha256"] = "0" * 64
    return json.dumps(fields)  # `ensure_ascii` por defecto: sale como el escape `\ud800`


def test_parse_line_entero_de_mas_de_4300_digitos_es_journal_format_error() -> None:
    with pytest.raises(JournalFormatError, match=r"^linea ilegible \(ValueError\)$"):
        parse_line('{"generation":' + "9" * 5000 + "}")


def test_parse_line_anidamiento_enorme_es_journal_format_error() -> None:
    with pytest.raises(JournalFormatError, match=r"^linea ilegible \(RecursionError\)$"):
        parse_line("[" * 200000 + "]" * 200000)


def test_parse_line_sustituto_solitario_es_journal_format_error() -> None:
    with pytest.raises(JournalFormatError, match=r"^linea ilegible \(UnicodeEncodeError\)$"):
        parse_line(_lone_surrogate_line())


def test_el_rechazo_de_linea_ilegible_no_lleva_nada_del_atacante() -> None:
    with pytest.raises(JournalFormatError) as raised:
        parse_line(_lone_surrogate_line())
    text = str(raised.value)
    assert "\ud800" not in text
    assert "d800" not in text.lower()
    with pytest.raises(JournalFormatError) as raised_int:
        parse_line('{"generation":' + "9" * 5000 + "}")
    assert "9999" not in str(raised_int.value)
    assert "4300" not in str(raised_int.value)


def test_los_rechazos_propios_de_parse_line_conservan_su_texto_exacto() -> None:
    """Si el `except` amplio reenvolviera los propios (`JournalFormatError` es `ValueError`), esta avisa."""
    valid = _self_consistent_line(1)
    bad_sha = json.loads(valid)
    bad_sha["sha256"] = "0" * 64
    spaced = json.dumps(json.loads(valid))
    cases = [
        ('{"a":1}', r"^campos distintos de los de v:1$"),
        (_forged_with(v=2), r"^version no soportada \(tipo int\); se soporta 1$"),
        (canonical_json(bad_sha), r"^sha256 no coincide con el contenido$"),
        (spaced, r"^la linea no esta en forma canonica$"),
    ]
    for line, pattern in cases:
        with pytest.raises(JournalFormatError, match=pattern):
            parse_line(line)


def test_digest_de_longitud_incorrecta_y_kind_desconocido_se_rechazan() -> None:
    with pytest.raises(JournalFormatError):
        build_line(
            kind="user_disabled", instance_id=INSTANCE, generation=2, at=AT,
            subject_digest=b"short", digest_key_version=1, payload={}, prev=GENESIS_PREV,
        )
    with pytest.raises(JournalFormatError):
        _line(2, GENESIS_PREV, kind="kind_inventado")
