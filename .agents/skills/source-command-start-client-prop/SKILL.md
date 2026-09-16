---
name: "source-command-start-client-prop"
description: "Migrated source command `start-client-prop`"
---

# source-command-start-client-prop

Use this skill when the user asks to run the migrated source command `start-client-prop`.

## Command Template

# /start-client-prop

Start Melora Phase 1 only after the user has approved Phase 0 discovery.

Before editing:

1. Read the discovery client capability matrix and resolved questions.
2. Read `docs/specifications/client-phase-1.md`.
3. Inspect both source HTML designs as needed; do not rely only on memory/summaries for pixel/layout details.
4. Propose the Flutter screen/route/component plan.
5. Confirm there are no unresolved blocking UX questions.

Then create or update the Flutter project under `MeloraClient/`.

No real server calls, authentication, Spotify, Last.fm, Downtify, downloads or streaming in this phase.
