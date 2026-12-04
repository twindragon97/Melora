# Melora patch

Origin: `audio_service_win` 0.1.0 from pub.dev
(repo https://github.com/HemantKArya/audio_service_win, MIT, see `LICENSE`).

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

Why: a `MediaPlayer` creates a hidden top-level window
(`MediaPlayer SMTC window - {...}`). Flutter's
`WindowsLifecycleManager::IsLastWindowOfProcess` counts top-level windows of
the process; with two it does not ask Dart on close, so `onExitRequested` never
runs, the player is never released and the process sometimes crashes on exit
(`Callback invoked after it has been deleted`). Measured: 0/16 closes reached
`onExitRequested` with the extra window, 16/16 without it.

The view is attached to the top-level window only after `RegisterPlugins`, so
the root is resolved lazily; if the view has no parent yet, creation is skipped
and retried on the next call (not marked unavailable).

Do not update this package without redoing the patch.
