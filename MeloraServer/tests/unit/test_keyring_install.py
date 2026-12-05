"""Instalación de una clave maestra aportada por el operador (`install_key_from_file`)."""

from __future__ import annotations

import base64
import os
import stat
from pathlib import Path

import pytest

from melora.platform import keyring as keyring_module
from melora.platform.errors import ConfigurationError
from melora.platform.keyring import KEY_LENGTH_BYTES, InstalledKey, install_key_from_file

_NEW_KEY = bytes(range(100, 132))
_OLD_KEY = bytes(range(32))


def _encoded(key: bytes) -> bytes:
    return base64.b64encode(key) + b"\n"


def _source(tmp_path: Path, content: bytes) -> Path:
    path = tmp_path / "operator.key"
    path.write_bytes(content)
    return path


def _destination_with_old_key(tmp_path: Path) -> Path:
    keyring_dir = tmp_path / "keyring"
    keyring_dir.mkdir()
    destination = keyring_dir / "secret.key"
    destination.write_bytes(_encoded(_OLD_KEY))
    return destination


def _assert_untouched(destination: Path) -> None:
    assert destination.read_bytes() == _encoded(_OLD_KEY)
    assert sorted(entry.name for entry in destination.parent.iterdir()) == ["secret.key"]


def test_instala_la_clave_cuando_no_habia_ninguna(tmp_path: Path) -> None:
    keyring_dir = tmp_path / "keyring"
    keyring_dir.mkdir()
    destination = keyring_dir / "secret.key"

    result = install_key_from_file(_source(tmp_path, _encoded(_NEW_KEY)), destination)

    assert result.key == _NEW_KEY
    assert result.set_aside_path is None
    assert destination.read_bytes() == _encoded(_NEW_KEY)
    assert [entry.name for entry in keyring_dir.iterdir()] == ["secret.key"]


def test_aparta_la_clave_anterior_intacta_y_no_la_borra(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)

    result = install_key_from_file(_source(tmp_path, _encoded(_NEW_KEY)), destination)

    assert destination.read_bytes() == _encoded(_NEW_KEY)
    assert result.set_aside_path is not None
    assert result.set_aside_path.parent == destination.parent
    assert result.set_aside_path.name.startswith("secret.key.set-aside-")
    assert result.set_aside_path.read_bytes() == _encoded(_OLD_KEY)
    assert len(list(destination.parent.iterdir())) == 2


def test_dos_instalaciones_seguidas_no_se_pisan_las_claves_apartadas(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)
    first = install_key_from_file(_source(tmp_path, _encoded(_NEW_KEY)), destination)
    second = install_key_from_file(_source(tmp_path, _encoded(bytes(32))), destination)

    assert first.set_aside_path != second.set_aside_path
    assert first.set_aside_path is not None and second.set_aside_path is not None
    assert first.set_aside_path.read_bytes() == _encoded(_OLD_KEY)
    assert second.set_aside_path.read_bytes() == _encoded(_NEW_KEY)


@pytest.mark.skipif(os.name != "posix", reason="Los modos POSIX no se comprueban en Windows.")
def test_el_fichero_instalado_es_0600(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)

    install_key_from_file(_source(tmp_path, _encoded(_NEW_KEY)), destination)

    assert stat.S_IMODE(destination.stat().st_mode) == 0o600


@pytest.mark.skipif(
    not hasattr(os, "O_NOFOLLOW"), reason="Sin O_NOFOLLOW (Windows) no se rechazan enlaces."
)
def test_rechaza_un_enlace_simbolico_como_origen(tmp_path: Path) -> None:
    real = _source(tmp_path, _encoded(_NEW_KEY))
    link = tmp_path / "link.key"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("No se pueden crear enlaces simbólicos en este entorno.")
    destination = _destination_with_old_key(tmp_path)

    with pytest.raises(ConfigurationError, match="No se pudo abrir el fichero de clave"):
        install_key_from_file(link, destination)

    _assert_untouched(destination)


def test_rechaza_un_origen_que_no_es_un_fichero_regular(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source(tmp_path, _encoded(_NEW_KEY))
    destination = _destination_with_old_key(tmp_path)
    real_fstat = os.fstat

    def fstat_de_un_directorio(file_descriptor: int) -> os.stat_result:
        real = real_fstat(file_descriptor)
        return os.stat_result((stat.S_IFDIR | 0o755, *tuple(real)[1:]))

    # Un directorio no se puede abrir como fichero en Windows, así que se simula
    # lo que `fstat` diría de un directorio o de una tubería abiertos.
    monkeypatch.setattr(keyring_module.os, "fstat", fstat_de_un_directorio)

    with pytest.raises(ConfigurationError, match="no es un fichero regular"):
        install_key_from_file(source, destination)

    _assert_untouched(destination)


def test_rechaza_un_directorio_como_origen(tmp_path: Path) -> None:
    directory = tmp_path / "a_directory"
    directory.mkdir()
    destination = _destination_with_old_key(tmp_path)

    with pytest.raises(ConfigurationError, match="no es un fichero regular|No se pudo abrir"):
        install_key_from_file(directory, destination)

    _assert_untouched(destination)


def test_rechaza_un_origen_demasiado_grande(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)
    source = _source(tmp_path, b"A" * 5000)

    with pytest.raises(ConfigurationError, match="supera 1024 bytes"):
        install_key_from_file(source, destination)

    _assert_untouched(destination)


@pytest.mark.parametrize(
    ("content", "expected_message"),
    [
        pytest.param(b"esto no es base64 !!!\n", "no es base64 válido", id="base64-invalido"),
        pytest.param(
            _encoded(bytes(KEY_LENGTH_BYTES - 1)),
            f"mide {KEY_LENGTH_BYTES - 1} bytes",
            id="demasiado-corta",
        ),
        pytest.param(
            _encoded(bytes(KEY_LENGTH_BYTES + 1)),
            f"mide {KEY_LENGTH_BYTES + 1} bytes",
            id="demasiado-larga",
        ),
        pytest.param(b"1:" + _encoded(_NEW_KEY), "varias versiones", id="varias-versiones"),
        pytest.param(b"\xff\xfe\n", "no es texto ASCII", id="no-ascii"),
    ],
)
def test_rechaza_contenido_invalido_sin_tocar_el_destino(
    tmp_path: Path, content: bytes, expected_message: str
) -> None:
    destination = _destination_with_old_key(tmp_path)

    with pytest.raises(ConfigurationError, match=expected_message):
        install_key_from_file(_source(tmp_path, content), destination)

    _assert_untouched(destination)


def test_los_mensajes_no_contienen_la_clave(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)
    leaked_text = base64.b64encode(_NEW_KEY).decode("ascii")
    # Misma clave conocida, con un `:` delante: se rechaza y el contenido es reconocible.
    source = _source(tmp_path, b"7:" + leaked_text.encode("ascii") + b"\n")

    with pytest.raises(ConfigurationError) as excinfo:
        install_key_from_file(source, destination)

    rendered = f"{excinfo.value} {excinfo.value!r} {excinfo.value.__cause__!r}"
    assert leaked_text not in rendered
    assert _NEW_KEY.hex() not in rendered


def test_el_repr_del_resultado_no_muestra_la_clave() -> None:
    installed = InstalledKey(key=_NEW_KEY, set_aside_path=None)

    assert base64.b64encode(_NEW_KEY).decode("ascii") not in repr(installed)
    assert str(_NEW_KEY) not in repr(installed)


def test_un_destino_que_es_un_directorio_se_rechaza(tmp_path: Path) -> None:
    destination = tmp_path / "secret.key"
    destination.mkdir()

    with pytest.raises(ConfigurationError, match="es un directorio"):
        install_key_from_file(_source(tmp_path, _encoded(_NEW_KEY)), destination)

    assert destination.is_dir()


def test_si_falla_el_reemplazo_se_devuelve_la_anterior_y_no_queda_temporal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    source = _source(tmp_path, _encoded(_NEW_KEY))
    real_replace = os.replace
    calls = 0

    def replace_que_falla_la_primera_vez(src: object, dst: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError(5, "fallo simulado")
        real_replace(src, dst)

    monkeypatch.setattr(keyring_module.os, "replace", replace_que_falla_la_primera_vez)

    with pytest.raises(ConfigurationError, match="La clave anterior, si la había, sigue"):
        install_key_from_file(source, destination)

    _assert_untouched(destination)


def test_si_no_se_puede_devolver_la_anterior_el_error_dice_donde_esta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    source = _source(tmp_path, _encoded(_NEW_KEY))

    def replace_que_siempre_falla(src: object, dst: object) -> None:
        raise OSError(5, "fallo simulado")

    monkeypatch.setattr(keyring_module.os, "replace", replace_que_siempre_falla)

    with pytest.raises(ConfigurationError, match=r"tampoco devolver la anterior.*set-aside-") as excinfo:
        install_key_from_file(source, destination)

    set_aside = [entry for entry in destination.parent.iterdir() if "set-aside-" in entry.name]
    assert len(set_aside) == 1
    assert set_aside[0].read_bytes() == _encoded(_OLD_KEY)
    assert str(set_aside[0]) in str(excinfo.value)
    assert not [entry for entry in destination.parent.iterdir() if entry.name.endswith(".tmp")]
