/// El cliente reacciona a los eventos de cuenta (M24a-2 C3, ADR-0039 §7).
///
/// - `account.permissions_changed`, o un cierre `session_invalid` con la sesión
///   todavía viva: se relee `/me/bootstrap` y los menús se reconstruyen solos.
/// - `account.status_changed` con `disabled`: se descarta la sesión y se vuelve
///   a «Authentication required» con el texto de cuenta desactivada.
/// - `session.revoked` de la propia sesión: al login, con el motivo si existe;
///   de otra: se relee la lista de sesiones activas.
///
/// El evento es una optimización, no la verdad: el servidor cierra el canal
/// justo después y el cierre puede ganar la carrera. Lo que no llega lo cubre
/// la siguiente petición (`auth.session_revoked`, que cierra la sesión con el
/// texto genérico).
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/realtime_events.dart';
import '../ui/strings/app_strings.dart';
import 'realtime_channel_controller.dart';
import 'session_controller.dart';
import 'session_ending.dart';

final NotifierProvider<AccountEventsSync, void> accountEventsSyncProvider =
    NotifierProvider<AccountEventsSync, void>(AccountEventsSync.new);

class AccountEventsSync extends Notifier<void> {
  StreamSubscription<RealtimeEvent>? _subscription;

  @override
  void build() {
    ref.onDispose(() {
      unawaited(_subscription?.cancel());
      _subscription = null;
    });
    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    if (userId == null || ref.watch(sessionEndingProvider)) {
      return;
    }
    ref.read(realtimeChannelControllerProvider);
    _subscription = ref
        .read(realtimeChannelControllerProvider.notifier)
        .events
        .listen(_onEvent);
  }

  void _onEvent(RealtimeEvent event) {
    final SessionController session = ref.read(
      sessionControllerProvider.notifier,
    );
    switch (event) {
      case AccountPermissionsChangedEvent():
        unawaited(session.reloadPermissions());
      case ReauthorizeRequiredEvent(:final reason):
        // Con la sesión viva, `session_invalid` es lo que sigue a un cambio de
        // permisos. Si la sesión estaba muerta, el canal renueva el token, la
        // renovación falla y `onSessionEnded` ya ha vuelto al login; en ese
        // caso `reloadPermissions` no hace nada (sin tokens) o su `401` cierra
        // la sesión una sola vez.
        if (reason == ReauthorizeReason.sessionInvalid) {
          unawaited(session.reloadPermissions());
        }
      case AccountStatusChangedEvent(:final isDisabled):
        if (isDisabled && !session.isSigningOut) {
          unawaited(session.verifyThenEnd(AppStrings.loginAccountDisabled));
        }
      case SessionRevokedEvent(:final sessionId, :final reasonCode):
        if (session.isSigningOut) {
          break;
        }
        if (sessionId == session.currentSessionId) {
          unawaited(
            session.verifyThenEnd(
              AppStrings.loginMessageForRevocation(reasonCode),
            ),
          );
        } else {
          unawaited(session.refreshActiveSessions());
        }
      case RealtimeHello():
      case DownloadsSnapshotEvent():
      case DownloadsChangedEvent():
      case DownloadProgressEvent():
      case AdminDownloadsQueueChangedEvent():
      case AdminDownloadsAccountChangedEvent():
      case AdminDownloadProgressEvent():
      case ArtworkChangedEvent():
      case PlaylistImportChangedEvent():
      case AccountLinkChangedEvent():
      case LastFmScrobblingChangedEvent():
      case LovedSyncChangedEvent():
      case PersonalizationStatusChangedEvent():
      case PersonalizationInvalidatedEvent():
      case StreamClosingEvent():
        break;
    }
  }
}
