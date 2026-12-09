"""Clave maestra, llavero y derivación por propósito.

Sin base de datos: `load_keyring` recibe como argumento lo que en producción
leerá de PostgreSQL (`key_versions_in_use`), justo para poder probarlo aquí.

Los dos grupos que más importan:

- `test_sin_llavero_y_con_estado_guardado_...`: el fallo cerrado. Un
  arranque que no es el primero, sin llavero, **no** debe generar una clave.
- `test_vectores_fijos_...`: los valores derivados de una clave conocida están
  congelados.
"""

from __future__ import annotations

import base64
import logging
import os
import stat
from pathlib import Path

import pytest

from melora.platform import keyring as keyring_module
from melora.platform.config import (
    DEFAULT_SECRET_KEY_FILE,
    SECRET_KEY_ENV,
    SECRET_KEY_FILE_ENV,
    KeyringSettings,
    load_keyring_settings,
)
from melora.platform.errors import DatabaseUnavailableError, ConfigurationError, KeyringUnavailableError
from melora.platform.keyring import (
    INITIAL_KEY_VERSION,
    KEY_LENGTH_BYTES,
    KeyPurpose,
    Keyring,
    _hkdf_sha256,
    load_keyring,
    load_keyring_if_present,
    mode_exposes_key_to_group_or_others,
)

_IS_POSIX = os.name == "posix"

#: Nada guardado depende de ninguna clave: primer arranque de verdad.
_NOTHING_IN_USE: frozenset[int] = frozenset()
#: Hay algo cifrado (o un tombstone) con la versión 1: no es un primer arranque.
_VERSION_1_IN_USE = frozenset({INITIAL_KEY_VERSION})

_MASTER_KEY_A = bytes(range(32))
_MASTER_KEY_B = bytes(reversed(range(32)))


def _b64(key: bytes) -> str:
    return base64.b64encode(key).decode("ascii")


def _write_key_file(path: Path, key: bytes) -> Path:
    path.write_text(_b64(key) + "\n", encoding="ascii")
    # En POSIX el modo importa y `write_text` respeta la umask; en Windows es
    # inocuo. Sin esto el test dependería de la umask de quien lo ejecuta.
    path.chmod(0o600)
    return path


def _settings(
    *,
    key_file: Path | None = None,
    inline: str | None = None,
    default_file: Path,
) -> KeyringSettings:
    return KeyringSettings(
        secret_key_file=key_file, inline_secret_key=inline, default_key_file=default_file
    )


# --- La clave de entorno --------------------------------------------------------


def test_una_clave_base64_del_entorno_se_usa_tal_cual(tmp_path: Path) -> None:
    settings = _settings(inline=_b64(_MASTER_KEY_A), default_file=tmp_path / "unused.key")

    keyring = load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)

    # "Tal cual" se afirma derivando: la subclave es la que sale de **esa**
    # clave, no la de una generada ni la de una transformación de ella.
    expected = Keyring(INITIAL_KEY_VERSION, {INITIAL_KEY_VERSION: _MASTER_KEY_A})
    assert keyring.derive(KeyPurpose.MISC) == expected.derive(KeyPurpose.MISC)
    assert not (tmp_path / "unused.key").exists(), "con clave en el entorno no se genera nada"


@pytest.mark.parametrize(
    "malformed",
    [
        "esto no es base64 !!!",
        _b64(bytes(31)),
        _b64(bytes(33)),
        "=",
        "clave:con:dos:puntos",
    ],
)
def test_una_clave_mal_formada_es_un_configuration_error_claro(
    tmp_path: Path, malformed: str
) -> None:
    settings = _settings(inline=malformed, default_file=tmp_path / "unused.key")

    with pytest.raises(ConfigurationError) as raised:
        load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)

    # Un error de configuración no es un fallo cerrado por llavero perdido, y
    # el mensaje nombra la variable sin copiar el valor.
    assert not isinstance(raised.value, KeyringUnavailableError)
    assert SECRET_KEY_ENV in str(raised.value)
    assert malformed not in str(raised.value)


# --- El fichero, y su prioridad ---------------------------------------------------


def test_el_fichero_gana_a_la_variable_cuando_estan_las_dos(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    key_file = _write_key_file(tmp_path / "from-file.key", _MASTER_KEY_A)
    settings = _settings(
        key_file=key_file, inline=_b64(_MASTER_KEY_B), default_file=tmp_path / "unused.key"
    )

    with caplog.at_level(logging.WARNING, logger=keyring_module.__name__):
        keyring = load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)

    from_a = Keyring(INITIAL_KEY_VERSION, {INITIAL_KEY_VERSION: _MASTER_KEY_A})
    from_b = Keyring(INITIAL_KEY_VERSION, {INITIAL_KEY_VERSION: _MASTER_KEY_B})
    assert keyring.derive(KeyPurpose.MEDIA) == from_a.derive(KeyPurpose.MEDIA)
    assert keyring.derive(KeyPurpose.MEDIA) != from_b.derive(KeyPurpose.MEDIA)
    assert SECRET_KEY_FILE_ENV in caplog.text, "el aviso de la variable ignorada debe ser visible"


def test_un_fichero_configurado_que_no_existe_no_cae_en_silencio_a_la_variable(
    tmp_path: Path,
) -> None:
    settings = _settings(
        key_file=tmp_path / "typo.key",
        inline=_b64(_MASTER_KEY_B),
        default_file=tmp_path / "unused.key",
    )

    with pytest.raises(ConfigurationError):
        load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)


def test_un_directorio_donde_debia_haber_un_fichero_no_se_toma_por_falta_de_clave(
    tmp_path: Path,
) -> None:
    """Docker crea un directorio al montar un fichero del anfitrión que no existe."""
    (tmp_path / "secret.key").mkdir()
    settings = _settings(key_file=tmp_path / "secret.key", default_file=tmp_path / "unused.key")

    with pytest.raises(ConfigurationError, match="directorio"):
        load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)


# --- La sonda de solo lectura ---------------------------------------------------------


def test_la_sonda_sin_ningun_fichero_devuelve_none_y_no_escribe_nada(tmp_path: Path) -> None:
    key_directory = tmp_path / "keyring"
    key_directory.mkdir()
    settings = _settings(default_file=key_directory / "default.key")

    assert load_keyring_if_present(settings) is None
    assert list(key_directory.iterdir()) == []


def test_la_sonda_con_fichero_configurado_ausente_no_lo_genera(tmp_path: Path) -> None:
    key_directory = tmp_path / "keyring"
    key_directory.mkdir()
    settings = _settings(key_file=key_directory / "typo.key", default_file=key_directory / "default.key")

    assert load_keyring_if_present(settings) is None
    assert list(key_directory.iterdir()) == []


def test_la_sonda_con_fichero_valido_devuelve_esa_clave(tmp_path: Path) -> None:
    key_file = _write_key_file(tmp_path / "default.key", _MASTER_KEY_A)
    expected = load_keyring(
        _settings(default_file=key_file), read_versions_in_use=lambda: _NOTHING_IN_USE
    )

    probed = load_keyring_if_present(_settings(default_file=key_file))

    assert probed is not None
    assert probed.versions == expected.versions
    assert probed.derive(KeyPurpose.TOMBSTONE) == expected.derive(KeyPurpose.TOMBSTONE)


def test_la_sonda_con_la_ruta_siendo_un_directorio_es_un_configuration_error(tmp_path: Path) -> None:
    (tmp_path / "secret.key").mkdir()
    settings = _settings(key_file=tmp_path / "secret.key", default_file=tmp_path / "unused.key")

    with pytest.raises(ConfigurationError, match="directorio"):
        load_keyring_if_present(settings)


def test_la_sonda_con_fichero_ausente_y_variable_en_linea_da_el_mismo_error(tmp_path: Path) -> None:
    settings = _settings(
        key_file=tmp_path / "typo.key", inline=_b64(_MASTER_KEY_B), default_file=tmp_path / "unused.key"
    )

    with pytest.raises(ConfigurationError, match="también está definida"):
        load_keyring_if_present(settings)
    assert list(tmp_path.iterdir()) == []


def test_la_sonda_con_solo_la_variable_en_linea_la_usa(tmp_path: Path) -> None:
    settings = _settings(inline=_b64(_MASTER_KEY_B), default_file=tmp_path / "unused.key")

    assert load_keyring_if_present(settings) is not None
    assert list(tmp_path.iterdir()) == []


# --- Primer arranque -----------------------------------------------------------------


def test_primer_arranque_genera_la_clave_la_escribe_y_avisa_sin_revelarla(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    key_path = tmp_path / "keyring" / "secret.key"
    settings = _settings(default_file=key_path)

    with caplog.at_level(logging.INFO, logger=keyring_module.__name__):
        first = load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)

    assert key_path.is_file()
    written = base64.b64decode(key_path.read_text(encoding="ascii").strip(), validate=True)
    assert len(written) == KEY_LENGTH_BYTES
    if _IS_POSIX:
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert "copia" in caplog.text and "PRIMER ARRANQUE" in caplog.text
    assert _b64(written) not in caplog.text, "la clave no se registra"
    assert [p.name for p in key_path.parent.iterdir()] == ["secret.key"], (
        "no debe quedar el fichero temporal"
    )

    # Y el segundo arranque, ya con clave en disco, es la misma clave.
    second = load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)
    assert second.derive(KeyPurpose.TOMBSTONE) == first.derive(KeyPurpose.TOMBSTONE)


def test_primer_arranque_con_fichero_configurado_lo_genera_en_esa_ruta(tmp_path: Path) -> None:
    configured = tmp_path / "operator-chosen.key"
    settings = _settings(key_file=configured, default_file=tmp_path / "default.key")

    load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)

    assert configured.is_file()
    assert not (tmp_path / "default.key").exists()


def test_un_fallo_de_escritura_es_un_configuration_error_y_no_un_fallo_cerrado(
    tmp_path: Path,
) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x")
    settings = _settings(default_file=blocker / "secret.key")

    with pytest.raises(ConfigurationError) as raised:
        load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)

    assert not isinstance(raised.value, KeyringUnavailableError)


# --- Fallo cerrado: el test que importa ---------------------------------------


def test_sin_llavero_y_con_estado_guardado_el_arranque_falla_y_no_genera_clave(
    tmp_path: Path,
) -> None:
    """Un arranque que no es el primero y no tiene llavero falla en vez de generar una clave.

    Hay estado que depende de la versión 1 (un ciphertext o un tombstone) y no
    hay llavero: no es un primer arranque. Tiene que **fallar**, y ningún
    fichero de clave puede haber aparecido: si el arranque "funcionara" con una
    clave recién generada, no descifraría nada de lo existente y los digests de
    tombstone serían irrecalculables.
    """
    key_path = tmp_path / "keyring" / "secret.key"
    settings = _settings(default_file=key_path)

    with pytest.raises(KeyringUnavailableError):
        load_keyring(settings, read_versions_in_use=lambda: _VERSION_1_IN_USE)

    assert not key_path.exists(), "se generó una clave a pesar de haber estado que la necesita"
    assert not key_path.parent.exists(), "ni siquiera debe haberse creado el directorio"


def test_la_consulta_de_versiones_en_uso_incluye_los_digests_de_m24a() -> None:
    """L-B: `app_user` y el diario llevan `digest_key_version`; sin ellos un llavero perdido genera clave."""
    from melora.data.keyring_check import _VERSIONS_IN_USE_SQL

    sql = str(_VERSIONS_IN_USE_SQL)
    assert "digest_key_version FROM app_user" in sql
    assert "digest_key_version FROM security_journal_entry" in sql  # via writer.JOURNAL_KEY_VERSIONS_IN_USE_SQL


def test_sin_llavero_y_con_solo_digests_de_usuario_guardados_no_genera_clave(tmp_path: Path) -> None:
    """L-B: lo que devuelve la consulta con solo `app_user.digest_key_version` ya guardado."""
    key_path = tmp_path / "keyring" / "secret.key"
    settings = _settings(default_file=key_path)

    with pytest.raises(KeyringUnavailableError):
        load_keyring(settings, read_versions_in_use=lambda: frozenset({1}))

    assert not key_path.parent.exists()


def test_lo_unico_que_separa_primer_arranque_de_llavero_perdido_es_el_estado_guardado(
    tmp_path: Path,
) -> None:
    """Mismo entorno, mismo disco vacío: solo cambia la señal de la base de datos."""
    settings = _settings(key_file=tmp_path / "secret.key", default_file=tmp_path / "unused.key")

    with pytest.raises(KeyringUnavailableError):
        load_keyring(settings, read_versions_in_use=lambda: _VERSION_1_IN_USE)
    assert not (tmp_path / "secret.key").exists()

    load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)
    assert (tmp_path / "secret.key").is_file()


def test_el_fallo_cerrado_tambien_vale_para_el_fichero_configurado(tmp_path: Path) -> None:
    settings = _settings(key_file=tmp_path / "secret.key", default_file=tmp_path / "unused.key")

    with pytest.raises(KeyringUnavailableError):
        load_keyring(settings, read_versions_in_use=lambda: _VERSION_1_IN_USE)

    assert not (tmp_path / "secret.key").exists()


def test_un_llavero_al_que_le_falta_una_version_en_uso_falla_cerrado(tmp_path: Path) -> None:
    settings = _settings(inline=_b64(_MASTER_KEY_A), default_file=tmp_path / "unused.key")

    with pytest.raises(KeyringUnavailableError, match="2"):
        load_keyring(settings, read_versions_in_use=lambda: frozenset({1, 2}))


def test_derivar_con_una_version_que_no_esta_falla_cerrado() -> None:
    keyring = Keyring(1, {1: _MASTER_KEY_A})

    with pytest.raises(KeyringUnavailableError):
        keyring.derive(KeyPurpose.TOMBSTONE, key_version=2)


# --- Permisos ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "exposed"),
    [
        (0o600, False),
        (0o400, False),
        (0o640, True),
        (0o604, True),
        (0o660, True),
        (0o644, True),
        (0o777, True),
    ],
)
def test_que_modos_se_consideran_expuestos(mode: int, exposed: bool) -> None:
    assert mode_exposes_key_to_group_or_others(mode) is exposed


@pytest.mark.skipif(not _IS_POSIX, reason="los permisos POSIX no existen en este sistema")
@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644])
def test_en_posix_un_fichero_legible_por_grupo_u_otros_se_niega_a_arrancar(
    tmp_path: Path, mode: int
) -> None:
    key_file = _write_key_file(tmp_path / "secret.key", _MASTER_KEY_A)
    key_file.chmod(mode)
    settings = _settings(key_file=key_file, default_file=tmp_path / "unused.key")

    with pytest.raises(ConfigurationError, match="legible por grupo u otros"):
        load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)


def test_sin_permisos_posix_se_dice_en_el_log_que_la_comprobacion_no_se_hizo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """No se finge que pasó: el fichero se lee, pero el log declara que no se comprobó."""
    monkeypatch.setattr(keyring_module, "_permissions_are_checkable", lambda: False)
    key_file = _write_key_file(tmp_path / "secret.key", _MASTER_KEY_A)
    key_file.chmod(0o644)  # inocuo en Windows; en POSIX es lo que la comprobación rechazaría
    settings = _settings(key_file=key_file, default_file=tmp_path / "unused.key")

    with caplog.at_level(logging.WARNING, logger=keyring_module.__name__):
        load_keyring(settings, read_versions_in_use=lambda: _NOTHING_IN_USE)

    assert "NO se ha hecho" in caplog.text


# --- Derivación ---------------------------------------------------------------------------


def test_las_cinco_subclaves_son_distintas_entre_si_y_de_la_maestra() -> None:
    keyring = Keyring(1, {1: _MASTER_KEY_A})

    derived = [keyring.derive(purpose) for purpose in KeyPurpose]

    assert len(derived) == 5
    assert len(set(derived)) == 5
    assert _MASTER_KEY_A not in derived
    assert all(len(key) == KEY_LENGTH_BYTES for key in derived)


def test_cada_subclave_es_estable_entre_llamadas() -> None:
    keyring = Keyring(1, {1: _MASTER_KEY_A})

    for purpose in KeyPurpose:
        assert keyring.derive(purpose) == keyring.derive(purpose)
        assert keyring.derive(purpose) == keyring.derive(purpose, key_version=1)


def test_dos_claves_maestras_distintas_dan_subclaves_distintas() -> None:
    from_a = Keyring(1, {1: _MASTER_KEY_A})
    from_b = Keyring(1, {1: _MASTER_KEY_B})

    for purpose in KeyPurpose:
        assert from_a.derive(purpose) != from_b.derive(purpose)


def test_sin_version_se_usa_la_activa_y_con_version_la_pedida() -> None:
    keyring = Keyring(2, {1: _MASTER_KEY_A, 2: _MASTER_KEY_B})

    assert keyring.derive(KeyPurpose.MISC) == Keyring(1, {1: _MASTER_KEY_B}).derive(
        KeyPurpose.MISC
    )
    assert keyring.derive(KeyPurpose.MISC, key_version=1) == Keyring(
        1, {1: _MASTER_KEY_A}
    ).derive(KeyPurpose.MISC)
    assert keyring.versions == frozenset({1, 2})


def test_las_etiquetas_de_los_propositos_estan_congeladas() -> None:
    """Cambiar un valor cambia todo lo derivado con él: ver `KeyPurpose`."""
    assert {purpose.name: purpose.value for purpose in KeyPurpose} == {
        "INSTANCE_SECRETS": "k_instance_secrets",
        "USER_SECRETS": "k_user_secrets",
        "MEDIA": "k_media",
        "TOMBSTONE": "k_tombstone",
        "MISC": "k_misc",
    }


def test_vectores_fijos_de_la_derivacion() -> None:
    """Una clave maestra conocida produce cinco subclaves conocidas, escritas a mano.

    **Congelados**, igual que los de `variant_key`. La razón es peor aquí: el
    digest de un tombstone se calcula con `k_tombstone` y no se puede recalcular
    después, porque el `user_id` que lo produjo ya no existe. Si un cambio de
    etiqueta, de prefijo, de sal o de algoritmo modificara estos valores, todos
    los tombstones ya escritos dejarían de poder compararse con nada, sin error
    y sin remedio. Si este test falla, **no se actualizan los vectores**: se
    revierte el cambio.

    Los valores se calcularon con una implementación independiente de la
    del módulo (HMAC directo, un solo bloque de expansión).
    """
    keyring = Keyring(1, {1: bytes(range(32))})

    assert {purpose.name: keyring.derive(purpose).hex() for purpose in KeyPurpose} == {
        "INSTANCE_SECRETS": "3a8b549cf88ee8551aa02360d517c032edea2bf53fa77e79a9a1a15092a6bd7f",
        "USER_SECRETS": "3e569dbbfa913777d42d0ce29bb3c3b6dc271d436cc3ab6b2a2d0972506afd67",
        "MEDIA": "fe653fd5150cae7768103f71c18fa6cacf043bfbf2d5c062f63c9c21b7043ff1",
        "TOMBSTONE": "ed2a31ea8c9181de8ce95b20766bdf9b46ad19dec19da4f71ea00c6b69df75d5",
        "MISC": "db75706e46f9a5be406ab1e2a81568a0ace3b34cdb514164e98aace7ec468a19",
    }


def test_hkdf_coincide_con_los_vectores_oficiales_del_rfc_5869() -> None:
    """Sin esto, "HKDF" sería solo el nombre que le damos a nuestra implementación."""
    # RFC 5869, apéndice A.1 (con sal e info) y A.3 (sal e info vacías).
    case_1 = _hkdf_sha256(
        bytes([0x0B] * 22),
        info=bytes(range(0xF0, 0xFA)),
        length=42,
        salt=bytes(range(0x0D)),
    )
    case_3 = _hkdf_sha256(bytes([0x0B] * 22), info=b"", length=42)

    assert case_1.hex() == (
        "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
        "34007208d5b887185865"
    )
    assert case_3.hex() == (
        "8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d"
        "9d201395faa4b61a96c8"
    )


# --- Nada de la clave sale por repr ---------------------------------------------------------


def test_ni_el_llavero_ni_los_ajustes_muestran_la_clave_en_su_repr(tmp_path: Path) -> None:
    keyring = Keyring(1, {1: _MASTER_KEY_A})
    settings = _settings(inline=_b64(_MASTER_KEY_A), default_file=tmp_path / "k")

    rendered = repr(keyring) + repr(settings) + str(keyring)

    assert _b64(_MASTER_KEY_A) not in rendered
    assert _MASTER_KEY_A.hex() not in rendered
    assert repr(_MASTER_KEY_A) not in rendered


def test_el_llavero_rechaza_claves_de_longitud_incorrecta() -> None:
    with pytest.raises(ConfigurationError):
        Keyring(1, {1: bytes(16)})


def test_el_llavero_no_deja_modificar_sus_claves_desde_fuera() -> None:
    source = {1: _MASTER_KEY_A}
    keyring = Keyring(1, source)

    source[2] = _MASTER_KEY_B

    assert keyring.versions == frozenset({1})


# --- Los ajustes -----------------------------------------------------------------------------


def test_los_ajustes_tratan_la_cadena_vacia_como_ausente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`docker-compose.yml` pasa `${VAR:-}`: "sin configurar" llega como `""`."""
    monkeypatch.setenv(SECRET_KEY_FILE_ENV, "")
    monkeypatch.setenv(SECRET_KEY_ENV, "")

    settings = load_keyring_settings()

    assert settings.secret_key_file is None
    assert settings.inline_secret_key is None


def test_los_ajustes_leen_ambas_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SECRET_KEY_FILE_ENV, "/run/secrets/melora_key")
    monkeypatch.setenv(SECRET_KEY_ENV, _b64(_MASTER_KEY_A))

    settings = load_keyring_settings()

    assert settings.secret_key_file == Path("/run/secrets/melora_key")
    assert settings.inline_secret_key == _b64(_MASTER_KEY_A)


def test_la_ruta_por_defecto_esta_fuera_de_data() -> None:
    """Lo que un backup ingenuo de `/data` recoge no puede incluir la clave."""
    default = Path(DEFAULT_SECRET_KEY_FILE)

    assert "data" not in default.parts


def test_si_no_se_pueden_leer_las_versiones_en_uso_no_se_genera_nada(
    tmp_path: Path,
) -> None:
    """El caso peligroso, ahora imposible de representar por descuido.

    `load_keyring` recibe una **función**, no un conjunto ya calculado. La
    versión anterior tomaba `frozenset[int]` y documentaba la obligación de no
    pasar el vacío cuando la base no respondiera, porque vacío significa
    "seguro generar". Bastaba un `consultar() if base_ok else frozenset()` para
    convertir una base caída en una clave nueva generada en silencio -- y un
    servidor que arranca con una clave que no descifra nada es peor que uno que
    no arranca.

    Con una función, una consulta que falla **lanza**, y la excepción llega
    hasta el arranque. Aquí se comprueba además lo que más importa: **no se
    escribe nada** en disco.
    """
    ruta = tmp_path / "nunca" / "secret.key"

    def consulta_que_falla() -> frozenset[int]:
        raise DatabaseUnavailableError("la base no responde")

    with pytest.raises(DatabaseUnavailableError):
        load_keyring(
            KeyringSettings(secret_key_file=ruta, inline_secret_key=None),
            read_versions_in_use=consulta_que_falla,
        )

    assert not ruta.exists()
    assert not ruta.parent.exists(), "no puede haber creado ni el directorio"
