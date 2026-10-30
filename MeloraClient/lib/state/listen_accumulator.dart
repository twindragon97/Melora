/// Acumulador de escuchas (M8 C3, `m8-library.md` §2.3.1, ADR-0022).
///
/// Mide cuánto suena de verdad cada reproducción y, en el instante en que
/// alcanza el criterio de D-167, entrega **una** [CompletedListen] al sumidero
/// [listenSinkProvider], sin esperar a que termine la reproducción (D-174, como
/// Spotify). No sabe nada de red ni de disco: de eso se
/// encarga la cola de envío (`listen_outbox.dart`, C4).
///
/// Reglas:
/// - Solo cuentan las pistas reales (`track.assetId != null`); el mock de M0
///   no tiene `track_id` del servidor y nunca emite.
/// - Se suma el avance de posición entre dos estados consecutivos de la misma
///   reproducción, ambos en `playing`, solo si está entre 0 (excluido) y
///   2 x [playbackTickInterval]. Un salto mayor o negativo (seek) no suma; la
///   pausa tampoco, porque no hay avance.
/// - Si la sesión privada estuvo activa en cualquier momento de la
///   reproducción, queda marcada y nunca emite (D-170); la marca no se quita
///   al desactivarla. Activarla después de cualificar no retira una escucha
///   ya emitida (D-174).
/// - Una escucha en curso se descarta si cambia el usuario de la sesión (su
///   `user?.id`, como la cola de envío): nunca se emite con el de otro. Una
///   fase transitoria con el mismo usuario no la descarta.
///
/// Duración: [AudioEngine] no expone la duración del audio, así que se usa la
/// de `PlaybackSessionState.duration` (la del catálogo, `Track.duration`).
library;

import 'dart:async';
import 'dart:math';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/now_playing_repository.dart';
import '../domain/lastfm.dart';
import '../domain/playback_context.dart';
import '../domain/track.dart';
import 'lastfm_controller.dart';
import 'listen_outbox.dart';
import 'playback_controller.dart';
import 'private_session_controller.dart';
import 'session_controller.dart';

/// Una escucha cerrada: ya cumplió D-167 y no era privada.
class CompletedListen {
  const CompletedListen({
    required this.clientListenId,
    required this.trackId,
    required this.startedAt,
    required this.playedMs,
    required this.durationMs,
    required this.context,
  });

  final String clientListenId;
  final String trackId;

  /// Hora UTC del dispositivo en la primera muestra sonando de la reproducción.
  final DateTime startedAt;
  final int playedMs;
  final int durationMs;
  final PlaybackContext context;
}

/// Pista más larga que esto para poder contar (D-167).
const int listenMinimumTrackDurationMs = 30000;

/// Tope del tiempo exigido, aunque la pista sea larga (D-167).
const int listenMaximumRequiredPlayedMs = 240000;

typedef ListenSink = void Function(CompletedListen listen);

/// Sumidero por defecto: la cola de envío de C4.
final Provider<ListenSink> listenSinkProvider = Provider<ListenSink>(
  (Ref ref) => ref.read(listenOutboxProvider.notifier).enqueue,
);

typedef NowPlayingSink = void Function(String trackId);

/// Sumidero del aviso «Now Playing» (M22 C1): dispara y olvida. Lee la URL del
/// servidor en el momento de llamar; sin servidor no hace nada.
final Provider<NowPlayingSink> nowPlayingSinkProvider =
    Provider<NowPlayingSink>((Ref ref) {
      return (String trackId) {
        final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
        if (baseUrl == null) {
          return;
        }
        unawaited(
          ref
              .read(nowPlayingRepositoryProvider)
              .send(baseUrl: baseUrl, trackId: trackId),
        );
      };
    });

final Provider<DateTime Function()> listenClockProvider =
    Provider<DateTime Function()>(
      (Ref ref) =>
          () => DateTime.now().toUtc(),
    );

final Provider<String Function()> listenIdGeneratorProvider =
    Provider<String Function()>((Ref ref) => generateUuidV4);

/// UUIDv4 con `Random.secure()` (sin el paquete `uuid`).
String generateUuidV4() {
  final Random random = Random.secure();
  final List<int> bytes = List<int>.generate(16, (_) => random.nextInt(256));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  final String hex = bytes
      .map((int byte) => byte.toRadixString(16).padLeft(2, '0'))
      .join();
  return '${hex.substring(0, 8)}-${hex.substring(8, 12)}-'
      '${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}';
}

class _ListenInProgress {
  _ListenInProgress({
    required this.playbackId,
    required this.clientListenId,
    required this.trackId,
    required this.context,
    required this.isPrivate,
    required this.userId,
  });

  final int playbackId;
  final String clientListenId;
  final String trackId;
  final PlaybackContext context;

  /// Primera muestra en `playing`: una pausa antes de empezar no cuenta.
  DateTime? startedAt;

  /// Quien estaba dentro al empezar; `null` si no había sesión (no emite).
  final String? userId;
  bool isPrivate;
  bool isClosed = false;
  Duration played = Duration.zero;
}

class ListenAccumulator extends Notifier<void> {
  _ListenInProgress? _current;

  @override
  void build() {
    ref.listen(playbackControllerProvider, _onPlaybackChanged);
    ref.listen(privateSessionControllerProvider, (_, _) {
      _markPrivateIfActive();
    });
    // Al salir o cambiar de usuario `playbackId` vuelve a 0: sin descartar,
    // la primera reproducción del siguiente podría confundirse con la anterior.
    ref.listen(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      if (previous?.user?.id != next.user?.id) {
        _current = null;
      }
    });
  }

  void _markPrivateIfActive() {
    final _ListenInProgress? current = _current;
    if (current != null &&
        ref.read(privateSessionControllerProvider.notifier).isActive) {
      current.isPrivate = true;
    }
  }

  void _onPlaybackChanged(
    PlaybackSessionState? previous,
    PlaybackSessionState next,
  ) {
    if (next.currentTrackId == null) {
      _current = null;
      return;
    }
    if (_current?.playbackId != next.playbackId) {
      _startTracking(next);
      return;
    }
    final _ListenInProgress current = _current!;
    _markPrivateIfActive();
    _markStartedIfPlaying(current, next);
    if (current.isClosed) {
      return;
    }
    if (previous != null &&
        previous.playbackId == next.playbackId &&
        previous.playbackState == PlaybackState.playing &&
        next.playbackState == PlaybackState.playing) {
      final Duration advance = next.position - previous.position;
      if (advance > Duration.zero && advance <= playbackTickInterval * 2) {
        current.played += advance;
      }
    }
    _closeIfQualified(current, next);
  }

  void _startTracking(PlaybackSessionState next) {
    _current = null;
    if (next.track?.assetId == null) {
      return;
    }
    _current = _ListenInProgress(
      playbackId: next.playbackId,
      clientListenId: ref.read(listenIdGeneratorProvider)(),
      trackId: next.currentTrackId!,
      context: next.playbackContext,
      isPrivate: ref.read(privateSessionControllerProvider.notifier).isActive,
      userId: ref.read(sessionControllerProvider).user?.id,
    );
    _markStartedIfPlaying(_current!, next);
  }

  void _markStartedIfPlaying(
    _ListenInProgress current,
    PlaybackSessionState state,
  ) {
    if (current.startedAt == null &&
        state.playbackState == PlaybackState.playing) {
      current.startedAt = ref.read(listenClockProvider)();
      _announceNowPlaying(current);
    }
  }

  /// Una vez por reproducción: `startedAt` solo pasa de nulo a no nulo una vez.
  /// Síncrono, sin `await`: no hay ventana para que cambie el usuario.
  void _announceNowPlaying(_ListenInProgress current) {
    if (current.isPrivate ||
        current.userId == null ||
        current.userId != ref.read(sessionControllerProvider).user?.id ||
        ref.read(lastFmControllerProvider).linkState !=
            LastFmLinkState.linked) {
      return;
    }
    ref.read(nowPlayingSinkProvider)(current.trackId);
  }

  void _closeIfQualified(_ListenInProgress current, PlaybackSessionState next) {
    final int durationMs = next.duration.inMilliseconds;
    final int playedMs = current.played.inMilliseconds;
    final bool qualifies =
        durationMs > listenMinimumTrackDurationMs &&
        playedMs >= min(durationMs ~/ 2, listenMaximumRequiredPlayedMs);
    if (!qualifies) {
      return;
    }
    current.isClosed = true;
    _emit(current, durationMs: durationMs, playedMs: playedMs);
  }

  /// Emite la escucha si no es privada y sigue dentro quien la empezó.
  void _emit(
    _ListenInProgress current, {
    required int playedMs,
    required int durationMs,
  }) {
    if (current.isPrivate ||
        current.userId == null ||
        current.userId != ref.read(sessionControllerProvider).user?.id) {
      return;
    }
    ref.read(listenSinkProvider)(
      CompletedListen(
        clientListenId: current.clientListenId,
        trackId: current.trackId,
        startedAt: current.startedAt!,
        playedMs: playedMs,
        durationMs: durationMs,
        context: current.context,
      ),
    );
  }
}

final NotifierProvider<ListenAccumulator, void> listenAccumulatorProvider =
    NotifierProvider<ListenAccumulator, void>(ListenAccumulator.new);
