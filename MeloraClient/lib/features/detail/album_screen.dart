/// Álbum (M:L1163-1169 sobre la plantilla de detalle).
///
/// `D-18`: "Save album" es una acción **explícita**. Un álbum no se considera
/// guardado porque al usuario le guste una de sus canciones, y estar guardado
/// es un dato **privado** del usuario, no del catálogo compartido. El prototipo
/// no tenía este botón; va como un botón cuadrado más, con el mismo estilo.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/track_list.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/strings/app_strings.dart';
import 'detail_meta.dart';
import 'detail_scaffold.dart';

class AlbumScreen extends ConsumerWidget {
  const AlbumScreen({required this.albumId, super.key});

  final String albumId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final Album? album = catalog.albumById(albumId);

    if (album == null) {
      return const Scaffold(
        backgroundColor: AppColors.app,
        body: Center(
          child: EmptyState(
            icon: Icons.album_outlined,
            title: AppStrings.albumNotFound,
            shell: MeloraShell.mobile,
          ),
        ),
      );
    }

    final bool isSaved = ref
        .watch(libraryControllerProvider)
        .savedAlbumIds
        .contains(album.id);

    final TrackList list = buildDetailTrackList(
      ref,
      id: album.id,
      kind: TrackListKind.album,
      title: album.title,
      artworkId: album.artworkId,
      trackIds: album.trackIds,
    );

    return DetailScaffold(
      list: list,
      kicker: switch (album.kind) {
        AlbumKind.album => AppStrings.albumKindAlbum,
        AlbumKind.single => AppStrings.albumKindSingle,
        AlbumKind.ep => AppStrings.albumKindEp,
      },
      meta: <String>[
        album.artistName,
        // Sin año conocido el segmento desaparece, en vez de escribir
        // un cero que se lee como si fuera una fecha.
        if (album.year case final int year) '$year',
        ...songsAndMinutes(catalog, album.trackIds),
      ].join(' · '),
      coverArtwork: catalog.artworkOf(album.artworkId),
      extraButtons: <Widget>[
        HeroSquareButton(
          icon: isSaved
              ? Icons.library_add_check_rounded
              : Icons.library_add_outlined,
          // Activo, dice el estado ("Saved"): en escritorio es la etiqueta del
          // botón y un botón resaltado que dijera "Remove" confundiría.
          tooltip: isSaved ? AppStrings.albumSavedState : AppStrings.albumSave,
          active: isSaved,
          onPressed: () {
            ref
                .read(libraryControllerProvider.notifier)
                .toggleSavedAlbum(album.id);
            ref
                .read(toastControllerProvider.notifier)
                .show(
                  isSaved ? AppStrings.albumRemoved : AppStrings.albumSaved,
                );
          },
        ),
      ],
      emptyMessage: AppStrings.albumEmpty,
    );
  }
}
