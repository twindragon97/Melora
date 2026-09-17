/// Pantalla de álbum (`m0-client-architecture.md` §9.1 #6, bloque B6c).
///
/// `D-18`: "Save album" es una acción **explícita**. Un álbum no se considera
/// guardado porque al usuario le guste una de sus canciones, y estar guardado
/// es un dato **privado de ese usuario**, no del catálogo compartido.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/track_list.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/ghost_button.dart';
import '../../ui/strings/app_strings.dart';
import 'detail_scaffold.dart';

class AlbumScreen extends ConsumerWidget {
  const AlbumScreen({required this.albumId, super.key});

  final String albumId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Album? album = ref
        .read(catalogControllerProvider.notifier)
        .albumById(albumId);

    if (album == null) {
      return const Scaffold(
        body: Center(
          child: EmptyState(
            icon: Icons.album_outlined,
            title: AppStrings.albumNotFound,
            shell: MeloraShell.mobile,
          ),
        ),
      );
    }

    final LibraryState library = ref.watch(libraryControllerProvider);
    final bool isSaved = library.savedAlbumIds.contains(album.id);

    final TrackList list = buildDetailTrackList(
      ref,
      id: album.id,
      kind: TrackListKind.album,
      title: album.title,
      subtitle: _subtitleFor(album),
      artworkId: album.artworkId,
      trackIds: album.trackIds,
    );

    return DetailScaffold(
      list: list,
      heroActions: <Widget>[
        PlayAndShuffleButtons(list: list),
        DownloadAllButton(list: list),
        GhostButton(
          label: isSaved ? AppStrings.albumRemove : AppStrings.albumSave,
          shell: MeloraShell.mobile,
          onPressed: () => ref
              .read(libraryControllerProvider.notifier)
              .toggleSavedAlbum(album.id),
        ),
      ],
      emptyMessage: AppStrings.albumEmpty,
    );
  }

  String _subtitleFor(Album album) {
    final String kind = switch (album.kind) {
      AlbumKind.album => AppStrings.albumKindAlbum,
      AlbumKind.single => AppStrings.albumKindSingle,
      AlbumKind.ep => AppStrings.albumKindEp,
    };
    return '$kind · ${album.artistName} · ${album.year}';
  }
}
