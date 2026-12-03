/// Puente App -> sistema (ADR-0047 §3-§6): observa el estado de reproducción y
/// escribe `mediaItem` y `playbackState` en el [MeloraAudioHandler].
///
/// Es una clase plana, sin Riverpod, para poder probarla alimentándola con
/// estados; el montaje en providers está en `media_session_providers.dart`.
library;

import 'package:audio_service/audio_service.dart' hide PlaybackState;
import 'package:audio_service/audio_service.dart' as audio show PlaybackState;

import '../../domain/track.dart' as domain;
import '../../state/playback_controller.dart';
import '../../ui/strings/app_strings.dart';
import 'melora_audio_handler.dart';

/// Diferencia máxima, en segundos, entre la posición recibida y la que el
/// sistema extrapola antes de considerarlo un salto y republicar (ADR-0047 §4,
/// umbral propio y ajustable).
const Duration mediaSessionJumpThreshold = Duration(seconds: 2);

/// Iconos del corazón del sistema; los recursos los añade la pieza de Android.
const String _likedIcon = 'drawable/ic_media_like_filled';
const String _notLikedIcon = 'drawable/ic_media_like_outline';

/// Devuelve la URI de un fichero local con la carátula de [track], o `null`.
/// Invariante (ADR-0047 §1): nunca una URL de red ni con ticket.
typedef MediaSessionArtworkResolver = Future<Uri?> Function(domain.Track track);

class MediaSessionBridge {
  MediaSessionBridge({
    required this.handler,
    required this.resolveArtwork,
    required this.artworkCacheRoot,
    required this.writeLike,
    DateTime Function()? now,
  }) : _now = now ?? DateTime.now;

  final MeloraAudioHandler handler;
  final MediaSessionArtworkResolver resolveArtwork;

  /// Directorio de la caché de carátulas, o `null` si no hay. Sólo se publica
  /// un fichero que cuelgue de él.
  final String? Function() artworkCacheRoot;

  /// Alterna Liked de [trackId]; `like == true` añade. El aviso de fallo lo da
  /// el propio `LibrarySavesController`, igual que con el corazón de la app.
  final void Function(String trackId, {required bool like}) writeLike;
  final DateTime Function() _now;

  String? _trackId;
  bool _canLike = false;
  bool _liked = false;
  bool? _lastPlaying;
  AudioProcessingState? _lastProcessing;
  bool? _lastLikeControl;
  Duration _lastPosition = Duration.zero;
  DateTime _lastPositionAt = DateTime.fromMillisecondsSinceEpoch(0);
  int _artworkRequest = 0;
  bool? _lastPublishedLiked;
  domain.Track? _itemTrack;
  Duration _itemDuration = Duration.zero;
  Uri? _artUri;

  /// Destino del corazón: alterna siguiendo el estado que ve el sistema.
  void toggleLike() {
    final String? trackId = _trackId;
    if (trackId == null || !_canLike) return;
    writeLike(trackId, like: !_liked);
  }

  /// Llamar en cada cambio del estado de reproducción, de los permisos o del
  /// corazón. Sólo publica lo que cambió.
  void update(
    PlaybackSessionState session, {
    required bool canLike,
    required bool liked,
  }) {
    final domain.Track? track = session.track;
    final String? trackId = session.currentTrackId;
    if (track == null || trackId == null) {
      _clear();
      return;
    }

    final bool trackChanged = trackId != _trackId;
    _trackId = trackId;
    _canLike = canLike && !track.isExternal;
    _liked = liked;

    final Duration duration = session.duration;
    if (trackChanged || duration != _itemDuration) {
      _itemTrack = track;
      _itemDuration = duration;
      if (trackChanged) _artUri = null;
      _publishItem();
    }
    if (trackChanged) _loadArtwork(track);

    final bool playing = session.playbackState == domain.PlaybackState.playing;
    final AudioProcessingState processing = _processingOf(
      session.playbackState,
    );
    final bool likeControl = _canLike;
    final bool shouldPublish =
        trackChanged ||
        playing != _lastPlaying ||
        processing != _lastProcessing ||
        likeControl != _lastLikeControl ||
        _isJump(session.position, playing) ||
        (_canLike && liked != _lastPublishedLiked);
    if (!shouldPublish) return;
    _publishState(session, playing: playing, processing: processing);
  }

  /// Olvida lo publicado sin escribir en el handler. Se usa mientras el handler
  /// está desenganchado (tras `tearDown`): ya está vacío, y así la primera
  /// pista del siguiente enganche se publica entera aunque sea la misma.
  void reset() {
    _trackId = null;
    _itemTrack = null;
    _itemDuration = Duration.zero;
    _artUri = null;
    _canLike = false;
    _liked = false;
    _artworkRequest++;
    _lastPlaying = null;
    _lastProcessing = null;
    _lastLikeControl = null;
    _lastPublishedLiked = null;
    _lastPosition = Duration.zero;
  }

  void _clear() {
    if (_trackId == null) return;
    _trackId = null;
    _itemTrack = null;
    _itemDuration = Duration.zero;
    _artUri = null;
    _canLike = false;
    _artworkRequest++;
    _lastPlaying = null;
    _lastProcessing = null;
    _lastLikeControl = null;
    _lastPublishedLiked = null;
    handler.mediaItem.add(null);
    handler.playbackState.add(
      audio.PlaybackState(processingState: AudioProcessingState.idle),
    );
  }

  bool _isJump(Duration position, bool playing) {
    final Duration extrapolated = playing
        ? _lastPosition + _now().difference(_lastPositionAt)
        : _lastPosition;
    return (position - extrapolated).abs() > mediaSessionJumpThreshold;
  }

  AudioProcessingState _processingOf(domain.PlaybackState state) =>
      switch (state) {
        domain.PlaybackState.idle => AudioProcessingState.idle,
        domain.PlaybackState.loading => AudioProcessingState.loading,
        domain.PlaybackState.playing ||
        domain.PlaybackState.paused => AudioProcessingState.ready,
        domain.PlaybackState.error => AudioProcessingState.error,
      };

  void _publishState(
    PlaybackSessionState session, {
    required bool playing,
    required AudioProcessingState processing,
  }) {
    _lastPlaying = playing;
    _lastProcessing = processing;
    _lastLikeControl = _canLike;
    _lastPublishedLiked = _liked;
    _lastPosition = session.position;
    _lastPositionAt = _now();
    handler.playbackState.add(
      audio.PlaybackState(
        controls: <MediaControl>[
          MediaControl.skipToPrevious,
          if (playing) MediaControl.pause else MediaControl.play,
          MediaControl.skipToNext,
          if (_canLike) _likeControl(_liked),
        ],
        systemActions: const <MediaAction>{MediaAction.seek},
        androidCompactActionIndices: const <int>[0, 1, 2],
        processingState: processing,
        playing: playing,
        updatePosition: session.position,
        updateTime: _lastPositionAt,
        speed: playing ? 1.0 : 0.0,
      ),
    );
  }

  MediaControl _likeControl(bool liked) => MediaControl.custom(
    androidIcon: liked ? _likedIcon : _notLikedIcon,
    label: liked ? AppStrings.actionUnlike : AppStrings.actionLike,
    name: likeCustomActionName,
  );

  void _publishItem() {
    final domain.Track track = _itemTrack!;
    handler.mediaItem.add(
      MediaItem(
        id: track.id,
        title: track.title,
        artist: track.artistName,
        album: track.albumName,
        // Sin duración no hay barra (ADR-0047 §4).
        duration: _itemDuration > Duration.zero ? _itemDuration : null,
        artUri: _artUri,
      ),
    );
  }

  /// `file://` local (sin host: nada de UNC) dentro de la caché de carátulas y
  /// sin segmentos `..`.
  bool _isInsideArtworkCache(Uri uri) {
    final String? root = artworkCacheRoot();
    if (root == null || uri.scheme != 'file' || uri.host.isNotEmpty) {
      return false;
    }
    if (uri.pathSegments.contains('..')) return false;
    final String rootPath = Uri.file(root).path;
    final String prefix = rootPath.endsWith('/') ? rootPath : '$rootPath/';
    return uri.path.startsWith(prefix) && uri.path.length > prefix.length;
  }

  Future<void> _loadArtwork(domain.Track track) async {
    final int request = ++_artworkRequest;
    final Uri? uri = await resolveArtwork(track);
    // La pista cambió (o se cerró la sesión) mientras cargaba: no se publica
    // la carátula vieja.
    if (uri == null || request != _artworkRequest || _trackId != track.id) {
      return;
    }
    // Invariante `file://` (ADR-0047 §1): lo que no sea un fichero local no
    // llega al sistema, ni siquiera si el resolvedor se equivoca.
    if (!_isInsideArtworkCache(uri)) return;
    _artUri = uri;
    _publishItem();
  }
}
