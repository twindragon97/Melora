# ADR-0050: Métricas en formato Prometheus en un puerto aparte

- Status: Accepted (2026-12-04, D-435)
- Date: 2026-12-04
- Relacionado: D-433.6, fase 9 del roadmap.

## Context
D-433.6 mete la observabilidad (métricas) en M26. Hoy sólo hay `/healthz` y registros. `worker` no tiene servidor
HTTP. Las métricas no deben exponer actividad privada (invariante del proyecto: el catálogo compartido no revela
quién escucha o descarga qué).

## Options considered
1. Formato Prometheus en `/metrics` del puerto público, protegido con un token.
2. Formato Prometheus en un **puerto aparte**, apagado por defecto.
3. OpenTelemetry con un colector.

## Decision
- Opción 2: `MELORA_METRICS_PORT` (vacío = apagado). El compose no lo publica; quien lo quiera lo publica en su red.
- Dependencia `prometheus_client` (Apache-2.0) en `api`.
- Métricas mínimas: información de versión, peticiones HTTP por **plantilla** de ruta, método y clase de estado,
  histograma de duración, conexiones SSE abiertas, jobs de descarga por estado, antigüedad del último latido del
  worker, marca de tiempo de la última copia correcta, conexiones del pool en uso. Las del worker se leen de la base al
  raspar.
- **Prohibido** etiquetar por usuario, pista, artista, IP o ruta concreta (una prueba recorre las etiquetas).

## Rationale
La opción 1 mezcla una superficie de operación con la pública y obliga a gestionar otro secreto. La 3 añade un
servicio que un self-hosted doméstico no necesita. El formato Prometheus lo leen Prometheus, Grafana Agent y la
mayoría de paneles de NAS.

## Consequences
### Positive
- Sin coste ni superficie nueva si no se activa. Sin datos privados en las etiquetas.
### Negative / trade-offs
- Una dependencia más. Un `api` con varios procesos necesitaría el modo multiproceso de `prometheus_client` (hoy no).
- Las métricas del worker dependen de que la base responda.

## Validation / revisit trigger
Varios procesos `api`, o necesidad de trazas distribuidas.
