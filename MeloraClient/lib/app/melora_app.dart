/// Widget raíz de Melora: una única app Flutter, con el `ThemeData` y el
/// router que correspondan al shell resuelto por [LayoutResolver].
library;

import 'dart:ui' show AppExitResponse;

import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../features/shell/mobile_toast_host.dart';
import '../playback/media_session/media_session_providers.dart';
import '../state/artwork_realtime_sync.dart';
import '../state/import_sync.dart';
import '../state/lastfm_sync.dart';
import '../state/account_events_sync.dart';
import '../state/personalization_sync.dart';
import '../domain/session.dart';
import '../state/real_audio_playback_provider.dart';
import '../state/session_controller.dart';
import '../ui/artwork_shimmer.dart';
import '../state/preferences_controller.dart';
import '../ui/locale_scope.dart';
import '../ui/reduced_motion.dart';
import '../ui/theme_scope.dart';
import 'layout_resolver.dart';
import 'routing/desktop_router.dart';
import 'routing/mobile_router.dart';
import 'routing/routes.dart';
import 'theme/app_palette.dart';
import 'theme/melora_shell.dart';
import 'theme/melora_theme.dart';

/// Construye el `GoRouter` una sola vez por shell. Depende únicamente de
/// [meloraShellProvider], así que no se reconstruye (y no se pierde el
/// estado de navegación) mientras la plataforma resuelta no cambie, algo
/// que en producción nunca ocurre en caliente.
final Provider<GoRouter> _routerProvider = Provider<GoRouter>((Ref ref) {
  final MeloraShell shell = ref.watch(meloraShellProvider);
  return shell == MeloraShell.mobile
      ? buildMobileRouter()
      : buildDesktopRouter();
});

class MeloraApp extends ConsumerStatefulWidget {
  const MeloraApp({super.key});

  @override
  ConsumerState<MeloraApp> createState() => _MeloraAppState();
}

class _MeloraAppState extends ConsumerState<MeloraApp> {
  late final AppLifecycleListener _lifecycleListener;

  @override
  void initState() {
    super.initState();
    // M18 (D-119) no cablea pausa/stop todavía, así que cerrar la ventana es
    // la única forma que tiene el usuario de parar el audio. Sin este
    // enganche, cerrar mientras suena destruye el motor nativo (libmpv en
    // Windows, ExoPlayer en Android) sin pasar por `RealAudioPlayback`, y un
    // callback nativo que llega después revienta el proceso. `onExitRequested`
    // puede esperar esta liberación antes de que la ventana se cierre de
    // verdad -- a diferencia del estado `detached` de `AppLifecycleState`,
    // que llega después de que el motor nativo ya se destruyó.
    _lifecycleListener = AppLifecycleListener(
      onExitRequested: () async {
        // ADR-0047 §9.2: la sesión del sistema se vacía ANTES de liberar el
        // motor; el plugin de Windows no desmonta su lado nativo al parar el
        // servicio, y un comando del sistema que llegase con el motor ya
        // destruido tocaría un reproductor muerto.
        ref.read(mediaSessionHandlerProvider).tearDown();
        ref.read(mediaSessionBridgeProvider).reset();
        await ref.read(realAudioPlaybackProvider).dispose();
        return AppExitResponse.exit;
      },
    );
  }

  @override
  void dispose() {
    _lifecycleListener.dispose();
    super.dispose();
  }

  /// `go` reemplaza las páginas, pero las hojas y diálogos (rutas sin página)
  /// seguirían encima del login: se cierran antes.
  void _goToLogin(GoRouter router) {
    router.routerDelegate.navigatorKey.currentState?.popUntil(
      (Route<dynamic> route) => route.settings is Page<dynamic>,
    );
    router.go(Routes.login);
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final GoRouter router = ref.watch(_routerProvider);
    // Lo observa la raíz: mientras haya sesión escucha `artwork.changed` y relee
    // las carátulas pendientes al abrir el canal (m27-artwork §3.6, C7).
    ref.watch(artworkRealtimeSyncProvider);
    // M20 C5: importaciones en segundo plano (avisos, recuperación al arrancar).
    ref.read(importNavigationProvider).go = router.go;
    // M29 CF-16 (m4-sessions R-C5): si la sesión muere con la app abierta (otro
    // aparato la cerró, el refresh falló) hay que ir al login desde donde
    // esté el usuario. Solo `authenticated -> authRequired`: `signOut` y
    // `revokeAllSessions` ya navegan al mismo sitio (ir dos veces no duplica
    // pantalla), `changeServer` va a `disconnected`, y ni el arranque ni un
    // `signIn` fallido sobre `authRequired` cuentan como pérdida de sesión.
    ref.listen<ConnectionPhase>(
      sessionControllerProvider.select((SessionState s) => s.phase),
      (ConnectionPhase? previous, ConnectionPhase next) {
        if (previous == ConnectionPhase.authenticated &&
            next == ConnectionPhase.authRequired) {
          _goToLogin(router);
        }
      },
    );
    // `select` constante: lo mantiene vivo sin reconstruir la app en cada aviso.
    ref.watch(importSyncProvider.select((ImportSyncState _) => 0));
    // M21 C4: refresco del vínculo de Last.fm por tiempo real.
    ref.watch(lastFmSyncProvider);
    // M23b C7: relectura de mixes y recomendaciones por tiempo real.
    ref.watch(personalizationSyncProvider);
    // M24a-2 C3: permisos, desactivación y revocación por tiempo real.
    ref.watch(accountEventsSyncProvider);
    // M31: controles de reproducción del sistema (ADR-0047).
    ref.watch(mediaSessionBridgeProvider);

    final AppThemeMode themeMode = ref.watch(themeModeProvider);
    final bool isMobile = shell == MeloraShell.mobile;
    return MaterialApp.router(
      debugShowCheckedModeBanner: false,
      theme: isMobile
          ? MeloraTheme.mobile(palette: AppPalette.light)
          : MeloraTheme.desktop(palette: AppPalette.light),
      darkTheme: isMobile ? MeloraTheme.mobile() : MeloraTheme.desktop(),
      themeMode: switch (themeMode) {
        AppThemeMode.dark => ThemeMode.dark,
        AppThemeMode.light => ThemeMode.light,
        AppThemeMode.system => ThemeMode.system,
      },
      // `null` sigue al idioma del sistema (D-408.4); si el usuario fuerza uno,
      // se resuelve ese.
      locale: switch (ref.watch(languageProvider)) {
        AppLanguage.system => null,
        AppLanguage.english => const Locale('en'),
        AppLanguage.spanish => const Locale('es'),
      },
      supportedLocales: supportedAppLocales,
      localizationsDelegates: GlobalMaterialLocalizations.delegates,
      routerConfig: router,
      // El toast móvil vive por encima del `Navigator`: las rutas fuera del
      // shell (editor de playlist, reproductor, cola) lo taparían si lo
      // pintara `MobileShell`. En escritorio lo sigue pintando `DesktopShell`.
      // Un solo reloj de brillo para todas las listas (C6).
      builder: (BuildContext context, Widget? navigator) => LocaleScope(
        child: ThemeScope(
          child: ReducedMotionScope(
            child: ShimmerScope(
              child: isMobile
                  ? MobileToastHost(child: navigator!)
                  : navigator!,
            ),
          ),
        ),
      ),
    );
  }
}
