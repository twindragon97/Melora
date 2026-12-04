# Melora patch

Origin: `audio_service_win` 0.1.0 from pub.dev
(https://pub.dev/packages/audio_service_win/versions/0.1.0,
repo https://github.com/HemantKArya/audio_service_win, MIT, see `LICENSE`).

Original package sha256 (as recorded in the lockfile), to repeat a `diff -r`
against a fresh download:
`8da189ff9d58c4ec86a73aa7a0b3e631fffbae9b58cd4ef3f4beb3aa957dfadc`

## Patch 1: do not unregister the channel handler in the destructor

Change: in `windows/audio_service_win_plugin.cpp`, the destructor no longer
calls `channel_->SetMethodCallHandler(nullptr)`. Plugin destructors run from
`FlutterWindowsEngine::Stop()`, after the engine detached from the messenger
(`messenger_->SetEngine(nullptr)`), so that call dereferenced a null engine and
the process exited with 0xC000041D on close. The registrar's messenger and its
handler map are destroyed right after the plugins, so not unregistering is safe.

## Patch 2: SMTC from the app window, not from a MediaPlayer

Change: `SmtcSession::EnsureCreated()` (`windows/smtc_session.cpp`) no longer
creates a `Windows::Media::Playback::MediaPlayer`. It gets the controls with
`ISystemMediaTransportControlsInterop::GetForWindow` on the root window of the
Flutter view (`GetAncestor(view, GA_ROOT)`). The plugin passes the view HWND
(`registrar->GetView()`) to `SmtcSession`. `player_` and its `Close()` are gone.

Header changes that go with it:

- The plugin constructor is no longer `explicit` and now takes an `HWND`.
- `smtc_session.h` loses the `player_` member and the include of
  `Windows.Media.Playback.h`.

Why: a `MediaPlayer` creates a hidden top-level window
(`MediaPlayer SMTC window - {...}`). Flutter's
`WindowsLifecycleManager::IsLastWindowOfProcess` counts top-level windows of
the process; with two it does not ask Dart on close, so `onExitRequested` never
runs, the player is never released and the process sometimes crashes on exit
(`Callback invoked after it has been deleted`). Measured: 0/16 closes reached
`onExitRequested` with the extra window, 16/16 without it.

The view is attached to the top-level window only after `RegisterPlugins`, so
the root is resolved lazily; if the view has no parent yet, creation is skipped
and retried on the next call (not marked unavailable). If there is no view at
all, the session is marked unavailable for good.

Notes:

- `registrar->GetView()` is marked DEPRECATED in the Flutter 3.41.7 wrapper
  (`plugin_registrar_windows.h:58`, which recommends `GetViewById`). If a future
  Flutter version removes it, change the call there.
- While the view is not yet attached to the window, `SetMetadata` and
  `SetPlayback` return "SMTC is not available on this system" even though the
  condition is transient. In practice it does not happen: the view is attached
  in `OnCreate`, before Dart makes any call.

## Patch 3: artwork re-encoded to PNG (`windows/smtc_session.cpp`)

The Windows media panel shows no thumbnail for WebP (measured with our own SMTC
read back through `GlobalSystemMediaTransportControlsSessionManager`: the same
image as PNG shows, as WebP does not, even with a `.webp` extension). Melora's
cached covers are extensionless WebP, so `LoadLocalArtwork` now decodes the file
with `BitmapDecoder`, re-encodes it as PNG into an `InMemoryRandomAccessStream`
and hands `RandomAccessStreamReference::CreateFromStream` to `ApplyArtwork`.
It runs on the thread-pool completion (MTA), where `.get()` is allowed. Failures
no longer vanish: they are written to `std::cerr` as
`audio_service_win: artwork could not be prepared ...`.

Do not update this package without redoing the patches.
