# Repository map — Discovery Gate, Packet A

Fecha: 2026-09-11 · Alcance: sección 1 de `docs/specifications/discovery-checklist.md`.
Leyenda: **O** = observado en el repositorio · **I** = inferido · **?** = desconocido.
Notación de evidencia: `M:Lx` = `Melora App.dc.html`, `D:Lx` = `Melora App Desktop.dc.html`, `TR:Lx` = `TrackRow.dc.html`, `SJ:Lx` = `support.js`.

## 1. Raíz del repositorio

| Ruta | Contenido | Nota |
|---|---|---|
| `CLAUDE.md`, `.claude/` | Guía del proyecto, reglas y agentes | O |
| `docs/` | `specifications/` (product, discovery-checklist, client-phase-1, server, integrations), `architecture/` (overview, agent-system), `decisions/0000-adr-template.md`, `roadmap.md`, `context-strategy.md`. Antes de este paquete, `docs/discovery/` solo tenía `.gitkeep` | O |
| `MeloraClient/` | Solo `README.md`: "Do not scaffold/implement until Phase 0 Discovery has been completed and approved" | O. No hay proyecto Flutter todavía |
| `MeloraServer/` | Solo `README.md`: "Do not choose or scaffold the backend stack until Discovery and the relevant architecture ADR are approved" | O. No hay código de servidor |
| `scripts/` | Solo `context-baseline.md` (lista de pasos para medir contexto/tokens; no es un script ejecutable) | O |
| `downtify/` | Ver `downtify-map.md` | Fuera del alcance de este paquete |
| `Melora UI-UX Design/` | Prototipos de UI y assets (ver §2) | O |

## 2. `Melora UI-UX Design/`

| Archivo | Tamaño / líneas | Rol | ¿Lo referencia otro archivo? | Cobertura de lectura |
|---|---|---|---|---|
| `Melora App.dc.html` | ~137 KB / 1512 líneas | Prototipo móvil. Plantilla `<x-dc>` en L9-878; lógica (`class Component extends DCLogic`) en L879-1510 | — | 100 % (L1-1512) |
| `Melora App Desktop.dc.html` | ~111 KB / 1230 líneas | Prototipo desktop. Plantilla en L9-836; lógica en L837-1228 | — | 100 % (L1-1230) |
| `TrackRow.dc.html` | 62 líneas | Componente de fila de pista | Solo el móvil, mediante `<dc-import name="TrackRow">` (8 usos: M:L177, 268, 278, 312, 361, 453, 677, 805). El desktop no lo importa | 100 % |
| `support.js` | ~69 KB / 1910 líneas | **Runtime genérico del prototipo, no lógica de la app.** SJ:L1 "GENERATED from dc-runtime/src/*.ts — do not edit". Parsea `<x-dc>`, `sc-if`, `sc-for` y `dc-import`, y expone la clase base `DCLogic` (SJ:L1896-1898). Carga React, ReactDOM y Babel desde un CDN (SJ:L1143-1148). No menciona melora, lastfm, spotify, download ni playlist | Los tres `.dc.html` lo cargan con `<script src="./support.js">` (L6) | SJ:L1-120, L1130-1159, L1896-1910 más búsquedas dirigidas. Suficiente para clasificarlo; no hay nada que inventariar como interacción de la app |
| `assets/melora-logo.png` | — | Logo de la app | M:L44 (splash), M:L60 (server), D:L64 (sidebar) | Visual |
| `uploads/Logo.png` | — | Isotipo sin texto: una "M" con forma de nota y onda, en degradado azul→violeta→rosa | **No referenciado** | Visual |
| `uploads/ChatGPT Image 24 ago 2026, 16_38_26.png` | — | Brand board: logotipo, variantes del icono de la app (oscuro, claro y monocromo), paleta (azul, violeta, rosa, rosa claro, negro), tagline principal "Your music, your way." y alternativas ("Your sound. Your server.", …) | **No referenciado** | Visual |
| `.thumbnail` | — | ? Contenido no inspeccionado. I: miniatura de vista previa del editor de prototipos | No referenciado | No leído |

## 3. Referencias externas de los prototipos

| Referencia | Dónde | Nota |
|---|---|---|
| Google Fonts, Plus Jakarta Sans 400/500/600/700/800 | M:L11-13, D:L11-13 | Es la única tipografía. I: el cliente Flutter necesitará incluirla o sustituirla |
| unpkg: `react@18.3.1`, `react-dom@18.3.1`, `@babel/standalone@7.29.0` (con SRI) | SJ:L1143-1148 | Solo es el runtime del prototipo. **No son dependencias de Melora** |
| Iconos | — | O: no hay fuente, set de iconos ni SVG. Todos los iconos son glifos Unicode (‹ › ✕ ⤨ ⤓ ♥ ♡ ≡ ⌄ ⏮ ⏭ ⟳ ↺ ◎ ☺ ▤ ⇄ ✎ ☖ ◐ ◔ ⊘ ⚙ 🔇 🔊) o formas CSS (los iconos de navegación son cuadrados o círculos con borde, M:L712, D:L71). Falta decidir el set de iconos → UI-Q17 |
| Artwork | M:L880-889, D:L838-847 (objeto `G`) | O: ninguna imagen de portada. Todas las carátulas son un degradado con iniciales. Falta decidir la fuente real de las portadas → UI-Q57 |
| `https://music.melora.io` | M:L68 y otros | Es solo texto de ejemplo, no un recurso que se cargue |

## 4. Observaciones transversales

- O: el formato `.dc.html` y `support.js` pertenecen al editor de prototipos. Ninguno de los dos hace llamadas de red de la app: los datos simulados están en el propio archivo (`CAT`: M:L890-901, D:L848-859).
- O: ambos prototipos tienen i18n EN/ES (`STR`: M:L902-1033, D:L860-915), y además hay textos en línea con la forma `s.lang === 'es' ? … : …`.
- I: no hay que portar HTML ni runtime a Flutter. La fuente de verdad visual son las plantillas; la de comportamiento, los inventarios `ui-map.md` y `feature-matrix.md`.
