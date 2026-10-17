/// Álbum del proveedor externo (M7 C10, §3.2): se abre desde una fila de
/// álbum de la búsqueda que el servidor aún no tiene.
///
/// Reutiliza `DetailScaffold` como `catalog_album_screen.dart`, sin Play,
/// Shuffle ni Download all (no hay lista propia que reproducir) y sin portada
/// (placeholder de D-143). Las pistas son de dos clases: la fila del catálogo
/// (reproducible) o la fila externa del proveedor, sin toque y con su
/// propio Download.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/external_page_repository.dart';
import '../../data/api/search_responses.dart';
import '../../domain/track_list.dart';
import '../../state/external_page_providers.dart';
import '../../state/library_saves_controller.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/strings/app_strings.dart';
import '../catalog/catalog_detail_state.dart';
import '../detail/detail_meta.dart';
import '../detail/detail_scaffold.dart';
import 'external_track_item.dart';

class ExternalAlbumScreen extends ConsumerWidget {
  const ExternalAlbumScreen({required this.browseId, super.key});

  final String browseId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AsyncValue<ExternalPageResult<ExternalAlbumPage>> async = ref.watch(
      externalAlbumPageProvider(browseId),
    );
    void retry() => ref.invalidate(externalAlbumPageProvider(browseId));

    // Un `AsyncError` no debería ocurrir (el repositorio devuelve fallos como
    // valor); si ocurre, es un fallo reintentable como cualquier otro.
    return switch (async) {
      AsyncData(:final ExternalPageResult<ExternalAlbumPage> value) =>
        switch (value) {
          ExternalPageSuccess<ExternalAlbumPage>(:final page) => _fromPage(
            page,
            retry,
          ),
          ExternalPageFailure<ExternalAlbumPage>(:final error) => _fromError(
            error,
            retry,
          ),
        },
      AsyncError() => ExternalPageStateView(
        builder: (MeloraShell shell) => ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.catalogServerUnavailable,
          shell: shell,
          onRetry: retry,
        ),
      ),
      _ => const CatalogDetailLoadingView(),
    };
  }

  Widget _fromPage(ExternalAlbumPage page, VoidCallback retry) {
    final ExternalAlbumHeader? header = page.album;
    if (page.externalStatus != ExternalStatus.ok || header == null) {
      final bool isRateLimited =
          page.externalStatus == ExternalStatus.rateLimited;
      return ExternalPageStateView(
        builder: (MeloraShell shell) => ErrorState(
          icon: Icons.cloud_off,
          title: isRateLimited
              ? AppStrings.externalAlbumRateLimited
              : AppStrings.externalAlbumUnavailable,
          shell: shell,
          onRetry: retry,
        ),
      );
    }
    return _Loaded(header: header, page: page);
  }

  Widget _fromError(ExternalPageError error, VoidCallback retry) {
    return switch (error) {
      // Pedirlo otra vez no va a crear el álbum ni arreglar un id mal formado.
      ExternalPageError.notFound ||
      ExternalPageError.invalidBrowseId => ExternalPageStateView(
        builder: (MeloraShell shell) => EmptyState(
          icon: Icons.album_outlined,
          title: AppStrings.albumNotFound,
          shell: shell,
        ),
      ),
      ExternalPageError.unavailable ||
      ExternalPageError.network ||
      ExternalPageError.invalidResponse => ExternalPageStateView(
        builder: (MeloraShell shell) => ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.catalogServerUnavailable,
          shell: shell,
          onRetry: retry,
        ),
      ),
    };
  }
}

/// Pantalla completa centrada para un estado sin contenido; la comparte la
/// página de artista externa (C11).
class ExternalPageStateView extends ConsumerWidget {
  const ExternalPageStateView({required this.builder, super.key});

  final Widget Function(MeloraShell shell) builder;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Scaffold(
      backgroundColor: AppColors.app,
      body: Center(child: builder(ref.watch(meloraShellProvider))),
    );
  }
}

class _Loaded extends ConsumerWidget {
  const _Loaded({required this.header, required this.page});

  final ExternalAlbumHeader header;
  final ExternalAlbumPage page;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final List<ExternalPageTrack> tracks = page.tracks;
    final bool isSaved = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) =>
            saves.isSavedExternal(header.browseId, rowSaysSaved: page.isSaved),
      ),
    );
    final List<TrackListItem> items = <TrackListItem>[
      for (final ExternalPageTrack track in tracks)
        switch (track) {
          ExternalPageTrackOnServer(:final row) => trackListItemFromResponse(
            row,
          ),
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
      id: header.browseId,
      kind: TrackListKind.album,
      title: header.title,
      items: items,
      // El estado de descarga de las filas del proveedor lo lleva
      // `externalDownloadControllerProvider`; la tarjeta de resumen no
      // tiene nada que contar en una página del proveedor.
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
      kicker: AppStrings.albumKindAlbum,
      meta: albumHeroMeta(
        artistName: header.artists.join(', '),
        year: header.year,
        songsAndMinutesSegments: songsAndMinutesFromItems(items),
      ),
      showPlaybackButtons: false,
      inertTrackIds: externalIds,
      extraButtons: <Widget>[
        if (page.canSaveAlbum)
          HeroSquareButton(
            icon: isSaved
                ? Icons.library_add_check_rounded
                : Icons.library_add_outlined,
            // Dice el estado, no la acción (como el álbum del catálogo).
            tooltip: isSaved
                ? AppStrings.albumSavedState
                : AppStrings.albumSaveShort,
            active: isSaved,
            // El controlador revierte y avisa si la escritura falla.
            onPressed: () {
              final LibrarySavesController saves = ref.read(
                librarySavesControllerProvider.notifier,
              );
              unawaited(
                isSaved
                    ? saves.unsaveExternalAlbum(header.browseId)
                    : saves.saveExternalAlbum(header.browseId),
              );
            },
          ),
      ],
      emptyMessage: AppStrings.albumEmpty,
    );
  }
}
