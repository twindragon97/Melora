"""Los ajustes del resolvedor leídos del entorno (invariante 5).

Dos cosas se fijan aquí, y las dos vienen de fallos que ya ocurrieron:

- **El vacío cuenta como ausente.** `docker-compose.yml` pasa toda variable que
  declara, así que una sin configurar llega como `""`. Tratarla como un valor
  presente dejó la API del owner en bucle de reinicio en M6.
- **Un ajuste incoherente se rechaza al leerlo**, no al usarlo. Una banda Media
  por encima de la Alta no es un número raro: es una configuración en la que
  ningún candidato puede caer en Media, y descubrirlo resolviendo pistas es
  mucho peor que descubrirlo al arrancar.
"""

from __future__ import annotations

import pytest

from melora.platform.config import (
    MATCHING_DURATION_EXACT_SECONDS_ENV,
    MATCHING_DURATION_SAME_TAG_SECONDS_ENV,
    MATCHING_RUNNER_UP_MARGIN_ENV,
    MATCHING_SCORE_WEIGHTS_ENV,
    MATCHING_BAND_HIGH_MIN_ENV,
    MATCHING_BAND_MEDIUM_MIN_ENV,
    MATCHING_BASELINE_MODE_ENV,
    MATCHING_DURATION_TOLERATED_SECONDS_ENV,
    MATCHING_KEEP_CANDIDATES_ENV,
    MATCHING_VERIFY_ALBUM_RESCUE_ENV,
    load_matching_settings,
)
from melora.matching.settings import MatchingSettings
from melora.platform.errors import ConfigurationError

_ALL = (
    MATCHING_SCORE_WEIGHTS_ENV,
    MATCHING_DURATION_EXACT_SECONDS_ENV,
    MATCHING_DURATION_SAME_TAG_SECONDS_ENV,
    MATCHING_RUNNER_UP_MARGIN_ENV,
    MATCHING_DURATION_TOLERATED_SECONDS_ENV,
    MATCHING_BAND_HIGH_MIN_ENV,
    MATCHING_BAND_MEDIUM_MIN_ENV,
    MATCHING_KEEP_CANDIDATES_ENV,
    MATCHING_BASELINE_MODE_ENV,
    MATCHING_VERIFY_ALBUM_RESCUE_ENV,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sin heredar el entorno de la máquina.

    Una prueba que dependa del `.env` del owner pasa en su portátil y falla en
    cualquier otro sitio -- ya ocurrió en M6 con `is_development`.
    """
    for name in _ALL:
        monkeypatch.delenv(name, raising=False)


def test_sin_nada_configurado_manda_el_codigo() -> None:
    defaults = MatchingSettings()

    cargado = load_matching_settings()

    assert cargado.bands.high_min == defaults.bands.high_min
    assert cargado.duration.tolerated_s == defaults.duration.tolerated_s
    assert cargado.baseline_mode is defaults.baseline_mode
    assert cargado.verify_album_rescue is defaults.verify_album_rescue


@pytest.mark.parametrize("name", _ALL)
def test_una_variable_vacia_cuenta_como_ausente(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La trampa de M6: compose pasa `${VAR:-}`, así que «sin configurar» es `""`.

    Se comprueba **una por una** y no solo en conjunto: basta que a una se le
    olvide para que el servidor no arranque, y el fallo aparecería como un
    bucle de reinicio sin explicación.
    """
    monkeypatch.setenv(name, "")

    assert load_matching_settings() == MatchingSettings()


def test_los_umbrales_se_pueden_mover_sin_tocar_codigo() -> None:
    """Invariante 5. Son hipótesis sin datos: tienen que poder ajustarse."""
    import os

    os.environ[MATCHING_BAND_HIGH_MIN_ENV] = "91"
    os.environ[MATCHING_DURATION_TOLERATED_SECONDS_ENV] = "25"
    try:
        cargado = load_matching_settings()
    finally:
        del os.environ[MATCHING_BAND_HIGH_MIN_ENV]
        del os.environ[MATCHING_DURATION_TOLERATED_SECONDS_ENV]

    assert cargado.bands.high_min == 91
    assert cargado.duration.tolerated_s == 25


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [("true", True), ("1", True), ("yes", True), ("false", False), ("0", False)],
)
def test_los_interruptores_de_marcha_atras_se_leen(
    valor: str, esperado: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-60: sin marcha atrás, el día que haya corpus no habría con qué comparar."""
    monkeypatch.setenv(MATCHING_BASELINE_MODE_ENV, valor)

    assert load_matching_settings().baseline_mode is esperado


def test_un_interruptor_mal_escrito_se_rechaza_en_vez_de_contar_como_falso(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`MELORA_MATCHING_BASELINE_MODE=yes!` no es `false`, es un error.

    Tragárselo como «falso» significaría que alguien que cree haber activado el
    modo baseline está midiendo el otro, y comparando dos cosas que son la
    misma sin saberlo.
    """
    monkeypatch.setenv(MATCHING_BASELINE_MODE_ENV, "quizas")

    with pytest.raises(ConfigurationError, match="true o false"):
        load_matching_settings()


def test_una_banda_media_por_encima_de_la_alta_se_rechaza_al_arrancar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No es un número raro: es una configuración en la que ningún candidato
    puede caer en banda Media. Descubrirlo resolviendo pistas sería mucho peor
    que descubrirlo aquí.
    """
    monkeypatch.setenv(MATCHING_BAND_HIGH_MIN_ENV, "60")
    monkeypatch.setenv(MATCHING_BAND_MEDIUM_MIN_ENV, "70")

    with pytest.raises(ConfigurationError, match="menor que"):
        load_matching_settings()


def test_una_banda_media_igual_a_la_alta_tampoco_vale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Con los dos cortes iguales la banda Media queda vacia y todo lo que no es
    Alta cae a Baja. Nadie configura eso a proposito.
    """
    monkeypatch.setenv(MATCHING_BAND_HIGH_MIN_ENV, "70")
    monkeypatch.setenv(MATCHING_BAND_MEDIUM_MIN_ENV, "70")

    with pytest.raises(ConfigurationError, match="menor que"):
        load_matching_settings()


def test_el_corte_de_banda_alta_tiene_un_suelo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hallazgo M11-8 de la auditoria de seguridad.

    Con el corte de banda Alta en cero, **cualquier** candidato con score 0
    seria banda Alta y se asociaria solo: una variable de entorno apagaba la
    invariante 2. Y la pool de audio es global (D-03), asi que una asociacion
    automatica equivocada no estropea una biblioteca, estropea la de todos.
    """
    monkeypatch.setenv(MATCHING_BAND_HIGH_MIN_ENV, "0")

    with pytest.raises(ConfigurationError):
        load_matching_settings()


def test_un_valor_que_no_es_un_numero_se_rechaza_con_contexto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(MATCHING_BAND_HIGH_MIN_ENV, "ochenta")

    with pytest.raises(ConfigurationError):
        load_matching_settings()


# --- Los pesos del score (CR-4) ---------------------------------------------


def test_los_pesos_del_score_se_pueden_mover_sin_tocar_codigo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**CR-4**: la invariante 5 los lista y no lo eran.

    Calibrarlos cuando llegue el corpus habría exigido editar código y
    reconstruir la imagen, que es justo lo que §15.4 -- «barrer los umbrales
    offline» -- necesita no hacer.
    """
    monkeypatch.setenv(MATCHING_SCORE_WEIGHTS_ENV, '{"artists_full": 30}')

    cargado = load_matching_settings()

    assert cargado.weights.artists_full == 30
    assert cargado.weights.title_core_exact == 30, "los demas se quedan como estaban"


def test_un_peso_mal_escrito_se_rechaza_en_vez_de_ignorarse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Una errata en el nombre de un peso es silenciosa de la peor manera.

    El resolvedor seguiría puntuando con el valor por defecto y quien lo
    configuró creería estar midiendo otra cosa -- y en una calibración eso
    arruina el experimento sin que nada lo delate.
    """
    monkeypatch.setenv(MATCHING_SCORE_WEIGHTS_ENV, '{"artist_full": 30}')

    with pytest.raises(ConfigurationError, match="no existen"):
        load_matching_settings()


@pytest.mark.parametrize(
    "valor",
    ['{"artists_full": "mucho"}', '{"artists_full": true}', "[1, 2]", "no es json"],
)
def test_unos_pesos_mal_formados_se_rechazan(
    valor: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MATCHING_SCORE_WEIGHTS_ENV, valor)

    with pytest.raises(ConfigurationError):
        load_matching_settings()


def test_los_umbrales_que_faltaban_tambien_llegan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§13.1 nombra expresamente «su excepción», y no era configurable."""
    monkeypatch.setenv(MATCHING_DURATION_EXACT_SECONDS_ENV, "5")
    monkeypatch.setenv(MATCHING_DURATION_SAME_TAG_SECONDS_ENV, "90")
    monkeypatch.setenv(MATCHING_RUNNER_UP_MARGIN_ENV, "8")

    cargado = load_matching_settings()

    assert cargado.duration.exact_s == 5
    assert cargado.duration.same_version_tag_s == 90
    assert cargado.runner_up_margin == 8

