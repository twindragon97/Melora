# /discover-melora

Ejecuta únicamente Phase 0. No programes.

1. `melora-orchestrator` divide Discovery.
2. Ejecuta en paralelo cuando sea seguro:
   - `product-discovery` para ambos HTML.
   - `downtify-auditor` para Downtify.
3. Consolidar solo sus artefactos compactos; no copiar raw HTML/código al contexto padre.
4. Generar como mínimo:
   - `docs/discovery/ui-map.md`
   - `docs/discovery/feature-matrix.md`
   - `docs/discovery/mobile-desktop-differences.md`
   - `docs/discovery/open-questions.md`
   - `docs/discovery/downtify-map.md`
   - `docs/discovery/downtify-reuse-matrix.md`
5. Presentar al usuario todas las dudas bloqueantes agrupadas y STOP.

No activar arquitectura, Flutter, servidor, Ralph ni integraciones reales hasta que el usuario resuelva Discovery Gate.
