# Melora Product Specification — Working Baseline

## Product vision

Melora is a self-hosted Spotify-like music platform with a Flutter client and a separately deployable server. It should offer a polished personal music experience while sharing downloaded audio assets efficiently across users of the same server.

This document records confirmed requirements only. Anything inferred from UI prototypes or Downtify must be placed in the discovery report and confirmed before implementation.

## Confirmed requirements

### Repository layout

- `MeloraClient/`: Flutter application.
- `MeloraServer/`: backend/server.
- Downtify clone: present in repository root and inspected as a reference implementation.
- `Melora UI-UX Design/`: design source files.
  - `Melora App.dc.html`: mobile.
  - `Melora App Desktop.dc.html`: desktop.

### Client

- Flutter.
- One application/codebase.
- Two intentionally different presentation systems:
  - mobile;
  - desktop.
- The first implementation milestone is a **prop/mock application**:
  - screens;
  - layout;
  - reusable design system;
  - navigation;
  - mock/static data as needed for visual fidelity;
  - no real server calls;
  - no real downloads;
  - no production authentication;
  - no real recommendation/search logic.

### Server

- Self-hosted.
- Multi-user.
- Authentication with access tokens and refresh tokens.
- User-private data isolation.
- Global/shared track pool to avoid downloading the same track repeatedly.

### Shared vs private data

Shared globally where appropriate:

- canonical artists/albums/tracks;
- canonical external IDs;
- downloaded audio asset(s) for the same canonical recording/variant;
- technical media metadata needed to serve that asset.

Private per user:

- liked tracks;
- personal playlists and playlist ordering;
- follows;
- listening history;
- recommendation/mix state;
- Last.fm account association and authentication/session credentials;
- user settings/preferences;
- any user-specific import state unless explicitly designed otherwise.

A shared audio pool does not imply that users can see one another's libraries or activity.

### Spotify / Downtify-derived capabilities

Melora should investigate and, where technically/legal-license compatible, reuse or adapt Downtify concepts/functions for:

- importing a Spotify playlist via URL;
- music search;
- song acquisition/download using YouTube Music mechanisms present in Downtify.

No code should be copied before license inspection.

### Last.fm

Users should be able to link a Last.fm account. Last.fm data should become an input to features such as:

- mixes;
- generated playlists;
- recommendations;
- artist/track discovery;
- personalization where appropriate.

Implementation must verify Last.fm's current official authentication flow. The requirement may colloquially call it OAuth, but the implementation must use the protocol Last.fm actually supports.

## Not yet decided

The following are intentionally unresolved until discovery/clarification:

- backend language/framework;
- database engine;
- cache/queue technology;
- media storage layout;
- streaming protocol/range strategy;
- canonical track identity/deduplication algorithm;
- exact metadata provider responsibilities;
- Spotify credential/auth needs beyond URL import;
- Last.fm scrobbling requirements;
- offline downloads in client;
- transcoding strategy;
- multi-server/federation;
- admin UI;
- roles/permissions beyond ordinary user;
- invitation/registration model;
- password reset/email delivery;
- external access/reverse proxy assumptions.
