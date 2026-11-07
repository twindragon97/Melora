import hashlib

import pytest

from melora.identity.redeem_code import (
    CODE_ALPHABET,
    MAX_RAW_INPUT_LENGTH,
    code_hash,
    decode_bits,
    encode_bits,
    extract_code,
    format_code,
    generate_code,
    normalize_code,
)

SAMPLE = "0123456789ABCDEFGHJKMNPQRS"


def test_generate_code_has_length_and_alphabet() -> None:
    code = generate_code()
    assert len(code) == 26
    assert set(code) <= set(CODE_ALPHABET)


def test_generate_code_differs_between_calls() -> None:
    assert generate_code() != generate_code()


def test_generated_code_has_zero_padding_bits() -> None:
    # El último carácter lleva 3 bits de datos y 2 de relleno a cero.
    assert CODE_ALPHABET.index(generate_code()[-1]) % 4 == 0


@pytest.mark.parametrize("value", [0, 1, (1 << 128) - 1, 0x0123456789ABCDEF0123456789ABCDEF])
def test_bits_roundtrip(value: int) -> None:
    code = encode_bits(value)
    assert len(code) == 26
    assert decode_bits(code) == value


def test_encode_bits_rejects_out_of_range() -> None:
    with pytest.raises(ValueError):
        encode_bits(1 << 128)
    with pytest.raises(ValueError):
        encode_bits(-1)


def test_normalize_lowercase_dashes_and_spaces() -> None:
    raw = " " + format_code(SAMPLE).lower().replace("-", " - ") + "\n"
    assert normalize_code(raw) == SAMPLE


def test_normalize_aliases() -> None:
    assert normalize_code("o" * 26) == "0" * 26
    assert normalize_code("I" * 26) == "1" * 26
    assert normalize_code("l" * 26) == "1" * 26


def test_normalize_rejects_u() -> None:
    assert normalize_code("U" * 26) is None
    assert normalize_code("u" + SAMPLE[1:]) is None


@pytest.mark.parametrize("length", [25, 27])
def test_normalize_rejects_wrong_length(length: int) -> None:
    assert normalize_code("A" * length) is None


def test_normalize_rejects_non_ascii_and_control() -> None:
    assert normalize_code("ı" + SAMPLE[1:]) is None
    assert normalize_code("é" + SAMPLE[1:]) is None
    assert normalize_code("\x00" + SAMPLE[1:]) is None
    assert normalize_code(SAMPLE[:25] + "\x07") is None


def test_normalize_rejects_oversized_input() -> None:
    assert normalize_code(SAMPLE + " " * MAX_RAW_INPUT_LENGTH) is None


def test_format_groups_and_roundtrips() -> None:
    shown = format_code(SAMPLE)
    assert shown == "0123-4567-89AB-CDEF-GHJK-MNPQ-RS"
    assert normalize_code(shown) == SAMPLE


def test_generated_code_roundtrips_through_format() -> None:
    code = generate_code()
    assert normalize_code(format_code(code)) == code


def test_hash_is_stable_and_distinguishes() -> None:
    assert code_hash(SAMPLE) == hashlib.sha256(SAMPLE.encode()).digest()
    assert len(code_hash(SAMPLE)) == 32
    assert code_hash(SAMPLE) == code_hash(SAMPLE)
    assert code_hash(SAMPLE) != code_hash("1" + SAMPLE[1:])


def test_extract_from_link() -> None:
    link = f"http://10.0.2.2:8000/invite/{format_code(SAMPLE)}"
    assert extract_code(link) == SAMPLE


def test_extract_from_link_with_trailing_slash_and_query() -> None:
    assert extract_code(f"https://x.example/invite/{SAMPLE}/") == SAMPLE
    assert extract_code(f"https://x.example/invite/{SAMPLE}?a=1#f") == SAMPLE


def test_extract_bare_code() -> None:
    assert extract_code(format_code(SAMPLE).lower()) == SAMPLE


@pytest.mark.parametrize(
    "garbage",
    ["", "hola", "http://x/invite/", "http://x/other/" + SAMPLE, "x" * 2000],
)
def test_extract_garbage_is_none(garbage: str) -> None:
    assert extract_code(garbage) is None
