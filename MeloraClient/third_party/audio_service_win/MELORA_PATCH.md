# Melora patch

Origin: `audio_service_win` 0.1.0 from pub.dev
(repo https://github.com/HemantKArya/audio_service_win, MIT, see `LICENSE`).

Change: in `windows/audio_service_win_plugin.cpp`, the destructor no longer
calls `channel_->SetMethodCallHandler(nullptr)`. Plugin destructors run from
`FlutterWindowsEngine::Stop()`, after the engine detached from the messenger
(`messenger_->SetEngine(nullptr)`), so that call dereferenced a null engine and
the process exited with 0xC000041D on close. The registrar's messenger and its
handler map are destroyed right after the plugins, so not unregistering is safe.

Do not update this package without redoing the patch.
