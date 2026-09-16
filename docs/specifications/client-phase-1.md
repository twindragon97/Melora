# Phase 1 — Flutter Prop/Mock Client

## Purpose

Reproduce the approved Melora client experience as a navigable Flutter application before wiring any production functionality.

## Entry gate

Phase 1 may begin only after the Discovery Gate has been reviewed by the user.

## Requirements

- One Flutter project under `MeloraClient/`.
- Shared domain/navigation concepts where practical.
- Distinct mobile and desktop shells/layout compositions based on their respective HTML source files.
- Preserve visual intent rather than mechanically translating HTML/CSS.
- Build a reusable Melora design system from the prototypes: typography, spacing, radii, surfaces, icons, interaction states and components.
- Route navigation must work.
- UI controls may manipulate local mock state only when needed to demonstrate navigation/visual states.
- Use deterministic fixtures/mocks so screenshots/tests remain stable.

## Explicitly out of scope for Phase 1

- real authentication;
- API client;
- Last.fm network calls;
- Spotify network calls;
- Downtify invocation;
- YouTube Music acquisition;
- background download engine;
- real playback/streaming;
- persistent user library;
- production database.

## Suggested architecture for the prop stage

Keep it deliberately lightweight. Do not prematurely build production infrastructure just because it will be needed later.

Suggested separation:

```text
lib/
  app/
    melora_app.dart
    routing/
    responsive/
  design_system/
  features/
    <feature>/
      presentation/
      mock/
  shared/
```

The final structure may change after inspecting the actual designs.

## Acceptance criteria

- All approved screens from the capability matrix exist.
- Navigation paths demonstrated by the designs work.
- Mobile closely follows `Melora App.dc.html`.
- Desktop closely follows `Melora App Desktop.dc.html`.
- No hidden real backend behavior is introduced.
- Flutter analyze/tests pass.
- A screen/route mapping document exists.
