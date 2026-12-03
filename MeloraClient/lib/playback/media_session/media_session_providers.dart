/// Montaje en Riverpod de la sesión multimedia del sistema (ADR-0047 §3).
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/artwork_bytes_client.dart';
import '../../domain/server_artwork.dart';
import '../../domain/track.dart';
import '../../domain/user.dart';
import '../../state/artwork_providers.dart';
import '../../state/library_saves_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/artwork_provider.dart';
import 'media_session_bridge.dart';
import 'melora_audio_handler.dart';

/// Lado de la carátula (px lógicos) con el que se elige perfil para el sistema.
const double _systemArtworkSide = 512;

/// El handler que ve la app. Por defecto es un handler **sin plugin** (nadie
/// llamó a `AudioService.init`): publica en sus streams y no toca ningún
/// canal, así que las pruebas y los `ProviderContainer` ajenos no necesitan
/// nada. `main.dart` lo sustituye por el que devuelve `AudioService.init`.
final Provider<MeloraAudioHandler> mediaSessionHandlerProvider =
    Provider<MeloraAudioHandler>((Ref ref) => MeloraAudioHandler());

/// Monta el puente una vez (lo observa `melora_app.dart`).
final Provider<MediaSessionBridge> mediaSessionBridgeProvider =
    Provider<MediaSessionBridge>((Ref ref) {
      final MeloraAudioHandler handler = ref.watch(mediaSessionHandlerProvider);
      final MediaSessionBridge bridge = MediaSessionBridge(
        handler: handler,
        resolveArtwork: (Track track) => _cachedArtworkFile(ref, track),
        artworkCacheRoot: () =>
            ref.read(artworkLoaderProvider)?.cache.directory.path,
        writeLike: (String trackId, {required bool like}) {
          final LibrarySavesController saves = ref.read(
            librarySavesControllerProvider.notifier,
          );
          unawaited(like ? saves.like(trackId) : saves.unlike(trackId));
        },
      );
      // El notifier se resuelve en cada llamada, no al enganchar: el cierre de
      // sesión invalida `playbackControllerProvider` y la instancia capturada
      // antes quedaría eliminada (los botones del sistema no llegarían).
      PlaybackController playback() =>
          ref.read(playbackControllerProvider.notifier);
      void attachTargets() {
        handler.attach(
          MediaSessionTargets(
            hasTrack: () =>
                ref.read(playbackControllerProvider).currentTrackId != null,
            play: () => playback().play(),
            pause: () => playback().pause(),
            skipToNext: () => playback().next(),
            skipToPrevious: () => playback().previous(),
            seek: (Duration position) => playback().seek(position),
            stop: () => playback().stop(),
            toggleLike: bridge.toggleLike,
          ),
        );
      }

      void publish() {
        final PlaybackSessionState session = ref.read(
          playbackControllerProvider,
        );
        // El handler no se engancha al crear el puente sino con la primera
        // pista de un usuario con sesión: al cerrar sesión `tearDown()` lo
        // desengancha (ADR-0047 §9.1) y hasta que el siguiente usuario no
        // reproduzca nada, el sistema no puede actuar sobre la app ni ve
        // nada de quien salió.
        if (!handler.isAttached) {
          // Desenganchado el puente no publica nada (el handler ya está
          // vacío) y olvida lo que tenía, para que la primera pista del
          // siguiente enganche se publique entera aunque sea la misma.
          bridge.reset();
          // Sólo un play real (cargando o sonando) lo vuelve a enganchar: los
          // cambios de estado de un motor que se está liberando al salir de la
          // app no deben resucitar la sesión que `tearDown` acaba de cerrar.
          final bool isStartingPlayback =
              session.playbackState == PlaybackState.playing ||
              session.playbackState == PlaybackState.loading;
          if (session.currentTrackId == null ||
              !isStartingPlayback ||
              ref.read(sessionControllerProvider).user == null) {
            return;
          }
          attachTargets();
        }
        final bool canManageLibrary = ref
            .read(sessionControllerProvider)
            .permissions
            .contains(Permission.libraryManageOwn);
        final String? trackId = session.currentTrackId;
        final bool liked =
            trackId != null &&
            (ref.read(librarySavesControllerProvider).likedOverrides[trackId] ??
                false);
        bridge.update(session, canLike: canManageLibrary, liked: liked);
      }

      ref.listen<PlaybackSessionState>(
        playbackControllerProvider,
        (PlaybackSessionState? _, PlaybackSessionState _) => publish(),
      );
      ref.listen<Map<String, bool>>(
        librarySavesControllerProvider.select(
          (LibrarySavesState saves) => saves.likedOverrides,
        ),
        (Map<String, bool>? _, Map<String, bool> _) => publish(),
      );
      ref.listen<Set<Permission>>(
        sessionControllerProvider.select(
          (SessionState session) => session.permissions,
        ),
        (Set<Permission>? _, Set<Permission> _) => publish(),
      );
      ref.onDispose(handler.detach);
      publish();
      return bridge;
    });

/// Ruta local de la carátula de [track] vía `ArtworkLoader` (que la deja en
/// disco), o `null`. Nunca una URL: el ticket no sale de la app (ADR-0047 §1).
Future<Uri?> _cachedArtworkFile(Ref ref, Track track) async {
  final String? artworkId = track.artworkId;
  final ArtworkLoader? loader = ref.read(artworkLoaderProvider);
  final ArtworkProfile? profile = pickArtworkProfile(
    ref.read(artworkProfilesProvider),
    _systemArtworkSide,
    1,
  );
  if (artworkId == null || loader == null || profile == null) return null;
  try {
    final ArtworkLoadResult result = await loader.load(artworkId, profile.name);
    if (result is! ArtworkBytes) return null;
    final String? path = await loader.cache.cachedFilePath(
      artworkId,
      profile.name,
    );
    return path == null ? null : Uri.file(path);
  } on Object catch (error) {
    debugPrint('MediaSession: carátula no disponible: $error');
    return null;
  }
}
