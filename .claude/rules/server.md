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
