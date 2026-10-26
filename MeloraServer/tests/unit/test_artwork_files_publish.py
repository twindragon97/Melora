"""`publish_temp_file` verifica un destino que ya existe en vez de darlo por bueno (M27 R-M1)."""

from __future__ import annotations

import filecmp
from pathlib import Path

import pytest

from melora.media.artwork_files import publish_temp_file, write_temp_file

_CONTENT = b"contenido-completo-de-la-portada" * 20


def _destination(root: Path) -> Path:
    return root / "ab" / ("ab" * 32) / "original.jpg"


def test_publica_en_un_destino_inexistente(tmp_path: Path) -> None:
    temp = write_temp_file(tmp_path, _CONTENT)
    destination = _destination(tmp_path)

    assert publish_temp_file(temp, destination) is True

    assert destination.read_bytes() == _CONTENT
    assert not temp.exists()


def test_un_destino_correcto_descarta_el_temporal_y_no_cambia_nada(tmp_path: Path) -> None:
    destination = _destination(tmp_path)
    destination.parent.mkdir(parents=True)
    destination.write_bytes(_CONTENT)
    modified_before = destination.stat().st_mtime_ns
    temp = write_temp_file(tmp_path, _CONTENT)

    assert publish_temp_file(temp, destination) is False

    assert destination.read_bytes() == _CONTENT
    assert destination.stat().st_mtime_ns == modified_before
    assert not temp.exists()


def test_un_destino_truncado_se_sustituye_por_el_contenido_correcto(tmp_path: Path) -> None:
    destination = _destination(tmp_path)
    destination.parent.mkdir(parents=True)
    destination.write_bytes(_CONTENT[:10])
    temp = write_temp_file(tmp_path, _CONTENT)

    assert publish_temp_file(temp, destination) is True

    assert destination.read_bytes() == _CONTENT
    assert not temp.exists()


def test_un_destino_vacio_se_sustituye(tmp_path: Path) -> None:
    destination = _destination(tmp_path)
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"")
    temp = write_temp_file(tmp_path, _CONTENT)

    publish_temp_file(temp, destination)

    assert destination.read_bytes() == _CONTENT


def test_un_destino_que_desaparece_durante_la_comparacion_se_publica(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination(tmp_path)
    destination.parent.mkdir(parents=True)
    destination.write_bytes(_CONTENT[:10])
    temp = write_temp_file(tmp_path, _CONTENT)

    def janitor_deletes_then_compare_fails(*_args: object, **_kwargs: object) -> bool:
        destination.unlink()
        raise FileNotFoundError(str(destination))

    monkeypatch.setattr(filecmp, "cmp", janitor_deletes_then_compare_fails)

    assert publish_temp_file(temp, destination) is True

    assert destination.read_bytes() == _CONTENT
    assert not temp.exists()


def test_un_destino_del_mismo_tamano_pero_distinto_se_sustituye(tmp_path: Path) -> None:
    destination = _destination(tmp_path)
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"x" * len(_CONTENT))
    temp = write_temp_file(tmp_path, _CONTENT)

    publish_temp_file(temp, destination)

    assert destination.read_bytes() == _CONTENT
