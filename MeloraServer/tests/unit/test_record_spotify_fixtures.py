"""Saneado y nombres del grabador de fixtures de Spotify (sin red)."""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "record_spotify_fixtures.py"
_spec = importlib.util.spec_from_file_location("record_spotify_fixtures", _SCRIPT)
recorder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(recorder)

TOKEN = "BQD-fake_token.0123456789abcdef"
EXPIRATION = 1790000000123


def _embed() -> dict:
    return {
        "props": {"pageProps": {"state": {
            "settings": {"session": {
                "accessToken": TOKEN,
                "accessTokenExpirationTimestampMs": EXPIRATION,
                "isAnonymous": True,
            }},
            "data": {"entity": {
                "name": "Mi lista",
                "ownerV2": {"data": {"name": "Maria Perez", "uri": "spotify:user:maria123",
                                     "username": "maria123"}},
                "subtitle": f"nota {TOKEN} y exp {EXPIRATION}",
                "html": f'<a data-t="{TOKEN}">x</a> spotify:user:otro99',
                "items": [{"addedBy": {"uri": "spotify:user:zed", "name": "Zed"},
                           "uri": "spotify:track:abc"}],
            }},
        }}},
    }


def test_removes_token_and_expiration_keys_in_json() -> None:
    clean = recorder.sanitize(_embed(), TOKEN, EXPIRATION)
    session = clean["props"]["pageProps"]["state"]["settings"]["session"]
    assert "accessToken" not in session
    assert "accessTokenExpirationTimestampMs" not in session
    assert TOKEN not in json.dumps(clean)


def test_removes_token_and_expiration_inside_text() -> None:
    entity = recorder.sanitize(_embed(), TOKEN, EXPIRATION)["props"]["pageProps"]["state"]["data"]["entity"]
    assert TOKEN not in entity["subtitle"] and str(EXPIRATION) not in entity["subtitle"]
    assert TOKEN not in entity["html"]


def test_removes_authorization_header_and_bearer_text() -> None:
    clean = recorder.sanitize({"headers": {"Authorization": f"Bearer {TOKEN}"},
                               "note": f"Bearer {TOKEN}"}, TOKEN)
    assert "Authorization" not in clean["headers"]
    assert TOKEN not in json.dumps(clean)


def test_redacts_owner_added_by_and_user_uris() -> None:
    clean = recorder.sanitize(_embed(), TOKEN, EXPIRATION)
    text = json.dumps(clean)
    entity = clean["props"]["pageProps"]["state"]["data"]["entity"]
    assert entity["ownerV2"]["uri"] == "spotify:user:owner-redacted"
    assert entity["items"][0]["addedBy"]["uri"] == "spotify:user:owner-redacted"
    for leaked in ("Maria", "maria123", "zed", "Zed", "otro99"):
        assert leaked not in text
    assert "spotify:track:abc" in text


def test_sanitize_does_not_mutate_input() -> None:
    original = _embed()
    recorder.sanitize(original, TOKEN, EXPIRATION)
    assert original["props"]["pageProps"]["state"]["settings"]["session"]["accessToken"] == TOKEN


def test_assert_clean_aborts_when_token_remains() -> None:
    with pytest.raises(recorder.SanitizationError):
        recorder.assert_clean({"a": [f"x{TOKEN}y"]}, TOKEN)
    recorder.assert_clean(recorder.sanitize(_embed(), TOKEN, EXPIRATION), TOKEN)


def test_fixture_names_are_stable() -> None:
    assert recorder.fixture_name("playlist", "A" * 22, "embed") == f"playlist-{'A' * 22}-embed.json"
    assert recorder.fixture_name("playlist", "B" * 22, "page-0") == f"playlist-{'B' * 22}-page-0.json"
    assert recorder.fixture_name("album", "C" * 22, "embed") == f"album-{'C' * 22}-embed.json"


def test_parse_link_accepts_known_forms_and_rejects_others() -> None:
    sid = "37i9dQZF1DXcBWIGoYBM5M"
    assert recorder.parse_spotify_link(f"https://open.spotify.com/intl-es/playlist/{sid}?si=x", "playlist") == sid
    assert recorder.parse_spotify_link(f"spotify:album:{sid}", "album") == sid
    with pytest.raises(recorder.RecordingError):
        recorder.parse_spotify_link(f"https://open.spotify.com/album/{sid}", "playlist")
    with pytest.raises(recorder.RecordingError):
        recorder.parse_spotify_link(f"https://evil.example/playlist/{sid}", "playlist")


def test_write_fixtures_writes_files_and_manifest(tmp_path: Path) -> None:
    now = datetime(2026, 10, 29, tzinfo=timezone.utc)
    recorder.write_fixtures(tmp_path, {"playlist-x-embed.json": {"a": 1}}, now)
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert "playlist-x-embed.json" in manifest["files"]
    assert json.loads((tmp_path / "playlist-x-embed.json").read_text(encoding="utf-8")) == {"a": 1}


def test_redacts_embed_authors_list() -> None:
    # B4 de la auditoría de M20: el embed lleva el dueño visible en `entity.authors`.
    embed = _embed()
    entity = embed["props"]["pageProps"]["state"]["data"]["entity"]
    entity["authors"] = [{"name": "Tercero Visible", "uri": "spotify:user:tercero"}]
    clean = recorder.sanitize(embed, TOKEN, EXPIRATION)
    authors = clean["props"]["pageProps"]["state"]["data"]["entity"]["authors"]
    assert authors == [dict(recorder.REDACTED_USER)]
    assert "Tercero Visible" not in json.dumps(clean)
