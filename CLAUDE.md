# Melora — Claude Code Project Guide

Melora is a self-hosted, multi-user music platform inspired by Spotify. The project is split into:

- `MeloraClient/` — Flutter client. One app, with deliberately different mobile and desktop UI shells.
- `MeloraServer/` — self-hosted backend/API.
- `downtify/` (or equivalent Downtify clone in the repository root) — reference implementation/source of reusable ideas for Spotify playlist import, search, and YouTube Music acquisition. Treat as an external reference until license and architecture are inspected.
- `Melora UI-UX Design/` — source-of-truth UI prototypes. Important files:
  - `Melora App.dc.html` — mobile design.
  - `Melora App Desktop.dc.html` — desktop design.

## NON-NEGOTIABLE FIRST STEP

Do not begin implementation when opening this repository for the first time.

First run the Discovery Gate described in `docs/specifications/discovery-checklist.md`:

1. Inspect the repository tree.
2. Inspect the Downtify clone and identify reusable capabilities, dependencies, licenses, assumptions and coupling.
3. Inspect both UI HTML prototypes completely.
4. Build a feature/capability inventory of everything the client visually implies it can do.
5. Classify each item as: `clear`, `ambiguous`, `missing backend contract`, `future`, or `unsupported/unknown`.
6. Produce a list of product questions and technical ambiguities.
7. Ask the user those questions.
8. STOP. Do not write application code until the user answers or explicitly authorizes assumptions.

The first deliverable is analysis, not code.

## Current implementation order

After the Discovery Gate is approved:

1. **Client prop/mock app** — Flutter UI and navigation only. No real backend or feature logic.
2. Search/browse domain based on inspected Downtify capabilities.
3. Server foundation: multi-user auth, access/refresh token lifecycle, persistence and API contracts.
4. Shared global track pool/catalog with strict separation of per-user data.
5. Spotify playlist URL import/search integration, reusing/adapting Downtify only where license and architecture permit.
6. Last.fm account linking/authentication and recommendation/mix inputs.
7. Download/acquisition pipeline based on inspected Downtify mechanisms, with deduplication and job management.
8. Playback/library synchronization and remaining features discovered from the UI inventory.
9. Hardening, tests, observability, migration/deployment and security review.

See `docs/roadmap.md` for gates.

## Architectural invariants

- Multi-user from the beginning.
- A downloaded track/audio asset is globally shared/deduplicated where identity proves it is the same canonical track.
- User-private state is never shared: likes, follows, history, playlists, recommendations, Last.fm credentials/session material and preferences are scoped to a user.
- Shared catalog metadata must not accidentally expose private ownership/activity.
- Authentication uses short-lived access tokens + refresh-token rotation/revocation. Exact implementation is decided in an ADR before backend coding.
- Never store plaintext passwords, refresh tokens, API secrets or third-party session secrets.
- Last.fm authentication must be implemented according to the current official Last.fm protocol. Do **not** assume it is OAuth 2.0 merely because the product requirement says “OAuth”; verify and document the actual flow before implementation.
- Downtify is a reference, not an architectural dependency by default. Prefer extracting concepts/adapters over tightly coupling Melora to its internals.
- Verify Downtify's license before copying code.
- UI HTML is a visual/product source of truth, not production code to embed blindly.
- Flutter must remain one app/codebase while supporting distinctly designed mobile and desktop experiences.

## Context discipline

Keep this file short. Load detail only when relevant:

- Product: `docs/specifications/product.md`
- Discovery: `docs/specifications/discovery-checklist.md`
- Client phase 1: `docs/specifications/client-phase-1.md`
- Server: `docs/specifications/server.md`
- Integrations: `docs/specifications/integrations.md`
- Architecture: `docs/architecture/overview.md`
- Roadmap: `docs/roadmap.md`
- Context strategy: `docs/context-strategy.md`

Use subagents for broad repository/UI inspection so raw exploration does not pollute the main context. Return concise evidence-backed summaries with paths/symbols.

## Engineering workflow

For non-trivial work:

`discover -> clarify -> plan -> implement -> test -> review -> security -> document`

Architecture-changing decisions require an ADR in `docs/decisions/`.

Never use an autonomous loop such as Ralph Wiggum for product discovery, architecture selection, ambiguous UX interpretation, credential flows, or destructive operations. It may only be used later for bounded tasks with objective exit criteria and iteration limits.
## Model routing

Melora has a mandatory model policy in `.claude/rules/model-policy.md`:
- planning, architecture, discovery, audit and review agents -> Claude Opus 5.5
- agents that write or modify code/tests -> Claude Sonnet 5.5
- mixed planning+coding agents should be split into separate roles

Do not override all subagents globally with `CLAUDE_CODE_SUBAGENT_MODEL`.


## Agent system

Use `.claude/agents/` and `docs/architecture/agent-system.md`. Planning/research/review agents use Opus 5.5; agents that write code/tests use Sonnet 5.5. Route work through `melora-orchestrator` for multi-step tasks. Do not rediscover information already captured in canonical discovery/spec/ADR artifacts.
