# MeloraServer — Initial Requirements

Implementation technology is intentionally undecided until Discovery and an architecture ADR are approved.

## Core responsibilities

- account/authentication lifecycle;
- multi-user authorization and isolation;
- user profile/preferences;
- shared canonical music catalog;
- shared media asset pool and deduplication;
- private user library state;
- playlists;
- likes/follows/history;
- external-account links;
- Spotify playlist import orchestration;
- search orchestration;
- Last.fm integration;
- recommendation/mix generation inputs and persistence;
- download/acquisition jobs;
- media serving/streaming;
- admin/maintenance capabilities if later approved.

## Authentication baseline

Required product semantics:

- short-lived access token;
- refresh token;
- refresh rotation;
- server-side revocation capability;
- logout/revoke-current-session;
- logout/revoke-all-sessions should be considered;
- password hashing using a modern password KDF;
- no plaintext token/secret storage.

Before coding, write an ADR defining exact token formats, storage of refresh-token hashes/families, expiry, replay handling and CSRF/cookie vs bearer behavior for supported clients.

## Data isolation invariant

Every user-owned table/entity must be explicitly scoped to a user (directly or through an ownership chain) and authorization must be enforced server-side.

Shared catalog/media entities must not expose which user caused an asset to be acquired.

## Shared track pool

Do not equate title+artist strings with identity.

The design must establish a canonical identity strategy using available provider IDs/fingerprints/metadata and must account for:

- multiple releases of the same recording;
- remasters/live versions;
- explicit/clean variants;
- different durations;
- differing source quality/codecs.

Only deduplicate when identity confidence is sufficient.

## Download jobs

Acquisition should eventually be asynchronous and idempotent:

`requested -> resolving -> queued -> downloading -> validating -> available | failed`

Concurrent requests for the same target should converge on one active acquisition job where safe.
