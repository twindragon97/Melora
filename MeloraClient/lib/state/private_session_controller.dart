/// Sesión privada (M8 §2.5, D-170, D-172, D-173).
///
/// Estado **solo en memoria** y por dispositivo: no toca disco, almacenamiento
/// seguro ni red. Un proceso nuevo arranca sin sesión privada (D-172) porque
/// nada se persiste.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Duración de una sesión privada desde que se activa (D-170).
const Duration privateSessionDuration = Duration(hours: 6);

/// Reloj inyectable. Las pruebas lo sustituyen para no esperar 6 h.
final Provider<DateTime Function()> privateSessionClockProvider =
    Provider<DateTime Function()>((Ref ref) => DateTime.now);

class PrivateSessionState {
  const PrivateSessionState({this.endsAt});

  /// Instante en que se apaga; `null` si nunca se activó o se desactivó.
  /// Que haya valor **no** significa que siga activa: ver
  /// [PrivateSessionController.isActive].
  final DateTime? endsAt;

  @override
  String toString() => 'PrivateSessionState()';
}

class PrivateSessionController extends Notifier<PrivateSessionState> {
  Timer? _refreshTimer;

  @override
  PrivateSessionState build() {
    ref.onDispose(() => _refreshTimer?.cancel());
    return const PrivateSessionState();
  }

  /// Lectura síncrona para quien necesite decidir (C3). Se evalúa contra el
  /// reloj en cada llamada: el temporizador de abajo solo refresca la
  /// interfaz y en un proceso suspendido puede llegar tarde.
  bool get isActive {
    final DateTime? endsAt = state.endsAt;
    return endsAt != null &&
        ref.read(privateSessionClockProvider)().isBefore(endsAt);
  }

  /// Activa la sesión; si ya estaba activa, reinicia las 6 h.
  void activate() {
    final DateTime endsAt = ref
        .read(privateSessionClockProvider)()
        .add(privateSessionDuration);
    state = PrivateSessionState(endsAt: endsAt);
    _refreshTimer?.cancel();
    _refreshTimer = Timer(privateSessionDuration, _expire);
  }

  void deactivate() {
    _refreshTimer?.cancel();
    _refreshTimer = null;
    state = const PrivateSessionState();
  }

  void _expire() {
    _refreshTimer = null;
    state = const PrivateSessionState();
  }
}

final NotifierProvider<PrivateSessionController, PrivateSessionState>
privateSessionControllerProvider =
    NotifierProvider<PrivateSessionController, PrivateSessionState>(
      PrivateSessionController.new,
    );
