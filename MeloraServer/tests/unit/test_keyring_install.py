"""Instalación de una clave maestra aportada por el operador (`install_key`)."""

from __future__ import annotations

import base64
import os
import stat
from pathlib import Path

import pytest

from melora.platform import keyring as keyring_module
from melora.platform.errors import ConfigurationError
from melora.platform.keyring import (
    KEY_LENGTH_BYTES,
    InstalledKey,
    SetAsideExposure,
    UnsafeKeyDestinationError,
    UnsafeKeyDestinationReason,
    check_key_destination_writable,
    install_key,
    read_key_source,
    read_set_aside_key,
)

_NEW_KEY = bytes(range(100, 132))
_OLD_KEY = bytes(range(32))


def _install_from_source(source: Path, destination: Path) -> InstalledKey:
    return install_key(read_key_source(source), destination)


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
    destination.chmod(0o600)
    return destination


def _assert_untouched(destination: Path) -> None:
    assert destination.read_bytes() == _encoded(_OLD_KEY)
    assert sorted(entry.name for entry in destination.parent.iterdir()) == ["secret.key"]


def test_instala_la_clave_cuando_no_habia_ninguna(tmp_path: Path) -> None:
    keyring_dir = tmp_path / "keyring"
    keyring_dir.mkdir()
    destination = keyring_dir / "secret.key"

    result = _install_from_source(_source(tmp_path, _encoded(_NEW_KEY)), destination)

    assert result.key == _NEW_KEY
    assert result.set_aside_path is None
    assert destination.read_bytes() == _encoded(_NEW_KEY)
    assert [entry.name for entry in keyring_dir.iterdir()] == ["secret.key"]


def test_aparta_la_clave_anterior_intacta_y_no_la_borra(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)

    result = _install_from_source(_source(tmp_path, _encoded(_NEW_KEY)), destination)

    assert destination.read_bytes() == _encoded(_NEW_KEY)
    assert result.set_aside_path is not None
    assert result.set_aside_path.parent == destination.parent
    assert result.set_aside_path.name.startswith("secret.key.set-aside-")
    assert result.set_aside_path.read_bytes() == _encoded(_OLD_KEY)
    assert len(list(destination.parent.iterdir())) == 2


def test_dos_instalaciones_seguidas_no_se_pisan_las_claves_apartadas(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)
    first = _install_from_source(_source(tmp_path, _encoded(_NEW_KEY)), destination)
    second = _install_from_source(_source(tmp_path, _encoded(bytes(32))), destination)

    assert first.set_aside_path != second.set_aside_path
    assert first.set_aside_path is not None and second.set_aside_path is not None
    assert first.set_aside_path.read_bytes() == _encoded(_OLD_KEY)
    assert second.set_aside_path.read_bytes() == _encoded(_NEW_KEY)


@pytest.mark.skipif(os.name != "posix", reason="Los modos POSIX no se comprueban en Windows.")
def test_el_fichero_instalado_es_0600(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)

    _install_from_source(_source(tmp_path, _encoded(_NEW_KEY)), destination)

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
        _install_from_source(link, destination)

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
    # lo que `fstat` diría de un directorio abierto. El bloqueo de `open` ante una
    # tubería sin escritor sólo se puede ver en POSIX: lo cubre la prueba con `mkfifo`.
    monkeypatch.setattr(keyring_module.os, "fstat", fstat_de_un_directorio)

    with pytest.raises(ConfigurationError, match="no es un fichero regular"):
        _install_from_source(source, destination)

    _assert_untouched(destination)


def test_rechaza_un_directorio_como_origen(tmp_path: Path) -> None:
    directory = tmp_path / "a_directory"
    directory.mkdir()
    destination = _destination_with_old_key(tmp_path)

    with pytest.raises(ConfigurationError, match="no es un fichero regular|No se pudo abrir"):
        _install_from_source(directory, destination)

    _assert_untouched(destination)


def test_rechaza_un_origen_demasiado_grande(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)
    source = _source(tmp_path, b"A" * 5000)

    with pytest.raises(ConfigurationError, match="supera 1024 bytes"):
        _install_from_source(source, destination)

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
        _install_from_source(_source(tmp_path, content), destination)

    _assert_untouched(destination)


def test_los_mensajes_no_contienen_la_clave(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)
    leaked_text = base64.b64encode(_NEW_KEY).decode("ascii")
    # Misma clave conocida, con un `:` delante: se rechaza y el contenido es reconocible.
    source = _source(tmp_path, b"7:" + leaked_text.encode("ascii") + b"\n")

    with pytest.raises(ConfigurationError) as excinfo:
        _install_from_source(source, destination)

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
        _install_from_source(_source(tmp_path, _encoded(_NEW_KEY)), destination)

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
        _install_from_source(source, destination)

    _assert_untouched(destination)


def test_si_falla_el_enlace_de_apartado_no_se_cambia_nada_y_no_se_cita_una_ruta_apartada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)

    def link_que_falla(src: object, dst: object) -> None:
        raise OSError(5, "fallo simulado")

    monkeypatch.setattr(keyring_module.os, "link", link_que_falla)

    with pytest.raises(ConfigurationError, match="no se ha cambiado nada") as excinfo:
        install_key(_NEW_KEY, destination)

    assert "set-aside-" not in str(excinfo.value)
    _assert_untouched(destination)


def test_si_falla_el_reemplazo_tras_apartar_se_borra_el_duplicado_apartado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)

    def replace_que_siempre_falla(src: object, dst: object) -> None:
        raise OSError(5, "fallo simulado")

    monkeypatch.setattr(keyring_module.os, "replace", replace_que_siempre_falla)

    with pytest.raises(ConfigurationError, match="La clave anterior, si la había, sigue"):
        install_key(_NEW_KEY, destination)

    _assert_untouched(destination)


def test_si_no_se_puede_borrar_el_duplicado_apartado_el_error_lo_dice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)

    def replace_que_siempre_falla(src: object, dst: object) -> None:
        raise OSError(5, "fallo simulado")

    def unlink_que_falla_con_el_apartado(self: Path, missing_ok: bool = False) -> None:
        if "set-aside-" in self.name:
            raise OSError(5, "fallo simulado")
        real_unlink(self, missing_ok=missing_ok)

    real_unlink = Path.unlink
    monkeypatch.setattr(keyring_module.os, "replace", replace_que_siempre_falla)
    monkeypatch.setattr(Path, "unlink", unlink_que_falla_con_el_apartado)

    with pytest.raises(ConfigurationError, match=r"duplicado.*set-aside-"):
        install_key(_NEW_KEY, destination)

    assert destination.read_bytes() == _encoded(_OLD_KEY)
    set_aside = [entry for entry in destination.parent.iterdir() if "set-aside-" in entry.name]
    assert len(set_aside) == 1
    assert set_aside[0].read_bytes() == _encoded(_OLD_KEY)


def test_una_interrupcion_al_publicar_deja_la_clave_anterior_en_su_sitio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)

    def replace_interrumpido(src: object, dst: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(keyring_module.os, "replace", replace_interrumpido)

    with pytest.raises(KeyboardInterrupt):
        install_key(_NEW_KEY, destination)

    assert destination.read_bytes() == _encoded(_OLD_KEY)
    assert not [entry for entry in destination.parent.iterdir() if entry.name.endswith(".tmp")]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="os.mkfifo sólo existe en POSIX")
def test_una_tuberia_sin_escritor_como_origen_se_rechaza_sin_colgarse(tmp_path: Path) -> None:
    import signal

    fifo = tmp_path / "fifo.key"
    os.mkfifo(fifo)
    destination = _destination_with_old_key(tmp_path)

    def colgado(signum: int, frame: object) -> None:
        raise TimeoutError("la lectura del origen se quedó bloqueada")

    previous_handler = signal.signal(signal.SIGALRM, colgado)
    signal.alarm(5)
    try:
        with pytest.raises(ConfigurationError, match="no es un fichero regular"):
            _install_from_source(fifo, destination)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous_handler)

    _assert_untouched(destination)


@pytest.mark.parametrize("length", [0, KEY_LENGTH_BYTES - 1, KEY_LENGTH_BYTES + 1])
def test_install_key_rechaza_bytes_de_longitud_distinta(tmp_path: Path, length: int) -> None:
    destination = _destination_with_old_key(tmp_path)

    with pytest.raises(ConfigurationError, match=f"mide {length} bytes") as excinfo:
        install_key(b"\x07" * length, destination)

    assert "\\x07" not in str(excinfo.value)
    _assert_untouched(destination)


def test_install_key_con_la_misma_clave_no_aparta_ni_escribe_nada(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)
    before = destination.stat().st_mtime_ns

    result = install_key(_OLD_KEY, destination)

    assert result.already_installed is True
    assert result.set_aside_path is None
    assert result.key == _OLD_KEY
    assert destination.stat().st_mtime_ns == before
    _assert_untouched(destination)


def test_install_key_con_otra_clave_la_aparta_y_no_dice_ya_instalada(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)

    result = install_key(_NEW_KEY, destination)

    assert result.already_installed is False
    assert result.set_aside_path is not None
    assert result.set_aside_path.read_bytes() == _encoded(_OLD_KEY)
    assert destination.read_bytes() == _encoded(_NEW_KEY)


def test_install_key_con_destino_ilegible_sigue_con_la_instalacion_normal(
    tmp_path: Path,
) -> None:
    destination = _destination_with_old_key(tmp_path)
    destination.write_bytes(b"esto no es una clave\n")

    result = install_key(_NEW_KEY, destination)

    assert result.already_installed is False
    assert result.set_aside_path is not None
    assert result.set_aside_path.read_bytes() == b"esto no es una clave\n"
    assert destination.read_bytes() == _encoded(_NEW_KEY)


def test_si_falla_el_fsync_del_directorio_no_lanza_y_la_clave_queda_publicada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    destination = _destination_with_old_key(tmp_path)

    def fsync_que_falla(directory: Path) -> None:
        raise OSError(5, "fallo simulado")

    monkeypatch.setattr(keyring_module, "_fsync_directory", fsync_que_falla)

    with caplog.at_level("WARNING", logger=keyring_module.__name__):
        result = install_key(_NEW_KEY, destination)

    assert result.durability_confirmed is False
    assert destination.read_bytes() == _encoded(_NEW_KEY)
    assert result.set_aside_path is not None
    assert result.set_aside_path.read_bytes() == _encoded(_OLD_KEY)
    assert "fallo simulado" in caplog.text
    assert base64.b64encode(_NEW_KEY).decode("ascii") not in caplog.text


def test_read_set_aside_key_lee_la_clave_aunque_el_fichero_sea_legible_por_otros(tmp_path: Path) -> None:
    path = tmp_path / "secret.key.set-aside-x"
    path.write_bytes(_encoded(_OLD_KEY))
    if os.name == "posix":
        path.chmod(0o644)

    assert read_set_aside_key(path) == _OLD_KEY


@pytest.mark.parametrize("content", [b"no es base64 valido!!", b"", b"\xff\xfe", _encoded(_OLD_KEY[:5])])
def test_read_set_aside_key_devuelve_none_con_un_fichero_invalido(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "secret.key.set-aside-x"
    path.write_bytes(content)

    assert read_set_aside_key(path) is None


def test_read_set_aside_key_devuelve_none_si_no_existe_o_es_un_directorio(tmp_path: Path) -> None:
    assert read_set_aside_key(tmp_path / "no-existe") is None
    assert read_set_aside_key(tmp_path) is None


def test_la_instalacion_normal_confirma_la_escritura_y_no_marca_la_anterior_como_expuesta(
    tmp_path: Path,
) -> None:
    result = install_key(_NEW_KEY, _destination_with_old_key(tmp_path))

    assert result.durability_confirmed is True
    assert result.previous_key_was_exposed is False


@pytest.mark.skipif(os.name != "posix", reason="Los modos POSIX no se comprueban en Windows.")
def test_una_clave_anterior_con_modo_laxo_se_aparta_con_0600_y_se_marca_expuesta(
    tmp_path: Path,
) -> None:
    destination = _destination_with_old_key(tmp_path)
    destination.chmod(0o644)

    result = install_key(_NEW_KEY, destination)

    assert result.previous_key_was_exposed is True
    assert result.set_aside_path is not None
    assert stat.S_IMODE(result.set_aside_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    assert destination.read_bytes() == _encoded(_NEW_KEY)


@pytest.mark.skipif(os.name != "posix", reason="Los modos POSIX no se comprueban en Windows.")
def test_la_misma_clave_con_modo_laxo_se_aparta_restringida(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)
    destination.chmod(0o644)

    result = install_key(_OLD_KEY, destination)

    assert result.already_installed is False
    assert result.previous_key_was_exposed is True
    assert result.set_aside_path is not None
    assert stat.S_IMODE(result.set_aside_path.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != "posix", reason="Los modos POSIX no se comprueban en Windows.")
def test_una_clave_anterior_0600_no_se_marca_expuesta(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)
    destination.chmod(0o600)

    result = install_key(_NEW_KEY, destination)

    assert result.previous_key_was_exposed is False


def _fstat_con_tipo_y_modo(real_fstat: object, file_type: int, mode: int) -> object:
    def fake_fstat(file_descriptor: int) -> os.stat_result:
        real = real_fstat(file_descriptor)  # type: ignore[operator]
        return os.stat_result((file_type | mode, *tuple(real)[1:]))

    return fake_fstat


def _simular_apartado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, file_type: int, mode: int
) -> tuple[Path, list[tuple[int, int]]]:
    aside = tmp_path / "secret.key.set-aside-x"
    aside.write_bytes(_encoded(_OLD_KEY))
    fchmod_calls: list[tuple[int, int]] = []
    monkeypatch.setattr(keyring_module, "_permissions_are_checkable", lambda: True)
    monkeypatch.setattr(
        keyring_module.os, "fstat", _fstat_con_tipo_y_modo(os.fstat, file_type, mode)
    )
    # `fchmod` no existe en Windows.
    monkeypatch.setattr(
        keyring_module.os,
        "fchmod",
        lambda descriptor, new_mode: fchmod_calls.append((descriptor, new_mode)),
        raising=False,
    )
    return aside, fchmod_calls


def test_restringir_lo_apartado_con_modo_laxo_simulado_hace_fchmod_0600(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    aside, fchmod_calls = _simular_apartado(tmp_path, monkeypatch, stat.S_IFREG, 0o644)

    assert keyring_module._restrict_set_aside(aside) is SetAsideExposure.RESTRICTED

    assert [mode for _, mode in fchmod_calls] == [0o600]


def test_restringir_lo_apartado_con_0600_simulado_no_toca_nada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    aside, fchmod_calls = _simular_apartado(tmp_path, monkeypatch, stat.S_IFREG, 0o600)

    assert keyring_module._restrict_set_aside(aside) is SetAsideExposure.NOT_EXPOSED

    assert fchmod_calls == []


def test_restringir_un_apartado_que_no_es_fichero_regular_no_hace_fchmod_y_lo_marca_expuesto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    aside, fchmod_calls = _simular_apartado(tmp_path, monkeypatch, stat.S_IFLNK, 0o777)

    assert keyring_module._restrict_set_aside(aside) is SetAsideExposure.EXPOSED_NOT_RESTRICTED

    assert fchmod_calls == []


def test_si_falla_el_fchmod_de_lo_apartado_no_lanza_y_se_marca_expuesta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    aside, _ = _simular_apartado(tmp_path, monkeypatch, stat.S_IFREG, 0o644)

    def fchmod_que_falla(descriptor: int, mode: int) -> None:
        raise OSError(1, "fallo simulado")

    monkeypatch.setattr(keyring_module.os, "fchmod", fchmod_que_falla, raising=False)

    with caplog.at_level("WARNING", logger=keyring_module.__name__):
        exposure = keyring_module._restrict_set_aside(aside)

    assert exposure is SetAsideExposure.EXPOSED_NOT_RESTRICTED
    assert "fallo simulado" in caplog.text


def test_si_falla_abrir_lo_apartado_no_se_afirma_que_quedo_restringido(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    aside, fchmod_calls = _simular_apartado(tmp_path, monkeypatch, stat.S_IFREG, 0o644)

    def open_que_falla(path: object, flags: int, *args: object) -> int:
        raise OSError(13, "sin permiso simulado")

    monkeypatch.setattr(keyring_module.os, "open", open_que_falla)

    assert keyring_module._restrict_set_aside(aside) is SetAsideExposure.EXPOSED_NOT_RESTRICTED
    assert fchmod_calls == []


@pytest.mark.parametrize(
    ("simulated", "expected_exposure"),
    [
        (SetAsideExposure.NOT_EXPOSED, SetAsideExposure.NOT_EXPOSED),
        (SetAsideExposure.RESTRICTED, SetAsideExposure.RESTRICTED),
        (SetAsideExposure.EXPOSED_NOT_RESTRICTED, SetAsideExposure.EXPOSED_NOT_RESTRICTED),
    ],
)
def test_install_key_propaga_el_estado_de_exposicion_y_el_bool_derivado(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    simulated: SetAsideExposure,
    expected_exposure: SetAsideExposure,
) -> None:
    destination = _destination_with_old_key(tmp_path)
    monkeypatch.setattr(keyring_module, "_restrict_set_aside", lambda path: simulated)

    result = install_key(_NEW_KEY, destination)

    assert result.set_aside_exposure is expected_exposure
    assert result.previous_key_was_exposed is (simulated is not SetAsideExposure.NOT_EXPOSED)


def test_check_con_el_llavero_vacio_acepta_aunque_link_falle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def link_que_falla(*args: object, **kwargs: object) -> None:
        raise OSError(1, "sin enlaces duros simulado")

    monkeypatch.setattr(keyring_module.os, "link", link_que_falla)

    check_key_destination_writable(tmp_path / "secret.key")


def test_check_con_destino_existente_y_link_que_falla_rechaza(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)

    def link_que_falla(*args: object, **kwargs: object) -> None:
        raise OSError(1, "sin enlaces duros simulado")

    monkeypatch.setattr(keyring_module.os, "link", link_que_falla)

    with pytest.raises(ConfigurationError, match="no admite enlaces duros"):
        check_key_destination_writable(destination)


def test_check_rechaza_un_destino_en_otro_dispositivo_que_su_directorio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    real_lstat = os.lstat
    destination_path = str(destination)

    def lstat_con_otro_dispositivo(path: object, *args: object, **kwargs: object) -> os.stat_result:
        real = real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]
        if str(path) != destination_path:
            return real
        fields = list(real)
        fields[2] = real.st_dev + 1
        return os.stat_result(fields)

    monkeypatch.setattr(keyring_module.os, "lstat", lstat_con_otro_dispositivo)

    with pytest.raises(ConfigurationError, match="dispositivo distinto"):
        check_key_destination_writable(destination)


def test_check_acepta_un_destino_en_el_mismo_dispositivo(tmp_path: Path) -> None:
    check_key_destination_writable(_destination_with_old_key(tmp_path))


def test_clave_instalada_que_no_es_regular_no_cuenta_como_igual_y_no_se_cuelga(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    monkeypatch.setattr(
        keyring_module.os, "fstat", _fstat_con_tipo_y_modo(os.fstat, stat.S_IFIFO, 0o600)
    )

    assert keyring_module._installed_key_equals(destination, _OLD_KEY) is False


def test_clave_instalada_igual_sigue_contando_como_igual(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)
    destination.chmod(0o600)

    assert keyring_module._installed_key_equals(destination, _OLD_KEY) is True
    assert keyring_module._installed_key_equals(destination, _NEW_KEY) is False


@pytest.mark.parametrize("link_supports_follow", [True, False])
def test_el_enlace_duro_no_sigue_enlaces_simbolicos_cuando_se_puede(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, link_supports_follow: bool
) -> None:
    source = tmp_path / "source"
    source.write_bytes(b"x")
    calls: list[dict[str, object]] = []

    def link_que_anota(src: object, dst: object, **kwargs: object) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(keyring_module.os, "link", link_que_anota)
    monkeypatch.setattr(
        keyring_module.os,
        "supports_follow_symlinks",
        {link_que_anota} if link_supports_follow else set(),
    )

    keyring_module._hard_link(source, tmp_path / "link")

    assert calls == ([{"follow_symlinks": False}] if link_supports_follow else [{}])


def test_check_destino_que_es_un_directorio_se_rechaza(tmp_path: Path) -> None:
    destination = tmp_path / "secret.key"
    destination.mkdir()

    with pytest.raises(ConfigurationError, match="es un directorio"):
        check_key_destination_writable(destination)


def test_check_padre_inexistente_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="no existe o no es un directorio"):
        check_key_destination_writable(tmp_path / "no_hay" / "secret.key")


def test_check_padre_que_es_un_fichero_se_rechaza(tmp_path: Path) -> None:
    parent = tmp_path / "fichero"
    parent.write_bytes(b"x")

    with pytest.raises(ConfigurationError, match="no existe o no es un directorio"):
        check_key_destination_writable(parent / "secret.key")


@pytest.mark.skipif(
    os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="chmod 0500 sólo restringe en POSIX y no a root.",
)
def test_check_padre_de_solo_lectura_se_rechaza(tmp_path: Path) -> None:
    parent = tmp_path / "keyring"
    parent.mkdir()
    parent.chmod(0o500)
    try:
        with pytest.raises(ConfigurationError, match="No se puede escribir"):
            check_key_destination_writable(parent / "secret.key")
    finally:
        parent.chmod(0o700)


def test_check_padre_no_escribible_se_rechaza_con_la_sonda_simulada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = tmp_path / "keyring"
    parent.mkdir()
    real_open = os.open

    def open_que_niega_la_sonda(path: object, *args: object, **kwargs: object) -> int:
        if ".probe-" in Path(str(path)).name:
            raise PermissionError(13, "Permission denied")
        return real_open(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(keyring_module.os, "open", open_que_niega_la_sonda)

    with pytest.raises(ConfigurationError, match="No se puede escribir"):
        check_key_destination_writable(parent / "secret.key")


def _lstat_con_tipo(real_lstat: object, name: str, file_type: int, uid: int | None = None) -> object:
    def fake_lstat(path: object, *args: object, **kwargs: object) -> os.stat_result:
        real = real_lstat(path, *args, **kwargs)  # type: ignore[operator]
        if Path(str(path)).name != name:
            return real  # type: ignore[no-any-return]
        fields = list(tuple(real))
        fields[0] = file_type | 0o600
        if uid is not None:
            fields[4] = uid
        return os.stat_result(tuple(fields))

    return fake_lstat


def test_check_destino_enlace_simbolico_real_se_rechaza_sin_tocar_nada(tmp_path: Path) -> None:
    target = tmp_path / "fuera.key"
    target.write_bytes(_encoded(_OLD_KEY))
    keyring_dir = tmp_path / "keyring"
    keyring_dir.mkdir()
    destination = keyring_dir / "secret.key"
    try:
        destination.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("No se pueden crear enlaces simbólicos aquí.")

    with pytest.raises(ConfigurationError, match="no es un fichero regular"):
        check_key_destination_writable(destination)

    assert sorted(path.name for path in keyring_dir.iterdir()) == ["secret.key"]
    assert target.read_bytes() == _encoded(_OLD_KEY)


def test_check_destino_enlace_simbolico_simulado_se_rechaza(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    monkeypatch.setattr(
        keyring_module.os, "lstat", _lstat_con_tipo(os.lstat, destination.name, stat.S_IFLNK)
    )

    with pytest.raises(ConfigurationError, match="no es un fichero regular"):
        check_key_destination_writable(destination)

    assert sorted(path.name for path in tmp_path.rglob("*") if path.is_file()) == ["secret.key"]


def test_check_si_falla_el_enlace_duro_de_la_sonda_se_rechaza_sin_dejar_sondas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)

    def link_que_falla(source: object, target: object, *args: object, **kwargs: object) -> None:
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(keyring_module.os, "link", link_que_falla)

    with pytest.raises(ConfigurationError, match="no admite enlaces duros"):
        check_key_destination_writable(destination)

    assert [entry.name for entry in destination.parent.iterdir()] == ["secret.key"]


def test_check_destino_de_otro_propietario_se_rechaza(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    monkeypatch.setattr(keyring_module, "_permissions_are_checkable", lambda: True)
    monkeypatch.setattr(keyring_module.os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(
        keyring_module.os,
        "lstat",
        _lstat_con_tipo(os.lstat, destination.name, stat.S_IFREG, uid=2000),
    )

    with pytest.raises(ConfigurationError, match="pertenece a otro usuario"):
        check_key_destination_writable(destination)


def test_check_destino_de_otro_propietario_se_acepta_si_el_proceso_es_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    monkeypatch.setattr(keyring_module, "_permissions_are_checkable", lambda: True)
    monkeypatch.setattr(keyring_module.os, "getuid", lambda: 0, raising=False)
    monkeypatch.setattr(
        keyring_module.os,
        "lstat",
        _lstat_con_tipo(os.lstat, destination.name, stat.S_IFREG, uid=2000),
    )

    check_key_destination_writable(destination)


def test_install_key_con_destino_enlace_simbolico_simulado_se_rechaza_sin_cambiar_nada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    monkeypatch.setattr(
        keyring_module.os, "lstat", _lstat_con_tipo(os.lstat, destination.name, stat.S_IFLNK)
    )

    with pytest.raises(ConfigurationError, match="no es un fichero regular"):
        install_key(_NEW_KEY, destination)

    _assert_untouched(destination)


def test_check_la_sonda_de_enlace_se_hace_sobre_el_destino_real_y_no_deja_sondas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    real_link = os.link
    linked_sources: list[str] = []

    def link_que_registra(source: object, target: object, *args: object, **kwargs: object) -> None:
        linked_sources.append(Path(str(source)).name)
        real_link(source, target, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(keyring_module.os, "link", link_que_registra)

    check_key_destination_writable(destination)

    assert linked_sources == [destination.name]
    assert [entry.name for entry in destination.parent.iterdir()] == ["secret.key"]


def test_check_un_destino_montado_aparte_falla_en_la_sonda_aunque_comparta_dispositivo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    real_link = os.link

    def link_con_exdev_solo_para_el_destino(source: object, target: object, *args: object, **kwargs: object) -> None:
        if Path(str(source)).name == destination.name:
            raise OSError(18, "Invalid cross-device link")
        real_link(source, target, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(keyring_module.os, "link", link_con_exdev_solo_para_el_destino)

    with pytest.raises(ConfigurationError, match="montado aparte"):
        check_key_destination_writable(destination)

    assert [entry.name for entry in destination.parent.iterdir()] == ["secret.key"]


def test_check_un_montaje_suelto_ajeno_se_rechaza_como_montaje_y_no_como_propietario(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = _destination_with_old_key(tmp_path)
    real_lstat = os.lstat

    def lstat_ajeno_y_en_otro_dispositivo(path: object, *args: object, **kwargs: object) -> os.stat_result:
        real = real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]
        if Path(str(path)).name != destination.name:
            return real
        fields = list(tuple(real))
        fields[2] = real.st_dev + 1
        fields[4] = 2000
        return os.stat_result(tuple(fields))

    monkeypatch.setattr(keyring_module, "_permissions_are_checkable", lambda: True)
    monkeypatch.setattr(keyring_module.os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(keyring_module.os, "lstat", lstat_ajeno_y_en_otro_dispositivo)

    with pytest.raises(UnsafeKeyDestinationError) as raised:
        check_key_destination_writable(destination)

    assert raised.value.reason is UnsafeKeyDestinationReason.OTHER_MOUNT


@pytest.mark.parametrize(
    ("file_type", "uid", "expected_reason"),
    [
        (stat.S_IFLNK, None, UnsafeKeyDestinationReason.NOT_REGULAR),
        (stat.S_IFREG, 2000, UnsafeKeyDestinationReason.FOREIGN_OWNER),
    ],
)
def test_check_la_excepcion_del_destino_inseguro_lleva_su_motivo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    file_type: int,
    uid: int | None,
    expected_reason: UnsafeKeyDestinationReason,
) -> None:
    destination = _destination_with_old_key(tmp_path)
    monkeypatch.setattr(keyring_module, "_permissions_are_checkable", lambda: True)
    monkeypatch.setattr(keyring_module.os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(
        keyring_module.os, "lstat", _lstat_con_tipo(os.lstat, destination.name, file_type, uid=uid)
    )

    with pytest.raises(UnsafeKeyDestinationError) as raised:
        check_key_destination_writable(destination)

    assert raised.value.reason is expected_reason


def test_check_caso_bueno_no_deja_ningun_fichero(tmp_path: Path) -> None:
    destination = _destination_with_old_key(tmp_path)

    check_key_destination_writable(destination)
    check_key_destination_writable(tmp_path / "keyring" / "otra.key")

    _assert_untouched(destination)
