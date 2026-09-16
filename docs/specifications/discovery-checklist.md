# Discovery Gate — MUST RUN BEFORE CODING

## Goal

Turn the existing designs and Downtify reference repository into a verified product inventory. This gate exists to prevent Claude from inventing behavior that is not actually specified.

## Required inspection

### 1. Repository map

Locate and report:

- Downtify clone (actual folder name/path).
- `Melora UI-UX Design/Melora App.dc.html`.
- `Melora UI-UX Design/Melora App Desktop.dc.html`.
- current contents of `MeloraClient/` and `MeloraServer/`.
- any assets/fonts/icons/images/scripts referenced by the HTML prototypes.

Do not ingest entire large repositories into the main context. Delegate broad scans to subagents and return concise path/symbol-based reports.

### 2. Downtify capability audit

Identify with file/symbol evidence:

- language/framework/runtime;
- license and reuse constraints;
- Spotify playlist URL handling;
- Spotify search implementation;
- search providers and API/auth assumptions;
- YouTube Music lookup/acquisition pipeline;
- track matching logic;
- metadata normalization;
- download queue/concurrency/retry behavior;
- file naming/storage model;
- deduplication behavior;
- configuration/secrets model;
- libraries/CLI/API boundaries that can be adapted;
- pieces that are tightly coupled to Downtify and should not be reused directly.

Output a reuse matrix:

| Capability | Evidence | Reuse directly | Adapt | Reimplement | Reason/Risk |
|---|---|---|---|---|---|

### 3. UI capability audit

Inspect both HTML prototypes fully, including interactions/scripts if present.

Build a screen inventory and an interaction inventory. For every visible control or implied behavior record:

- platform: mobile / desktop / both;
- screen/route;
- component/control;
- expected user action;
- expected result;
- data needed;
- backend capability needed later;
- state: clear / ambiguous / future / unknown;
- evidence: HTML id/class/text/path/section.

Examples of things to detect rather than assume:

- home feed;
- search;
- artist pages;
- album pages;
- playlist pages;
- liked songs;
- player/queue;
- profile/settings;
- Last.fm linking;
- Spotify import;
- download indicators;
- desktop sidebars/mini-player;
- mobile bottom navigation;
- context menus;
- sorting/filtering;
- create/edit playlist;
- follow artist;
- recommendations/mixes.

### 4. Cross-platform parity matrix

Create `docs/discovery/client-capability-matrix.md` with:

| Capability | Mobile | Desktop | Same behavior? | Visual divergence | Clarification needed |
|---|---|---|---|---|---|

Different layouts are expected; do not force mobile UI to be a responsive clone of desktop or vice versa.

### 5. Open questions

Create `docs/discovery/open-questions.md` grouped by:

- product behavior;
- mobile UX;
- desktop UX;
- backend/API;
- authentication;
- Spotify/Downtify;
- Last.fm;
- downloads/media;
- data ownership/privacy;
- deployment/self-hosting.

Questions must be concrete and decision-oriented. Avoid asking things that can be established from repository evidence.

### 6. Stop condition

After producing the discovery artifacts:

1. summarize the findings for the user;
2. present blocking questions first;
3. present optional/non-blocking decisions second;
4. STOP.

Do not create Flutter widgets, backend code, database schemas or production integrations until the user answers or explicitly says to proceed with stated assumptions.
