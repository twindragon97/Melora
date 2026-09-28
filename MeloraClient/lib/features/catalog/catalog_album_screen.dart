/// Álbum del catálogo real (M6 §6.2, §6.3, §7 paso 7): mismas piezas
/// visuales que el álbum simulado (`album_screen.dart`, D-100), con datos de
/// `ServerCatalogController` en vez del mock.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/album.dart';
import '../../domain/artwork.dart';
import '../../domain/track_list.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/strings/app_strings.dart';
import '../detail/detail_meta.dart';
import '../detail/detail_scaffold.dart';
import 'catalog_detail_state.dart';

class CatalogAlbumScreen extends ConsumerStatefulWidget {
  const CatalogAlbumScreen({required this.albumId, super.key});

  final String albumId;

  @override
  ConsumerState<CatalogAlbumScreen> createState() => _CatalogAlbumScreenState();
}

class _CatalogAlbumScreenState extends ConsumerState<CatalogAlbumScreen> {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void didUpdateWidget(covariant CatalogAlbumScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.albumId != widget.albumId) {
      _load();
    }
  }

  void _load() => ref
      .read(serverCatalogControllerProvider.notifier)
      .loadAlbum(widget.albumId);

  @override
  Widget build(BuildContext context) {
    final ServerCatalogState state = ref.watch(serverCatalogControllerProvider);

    return switch (state.albumDetailStatus) {
      CatalogDetailStatus.idle ||
      CatalogDetailStatus.loading => const CatalogDetailLoadingView(),
      CatalogDetailStatus.error => CatalogDetailFailureView(
        code: state.albumDetailError,
        notFoundIcon: Icons.album_outlined,
        notFoundTitle: AppStrings.albumNotFound,
        onRetry: _load,
      ),
      CatalogDetailStatus.loaded => _Loaded(
        album: state.albumDetailAlbum!,
        list: state.albumDetailTrackList!,
      ),
    };
  }
}

class _Loaded extends StatelessWidget {
  const _Loaded({required this.album, required this.list});

  final Album album;
  final TrackList list;

  @override
  Widget build(BuildContext context) {
    return DetailScaffold(
      list: list,
      kicker: albumKindKicker(album.kind),
      meta: albumHeroMeta(
        artistName: album.artistName,
        year: album.year,
        songsAndMinutesSegments: songsAndMinutesFromItems(list.items),
      ),
      coverArtwork: Artwork(id: album.artworkId),
      showDisabledDownloadScaffold: true,
      extraButtons: <Widget>[
        const HeroSquareButton(
          icon: Icons.library_add_outlined,
          tooltip: AppStrings.albumSave,
          onPressed: null,
          disabledReason: AppStrings.catalogSaveAlbumDisabledHint,
        ),
      ],
      emptyMessage: AppStrings.albumEmpty,
    );
  }
}
