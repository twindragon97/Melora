---
paths:
  - "MeloraServer/**"
---

# MeloraServer rules

- Multi-user isolation is mandatory and enforced server-side.
- Shared media/catalog must not leak per-user activity/ownership.
- Access/refresh credentials and third-party secrets must be handled as secrets; never log them.
- Acquisition/import operations should be idempotent.
- Provider-specific Spotify/Last.fm/YouTube Music logic belongs behind adapters/boundaries.
- No copying from Downtify until its license and relevant code are verified.
- A piece that adds a migration runs the **full** integration battery, not only its own files. A new table that references `app_user` must be added to the `TRUNCATE` in `tests/integration/test_owner_bootstrap.py`, which fails on purpose when it is missing (2026-10-14: `recent_search`, 0019, broke 7 tests that the piece never ran).
