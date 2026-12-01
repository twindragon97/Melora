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
      return Scaffold(
        backgroundColor: AppColors.app,
        body: const Center(
          child: EmptyState(
            icon: Icons.album_outlined,
            title: AppStrings.albumNotFound,
            shell: MeloraShell.mobile,
          ),
        ),
      );
    }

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
      kicker: albumKindKicker(album.kind),
      meta: albumHeroMeta(
        artistName: album.artistName,
        year: album.year,
        songsAndMinutesSegments: songsAndMinutes(catalog, album.trackIds),
      ),
      coverArtwork: catalog.artworkOf(album.artworkId),
      emptyMessage: AppStrings.albumEmpty,
    );
  }
}
