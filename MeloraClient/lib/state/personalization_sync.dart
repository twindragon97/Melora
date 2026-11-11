/// Relectura de mixes y recomendaciones por tiempo real (M23b C7,
/// `m23b-generation.md` §9 «Tiempo real», DM-23 y DM-24).
///
/// - `personalization.invalidated` con `scope: mixes`: se invalidan la lista,
///   las recomendaciones y los detalles de **esos** mixes, al momento.
/// - con `scope: all` (o un alcance que este cliente no conoce): lo mismo para
///   todos los detalles, tras un retardo aleatorio de hasta
///   [personalizationMaxJitter], para que tras reconectar el servidor no relean
///   todos los clientes a la vez.
/// - `personalization.status_changed`: lista y recomendaciones, al momento.
/// - `hello` (el stream se abre o se reabre, DM-24): pudo perderse un aviso,
///   así que se relee todo con el mismo retardo.
///
/// Sólo se invalidan proveedores. La cola ya tiene las pistas del mix que suena,
/// así que releer un mix abierto no toca el reproductor.
library;

import 'dart:async';
import 'dart:math';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/realtime_events.dart';
import 'mixes_providers.dart';
import 'realtime_channel_controller.dart';
import 'session_controller.dart';
import 'session_ending.dart';

/// Tope del retardo aleatorio antes de releer tras `scope: all` o `hello`.
const Duration personalizationMaxJitter = Duration(seconds: 2);

/// Cuánto esperar esta vez; inyectable para que las pruebas lo fijen.
final Provider<Duration Function()> personalizationJitterProvider =
    Provider<Duration Function()>((Ref ref) {
      final Random random = Random();
      return () => Duration(
        milliseconds: random.nextInt(
          personalizationMaxJitter.inMilliseconds + 1,
        ),
      );
    });

typedef PersonalizationScheduler =
    void Function(Duration delay, void Function() onElapsed);

void realPersonalizationScheduler(Duration delay, void Function() onElapsed) {
  Timer(delay, onElapsed);
}

final Provider<PersonalizationScheduler> personalizationSchedulerProvider =
    Provider<PersonalizationScheduler>(
      (Ref ref) => realPersonalizationScheduler,
    );

final NotifierProvider<PersonalizationSync, void> personalizationSyncProvider =
    NotifierProvider<PersonalizationSync, void>(PersonalizationSync.new);

class PersonalizationSync extends Notifier<void> {
  StreamSubscription<RealtimeEvent>? _subscription;

  /// Sube en cada `build`: un retardo de la sesión anterior no debe releer
  /// con los datos de la siguiente.
  int _epoch = 0;

  @override
  void build() {
    _epoch++;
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
    switch (event) {
      case PersonalizationInvalidatedEvent(:final scope, :final mixIds):
        if (scope == PersonalizationScope.mixes) {
          _invalidateMixes(mixIds);
        } else {
          _invalidateAllAfterJitter();
        }
      case PersonalizationStatusChangedEvent():
        _invalidateMixes(const <String>[]);
      case RealtimeHello():
        _invalidateAllAfterJitter();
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
      case AccountStatusChangedEvent():
      case AccountPermissionsChangedEvent():
      case SessionRevokedEvent():
      case ReauthorizeRequiredEvent():
      case StreamClosingEvent():
        break;
    }
  }

  void _invalidateMixes(List<String> mixIds) {
    ref.invalidate(mixesProvider);
    ref.invalidate(homeRecommendationsProvider);
    for (final String mixId in mixIds) {
      ref.invalidate(mixDetailProvider(mixId));
    }
  }

  void _invalidateAllAfterJitter() {
    final int epoch = _epoch;
    ref.read(personalizationSchedulerProvider)(
      ref.read(personalizationJitterProvider)(),
      () {
        if (!ref.mounted || epoch != _epoch) {
          return;
        }
        _invalidateMixes(const <String>[]);
        ref.invalidate(mixDetailProvider);
      },
    );
  }
}
