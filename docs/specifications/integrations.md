# External Integrations

## Downtify

Status: reference repository expected at the Melora repository root.

Before implementation:

- identify exact path/version/commit;
- inspect license;
- document capabilities and dependencies;
- identify clean seams for adaptation;
- avoid importing Downtify internals directly into the Flutter client.

Preferred boundary: MeloraServer owns production integration logic and exposes Melora-specific APIs to MeloraClient.

## Spotify

Confirmed use case:

- add/import playlist by Spotify URL;
- search behavior inspired by or adapted from Downtify where applicable.

Discovery must determine whether Downtify relies on official Spotify APIs, public endpoints, credentials, scraping, metadata fallbacks or another approach. Do not assume.

## YouTube Music

Confirmed intent: use the mechanisms discovered in Downtify for server-side song acquisition.

The acquisition subsystem must be isolated behind an adapter/interface so providers can be replaced later. Do not place provider-specific code throughout the core domain.

## Last.fm

Confirmed intent:

- each user links their own Last.fm account;
- Last.fm contributes personalization signals for mixes, playlists and recommendations.

Important: verify the current official Last.fm authentication specification before implementation. Treat the product phrase “OAuth de Last.fm” as intent to link accounts securely, not as proof that the protocol is OAuth 2.0.

The design should decide which data is fetched, stored, refreshed and retained, and whether Melora should scrobble playback back to Last.fm.
