"""Parseo tolerante de `X-Melora-Client` (ADR-0011 §1)."""

from __future__ import annotations

from melora.platform.client_identity import parse_client_header


def test_parses_a_well_formed_header() -> None:
    identity = parse_client_header("melora-flutter/1.2.3 (android)")

    assert identity is not None
    assert identity.version == "1.2.3"
    assert identity.platform == "android"


def test_missing_header_is_none() -> None:
    assert parse_client_header(None) is None


def test_empty_header_is_none() -> None:
    assert parse_client_header("") is None


def test_unrecognized_shape_is_none() -> None:
    assert parse_client_header("not-the-expected-shape") is None
