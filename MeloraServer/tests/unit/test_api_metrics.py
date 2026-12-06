"""Métricas HTTP del `api`: exposición, plantilla de ruta, streams y etiquetas permitidas."""

from __future__ import annotations

import asyncio
import socket
import urllib.request
from collections.abc import AsyncIterator
import httpx
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families

from melora.interfaces.http.app import create_app
from melora.observability.metrics import (
    OTHER_METHOD,
    UNMATCHED_ROUTE,
    ApiMetrics,
    MetricsMiddleware,
    start_metrics_server,
)

#: Etiquetas que una métrica puede llevar. Ampliarla es una decisión de cardinalidad, no un trámite:
#: nada de usuario, pista, artista, IP ni ruta concreta.
ALLOWED_LABELS = frozenset({"version", "route", "method", "status_class", "le", "state"})


def _build_app(metrics: ApiMetrics) -> FastAPI:
    app = FastAPI()

    @app.get("/api/v1/tracks/{track_id}")
    async def get_track(track_id: str) -> dict[str, str]:
        return {"id": track_id}

    @app.get("/api/v1/boom")
    async def boom() -> None:
        raise RuntimeError("fallo inesperado")

    @app.get("/api/v1/events")
    async def events() -> StreamingResponse:
        async def body() -> AsyncIterator[bytes]:
            yield b"data: uno\n\n"
            await asyncio.sleep(0.2)
            yield b"data: dos\n\n"

        return StreamingResponse(body(), media_type="text/event-stream")

    app.add_middleware(MetricsMiddleware, metrics=metrics)
    return app


def _get(app: FastAPI, path: str, method: str = "GET") -> httpx.Response:
    async def call() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path)

    return asyncio.run(call())


def _samples(metrics: ApiMetrics) -> dict[str, list[tuple[dict[str, str], float]]]:
    by_name: dict[str, list[tuple[dict[str, str], float]]] = {}
    for family in text_string_to_metric_families(generate_latest(metrics.registry).decode()):
        for sample in family.samples:
            by_name.setdefault(sample.name, []).append((sample.labels, sample.value))
    return by_name


def _count(metrics: ApiMetrics, **labels: str) -> float:
    return sum(
        value
        for sample_labels, value in _samples(metrics).get("melora_http_requests_total", [])
        if all(sample_labels.get(key) == wanted for key, wanted in labels.items())
    )


def test_la_exposicion_se_parsea_y_trae_la_version() -> None:
    metrics = ApiMetrics(version="9.8.7")

    families = {f.name: f for f in text_string_to_metric_families(generate_latest(metrics.registry).decode())}

    assert "melora_build_info" in families
    (sample,) = families["melora_build_info"].samples
    assert sample.labels == {"version": "9.8.7"}
    assert sample.value == 1.0


def test_una_ruta_con_parametro_se_cuenta_por_su_plantilla() -> None:
    metrics = ApiMetrics(version="t")
    app = _build_app(metrics)

    _get(app, "/api/v1/tracks/abc")
    _get(app, "/api/v1/tracks/xyz")

    assert _count(metrics, route="/api/v1/tracks/{track_id}", method="GET", status_class="2xx") == 2
    routes = {labels["route"] for labels, _ in _samples(metrics)["melora_http_requests_total"]}
    assert routes == {"/api/v1/tracks/{track_id}"}


def test_las_rutas_sin_coincidencia_van_con_una_etiqueta_fija() -> None:
    metrics = ApiMetrics(version="t")
    app = _build_app(metrics)

    _get(app, "/no/existe/1")
    _get(app, "/no/existe/2")

    assert _count(metrics, route=UNMATCHED_ROUTE, status_class="4xx") == 2


def test_un_verbo_raro_se_agrupa_en_other() -> None:
    metrics = ApiMetrics(version="t")
    app = _build_app(metrics)

    _get(app, "/api/v1/tracks/1", method="PROPFIND")

    assert _count(metrics, method=OTHER_METHOD) == 1


def test_un_error_no_controlado_se_cuenta_como_5xx_y_se_propaga() -> None:
    metrics = ApiMetrics(version="t")
    app = _build_app(metrics)

    response = _get(app, "/api/v1/boom")

    assert response.status_code == 500
    assert _count(metrics, route="/api/v1/boom", status_class="5xx") == 1


def test_un_stream_se_cuenta_al_abrirse_y_llega_entero() -> None:
    metrics = ApiMetrics(version="t")
    app = _build_app(metrics)

    response = _get(app, "/api/v1/events")

    assert response.text == "data: uno\n\ndata: dos\n\n"
    assert _count(metrics, route="/api/v1/events", status_class="2xx") == 1
    sums = [
        value
        for labels, value in _samples(metrics)["melora_http_request_duration_seconds_sum"]
        if labels["route"] == "/api/v1/events"
    ]
    # Mide hasta las cabeceras: el cuerpo tardó 0,2 s y no cuenta.
    assert len(sums) == 1 and sums[0] < 0.15


def test_el_histograma_lleva_solo_ruta_y_metodo() -> None:
    metrics = ApiMetrics(version="t")
    _get(_build_app(metrics), "/api/v1/tracks/1")

    for labels, _ in _samples(metrics)["melora_http_request_duration_seconds_count"]:
        assert set(labels) == {"route", "method"}


def test_ninguna_metrica_registrada_lleva_una_etiqueta_fuera_de_la_lista() -> None:
    metrics = ApiMetrics(version="t")
    app = _build_app(metrics)
    for path in ("/api/v1/tracks/1", "/api/v1/boom", "/api/v1/events", "/nada"):
        _get(app, path)

    used = {label for family in metrics.registry.collect() for sample in family.samples for label in sample.labels}

    assert used, "la exposición no tiene ninguna etiqueta: la prueba no mide nada"
    assert used - ALLOWED_LABELS == set()
    declared = {name for collector in metrics.registry._names_to_collectors.values() for name in collector._labelnames}
    assert declared - ALLOWED_LABELS == set()


def test_el_servidor_de_metricas_sirve_la_exposicion_en_su_puerto() -> None:
    metrics = ApiMetrics(version="1.2.3")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    server = start_metrics_server(metrics, host="127.0.0.1", port=port)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as reply:
            body = reply.read().decode()
    finally:
        server.stop()

    assert 'melora_build_info{version="1.2.3"} 1.0' in body


def test_la_app_real_etiqueta_con_la_plantilla_y_su_puerto_publico_no_expone_metricas() -> None:
    metrics = ApiMetrics(version="t")
    app = create_app(metrics=metrics)

    _get(app, "/api/v1/tracks/abc/resolution", method="POST")
    _get(app, "/api/v1/tracks/xyz/resolution", method="POST")
    exposition = _get(app, "/metrics")

    routes = {labels["route"] for labels, _ in _samples(metrics)["melora_http_requests_total"]}
    assert "/api/v1/tracks/{track_id}/resolution" in routes
    assert not any("abc" in route or "xyz" in route for route in routes)
    assert _count(metrics, route="/api/v1/tracks/{track_id}/resolution", method="POST") == 2
    assert "melora_build_info" not in exposition.text
    assert not exposition.headers.get("content-type", "").startswith("text/plain")
