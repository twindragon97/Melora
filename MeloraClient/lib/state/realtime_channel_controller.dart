/// Dueño del [RealtimeChannel] (M19 C1): lo ata a la sesión y al ciclo de vida.
///
/// - **Usuario.** Observa `user?.id`; un cambio reconstruye este notifier y
///   `ref.onDispose` cierra el canal del usuario anterior. Sin usuario no hay
///   canal. También se invalida al cerrar sesión (`session_controller.dart`).
/// - **Ciclo de vida.** Mismo criterio que el sondeo de descargas
///   (`shouldPausePolling`): en móvil se cierra en segundo plano y se reabre al
///   volver; en escritorio solo se cierra con la ventana oculta.
///
/// El estado de este provider es el estado de la conexión; los eventos se
/// consumen con [events]. Un consumidor debe observar el provider (para
/// reengancharse al cambiar de usuario) y suscribirse de nuevo a [events].
library;

import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/layout_resolver.dart';
import '../data/api/auth_repository.dart' show sessionDioProvider;
import '../data/api/realtime_channel.dart';
import '../data/api/realtime_events.dart';
import 'polling_lifecycle.dart';
import 'session_controller.dart';

/// Inyectable para que las pruebas gobiernen los temporizadores del canal.
final Provider<RealtimeScheduler> realtimeSchedulerProvider =
    Provider<RealtimeScheduler>((Ref ref) => realRealtimeScheduler);

final NotifierProvider<RealtimeChannelController, RealtimeConnectionState>
realtimeChannelControllerProvider =
    NotifierProvider<RealtimeChannelController, RealtimeConnectionState>(
      RealtimeChannelController.new,
    );

class _LifecycleObserver with WidgetsBindingObserver {
  _LifecycleObserver(this._onChange);

  final void Function(AppLifecycleState state) _onChange;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _onChange(state);
}

class RealtimeChannelController extends Notifier<RealtimeConnectionState> {
  RealtimeChannel? _channel;
  StreamSubscription<RealtimeConnectionState>? _stateSubscription;
  _LifecycleObserver? _observer;

  /// Eventos del canal del usuario actual; vacío si no hay sesión.
  Stream<RealtimeEvent> get events =>
      _channel?.events ?? const Stream<RealtimeEvent>.empty();

  @override
  RealtimeConnectionState build() {
    // Lo primero: lo que se registre tras un `return` temprano no se desharía.
    ref.onDispose(() {
      final _LifecycleObserver? observer = _observer;
      if (observer != null) {
        WidgetsBinding.instance.removeObserver(observer);
        _observer = null;
      }
      unawaited(_stateSubscription?.cancel());
      _stateSubscription = null;
      _channel?.close();
      _channel = null;
    });

    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    if (userId == null) {
      return const RealtimeStopped();
    }

    final RealtimeChannel channel = RealtimeChannel(
      dio: ref.read(sessionDioProvider),
      baseUrl: () => ref.read(sessionControllerProvider).server?.url,
      refreshTokens: () =>
          ref.read(sessionControllerProvider.notifier).refreshAccessToken(),
      scheduler: ref.read(realtimeSchedulerProvider),
    );
    _channel = channel;
    _stateSubscription = channel.stateChanges.listen((
      RealtimeConnectionState next,
    ) {
      if (ref.mounted) {
        state = next;
      }
    });

    final _LifecycleObserver observer = _LifecycleObserver(onLifecycleChanged);
    _observer = observer;
    WidgetsBinding.instance.addObserver(observer);
    final bool startsPaused = shouldPausePolling(
      WidgetsBinding.instance.lifecycleState ?? AppLifecycleState.resumed,
      ref.read(meloraShellProvider),
    );
    if (!startsPaused) {
      // No se escribe `state` durante `build`.
      scheduleMicrotask(() {
        if (ref.mounted && identical(_channel, channel)) {
          channel.start();
        }
      });
    }
    return channel.state;
  }

  /// Público para las pruebas; en producción lo llama el observador.
  void onLifecycleChanged(AppLifecycleState lifecycle) {
    final RealtimeChannel? channel = _channel;
    if (channel == null) {
      return;
    }
    applyPollingLifecycle(
      lifecycle,
      ref.read(meloraShellProvider),
      pause: channel.pause,
      resume: channel.start,
    );
  }
}
