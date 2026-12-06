"""Registro de métricas Prometheus del `api` y el middleware ASGI que cuenta las peticiones HTTP.

Las etiquetas son de cardinalidad acotada a propósito: plantilla de ruta, método HTTP conocido y
clase de estado. Nunca usuario, pista, artista, IP ni la ruta concreta de la petición.

El módulo no importa el framework web: el middleware lee sólo el `scope` ASGI.
"""

from __future__ import annotations

import time
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, start_http_server

from melora.acquisition.models import JobState

#: Etiqueta de las peticiones que ninguna ruta reclamó (404 y similares).
UNMATCHED_ROUTE = "<unmatched>"
#: Método de una petición con un verbo fuera de la lista: evita que un cliente infle la cardinalidad.
OTHER_METHOD = "OTHER"

_KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})

#: Hasta 10 s cubre las respuestas normales; lo que tarda más cae en `+Inf`.
_DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


class ApiMetrics:
    """Registro propio y las métricas HTTP del `api`.

    Registro propio y no el global: la exposición contiene sólo lo que Melora declara, y las
    pruebas no se contaminan entre sí.
    """

    def __init__(self, *, version: str) -> None:
        self.registry = CollectorRegistry()
        Gauge(
            "melora_build_info",
            "Versión del servidor en ejecución (valor siempre 1).",
            ["version"],
            registry=self.registry,
        ).labels(version=version).set(1)
        self.http_requests = Counter(
            "melora_http_requests",
            "Peticiones HTTP atendidas, por plantilla de ruta, método y clase de estado.",
            ["route", "method", "status_class"],
            registry=self.registry,
        )
        self.http_request_duration = Histogram(
            "melora_http_request_duration_seconds",
            "Segundos hasta que la respuesta empieza (cabeceras enviadas), por plantilla de ruta y método.",
            ["route", "method"],
            buckets=_DURATION_BUCKETS,
            registry=self.registry,
        )
        self.download_jobs = Gauge(
            "melora_download_jobs",
            "Jobs de descarga por estado (todos los estados, también los que están a 0).",
            ["state"],
            registry=self.registry,
        )
        for state in JobState:
            self.download_jobs.labels(state=state.value).set(0)
        self.backup_last_success_timestamp = Gauge(
            "melora_backup_last_success_timestamp_seconds",
            "Instante (epoch UTC) de la última copia de seguridad buena; 0 si no hay ninguna.",
            registry=self.registry,
        )
        self.sse_connections = Gauge(
            "melora_sse_connections",
            "Streams de eventos (SSE) abiertos en este proceso.",
            registry=self.registry,
        )
        self.db_pool_in_use = Gauge(
            "melora_db_pool_in_use",
            "Conexiones del pool de la base de datos del api en uso.",
            registry=self.registry,
        )
        self.refresh_success_timestamp = Gauge(
            "melora_metrics_refresh_success_timestamp_seconds",
            "Instante (epoch UTC) del último refresco en el que ninguna lectura falló; 0 si nunca.",
            registry=self.registry,
        )


class MetricsHttpServer:
    """La exposición Prometheus abierta en su propio puerto, con su hilo."""

    def __init__(self, server: Any, thread: Any) -> None:
        self._server = server
        self._thread = thread

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=_STOP_JOIN_SECONDS)


_STOP_JOIN_SECONDS = 5.0


def start_metrics_server(metrics: ApiMetrics, *, host: str, port: int) -> MetricsHttpServer:
    """Abre la exposición de `metrics` en `host:port`. `OSError` si el puerto no se puede abrir.

    Es el único socket que abre este módulo y sólo lo llama el arranque cuando hay puerto
    configurado; el puerto público de la API nunca sirve `/metrics`.
    """
    server, thread = start_http_server(port, addr=host, registry=metrics.registry)
    return MetricsHttpServer(server, thread)


class MetricsMiddleware:
    """Cuenta cada petición HTTP y mide el tiempo hasta el inicio de su respuesta.

    La medida se toma en `http.response.start` y no al final del cuerpo: un stream de eventos
    (SSE) dura horas y metería una observación enorme en el histograma por cada conexión
    normal, y una descarga de audio mediría el ancho de banda del cliente. La petición se
    cuenta en ese mismo instante, así que un stream se contabiliza al abrirse. Si la app
    falla antes de responder, se cuenta como `5xx`. Una petición cancelada antes de responder
    (`CancelledError`, que no es una `Exception`) no se cuenta.
    """

    def __init__(self, app: Any, metrics: ApiMetrics) -> None:
        self.app = app
        self._metrics = metrics

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started_at = time.perf_counter()
        method = scope["method"] if scope["method"] in _KNOWN_METHODS else OTHER_METHOD
        recorded = False

        def record(status_code: int) -> None:
            nonlocal recorded
            recorded = True
            # `route` lo rellena el enrutador sobre este mismo `scope` al resolver la petición.
            route = getattr(scope.get("route"), "path", None) or UNMATCHED_ROUTE
            self._metrics.http_requests.labels(
                route=route, method=method, status_class=f"{status_code // 100}xx"
            ).inc()
            self._metrics.http_request_duration.labels(route=route, method=method).observe(
                time.perf_counter() - started_at
            )

        async def send_and_record(message: Any) -> None:
            if message["type"] == "http.response.start" and not recorded:
                record(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_and_record)
        except Exception:
            if not recorded:
                record(500)
            raise
