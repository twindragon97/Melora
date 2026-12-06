/// «Recently scrobbled»: las últimas escuchas que Last.fm
/// aceptó, como filas de pista reproducibles.
///
/// Un fallo de lectura no borra lo último que se leyó; un `404` ya llega
/// del repositorio como lista vacía. Riverpod 3 conserva la instancia del
/// notifier al cambiar de usuario, así que tras cada `await` se comprueba
/// usuario y generación, como en `lastfm_controller.dart`.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/lastfm_repository.dart';
import '../data/api/response_artworks.dart';
import '../domain/server_artwork.dart';
import '../domain/track_list.dart';
import 'artwork_store.dart';
import 'lastfm_controller.dart' show LastFmReadFailed;
import 'server_catalog_controller.dart' show trackListItemFromResponse;
import 'session_controller.dart';

class RecentScrobble {
  const RecentScrobble({required this.listenId, required this.item});

  final String listenId;
  final TrackListItem item;
}

class LastFmRecentController extends Notifier<List<RecentScrobble>> {
  int _generation = 0;

  @override
  List<RecentScrobble> build() {
    // Lo que seguía en vuelo de la sesión anterior queda descartado, y las
    // escuchas de un usuario no se quedan para el siguiente.
    _generation++;
    ref.watch(sessionControllerProvider.select((SessionState s) => s.user?.id));
    return const <RecentScrobble>[];
  }

  /// Relee las escuchas recientes. Si falla, conserva lo que había.
  Future<void> load() async {
    final SessionState session = ref.read(sessionControllerProvider);
    final String? userId = session.user?.id;
    final String? baseUrl = session.server?.url;
    if (userId == null || baseUrl == null) {
      return;
    }
    final int generation = ++_generation;
    final LastFmResult<List<RecentScrobbleResponse>> result = await ref
        .read(lastFmRepositoryProvider)
        .recentScrobbles(baseUrl: baseUrl);
    if (!ref.mounted ||
        generation != _generation ||
        userId != ref.read(sessionControllerProvider).user?.id) {
      return;
    }
    // Marca propia de las escuchas recientes: nadie más la pisa, y ella no
    // pisa la del estado del vínculo.
    ref
        .read(lastFmRecentReadFailedProvider.notifier)
        .set(hasFailed: result is! LastFmSuccess<List<RecentScrobbleResponse>>);
    if (result case LastFmSuccess<List<RecentScrobbleResponse>>(:final value)) {
      ref.read(artworkStoreProvider.notifier).mergeAll(<ServerArtwork>[
        for (final RecentScrobbleResponse entry in value)
          ...artworksOfTrackRow(entry.row),
      ]);
      state = <RecentScrobble>[
        for (final RecentScrobbleResponse entry in value)
          RecentScrobble(
            listenId: entry.listenId,
            item: trackListItemFromResponse(entry.row),
          ),
      ];
    }
  }
}

/// `true` si la última lectura de escuchas recientes falló. Un `404` no es fallo:
/// el repositorio lo entrega como lista vacía.
final NotifierProvider<LastFmReadFailed, bool> lastFmRecentReadFailedProvider =
    NotifierProvider<LastFmReadFailed, bool>(LastFmReadFailed.new);

final NotifierProvider<LastFmRecentController, List<RecentScrobble>>
lastFmRecentProvider =
    NotifierProvider<LastFmRecentController, List<RecentScrobble>>(
      LastFmRecentController.new,
    );
