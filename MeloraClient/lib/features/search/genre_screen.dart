/// Página de género (M7 C7, §3.1.3): se abre desde una casilla de Browse.
///
/// Misma estructura que `external_album_screen.dart`: `DetailScaffold` sin
/// Play ni Shuffle (no hay lista propia que reproducir), sin portada (D-143) y
/// con la cabecera en el nombre de la casilla. Las pistas del servidor son
/// reproducibles; las del proveedor van atenuadas e inertes.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/melora_shell.dart';
import '../../data/api/external_page_repository.dart';
import '../../data/api/search_responses.dart';
import '../../domain/playback_context.dart';
import '../../domain/track_list.dart';
import '../../state/external_page_providers.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/strings/app_strings.dart';
import '../catalog/catalog_detail_state.dart';
import '../detail/detail_scaffold.dart';
import 'external_album_screen.dart' show ExternalPageStateView;
import 'external_track_item.dart';

class GenreScreen extends ConsumerWidget {
  const GenreScreen({required this.genre, super.key});

  /// Valor de la ruta; se valida contra [ExternalGenre] antes de pedir nada.
  final String genre;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final ExternalGenre? known = ExternalGenre.fromWireValue(genre);
    if (known == null) {
      return _notFound();
    }
    final AsyncValue<ExternalPageResult<ExternalGenrePage>> async = ref.watch(
      externalGenrePageProvider(genre),
    );
    void retry() => ref.invalidate(externalGenrePageProvider(genre));

    // Un `AsyncError` no debería ocurrir (el repositorio devuelve fallos como
    // valor); si ocurre, es un fallo reintentable como cualquier otro.
    return switch (async) {
      AsyncData(:final ExternalPageResult<ExternalGenrePage> value) =>
        switch (value) {
          ExternalPageSuccess<ExternalGenrePage>(:final page) => _fromPage(
            known,
            page,
            retry,
          ),
          ExternalPageFailure<ExternalGenrePage>(:final error) => _fromError(
            error,
            retry,
          ),
        },
      AsyncError() => _serverUnavailable(retry),
      _ => const CatalogDetailLoadingView(),
    };
  }

  Widget _fromPage(
    ExternalGenre known,
    ExternalGenrePage page,
    VoidCallback retry,
  ) {
    if (page.externalStatus != ExternalStatus.ok) {
      final bool isRateLimited =
          page.externalStatus == ExternalStatus.rateLimited;
      return ExternalPageStateView(
        builder: (MeloraShell shell) => ErrorState(
          icon: Icons.cloud_off,
          title: isRateLimited
              ? AppStrings.genreRateLimited
              : AppStrings.genreUnavailable,
          shell: shell,
          onRetry: retry,
        ),
      );
    }
    return _Loaded(genre: known, tracks: page.tracks);
  }

  Widget _fromError(ExternalPageError error, VoidCallback retry) {
    return switch (error) {
      // Pedirlo otra vez no va a crear el género.
      ExternalPageError.notFound ||
      ExternalPageError.invalidBrowseId => _notFound(),
      ExternalPageError.unavailable ||
      ExternalPageError.network ||
      ExternalPageError.invalidResponse => _serverUnavailable(retry),
    };
  }

  Widget _notFound() => ExternalPageStateView(
    builder: (MeloraShell shell) => EmptyState(
      icon: Icons.library_music_outlined,
      title: AppStrings.genreNotFound,
      shell: shell,
    ),
  );

  Widget _serverUnavailable(VoidCallback retry) => ExternalPageStateView(
    builder: (MeloraShell shell) => ErrorState(
      icon: Icons.cloud_off,
      title: AppStrings.catalogServerUnavailable,
      shell: shell,
      onRetry: retry,
    ),
  );
}

class _Loaded extends StatelessWidget {
  const _Loaded({required this.genre, required this.tracks});

  final ExternalGenre genre;
  final List<ExternalPageTrack> tracks;

  @override
  Widget build(BuildContext context) {
    final List<TrackListItem> items = <TrackListItem>[
      for (final ExternalPageTrack track in tracks)
        switch (track) {
          ExternalPageTrackOnServer(:final row) => trackListItemFromResponse(
            row,
          ),
          // Su Download va por `requestExternalDownload` (DetailScaffold), nunca
          // por `handleTrackAction`.
          ExternalPageTrackFromProvider(:final row) => externalTrackListItem(
            row,
          ),
        },
    ];
    final Set<String> externalIds = <String>{
      for (final ExternalPageTrack track in tracks)
        if (track is ExternalPageTrackFromProvider) track.row.videoId,
    };
    final TrackList list = TrackList(
      id: genre.wireValue,
      kind: TrackListKind.album,
      title: genre.title,
      items: items,
      summary: const TrackListDownloadSummary(
        total: 0,
        available: 0,
        downloading: 0,
        queued: 0,
        needsPick: 0,
        failed: 0,
        cancelled: 0,
      ),
      supportsBulkDownload: false,
    );

    return DetailScaffold(
      list: list,
      kicker: AppStrings.genreKicker,
      meta: AppStrings.playlistTrackCountLabel(items.length),
      showPlaybackButtons: false,
      playbackContext: PlaybackContext.genre(genre.wireValue),
      inertTrackIds: externalIds,
      emptyMessage: AppStrings.genreEmpty,
    );
  }
}
