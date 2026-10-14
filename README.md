# Melora

Melora is a self-hosted, multi-user Spotify-like music platform.

The repository is intentionally discovery-first: the first Claude Code session must inspect the cloned Downtify reference project and both Melora UI/UX HTML prototypes, build a complete capability inventory, surface ambiguities, and ask the user for decisions before writing application code.

## Main folders

- `MeloraClient/` — Flutter application.
- `MeloraServer/` — self-hosted backend.
- `Melora UI-UX Design/` — expected design prototypes supplied by the project owner.
- Downtify clone — expected at repository root; actual folder name is discovered during Phase 0.
- `.claude/` — Claude Code agents, rules, commands and hooks.
- `docs/` — product, discovery, architecture, ADRs and roadmap.

## First Claude Code action

Run the project discovery command:

```text
/discover-melora
```

The command is designed to stop after producing documentation and questions. It must not start implementation.

## Development sequence

1. Discovery and clarification.
2. Flutter prop/mock client + navigation.
3. Search foundation.
4. Server/authentication.
5. Shared catalog/private libraries.
6. Spotify playlist import.
7. Last.fm personalization.
8. Acquisition/download pipeline.
9. Playback and remaining approved features.
10. Production hardening.

See `docs/roadmap.md`.

## Claude model routing

Melora routes planning/review agents to Claude Opus 5.5 (`claude-opus-5-5`) and implementation/testing agents to Claude Sonnet 5.5 (`claude-sonnet-5-5`). See `.claude/rules/model-policy.md`. The main Claude Code session is the orchestrator and stays on Opus 5.5 (owner's decision, 2026-10-10) — the earlier `opusplan` guidance was superseded by rule 5 of that file.

