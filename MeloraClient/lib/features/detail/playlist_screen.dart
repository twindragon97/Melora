/// Pantalla de playlist y de mix (`m0-client-architecture.md` §9.1 #8,
/// bloque B6c).
///
/// Tres variantes con comportamientos distintos, y las diferencias importan:
///
/// - **Propia**: editable. Da acceso a editar nombre, descripción, orden y
///   contenido (`D-10`).
/// - **Mix del sistema**: **de solo lectura** mientras sea un mix (`D-13`).
///   No se edita ni se reordena; lo que ofrece es **"Save as playlist"**, que
///   crea una copia normal y editable. Lleva la **atribución de Last.fm**
///   (`D-50`), porque un mix se genera con sus señales.
/// - **Importada de Spotify**: es una **copia**, no una sincronización
///   continua (`D-31`). Conserva su origen para permitir un "Re-sync" manual,
///   que en M0 se muestra **visible pero deshabilitado** porque la
///   implementación real llega con el proveedor de importación.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/mix.dart';
import '../../domain/playlist.dart';
import '../../domain/track_list.dart';
import '../../mock/mock_mixes.dart' as mock_mixes;
import '../../state/lastfm_controller.dart';
import '../../state/library_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/ghost_button.dart';
import '../../ui/strings/app_strings.dart';
import 'detail_scaffold.dart';

class PlaylistScreen extends ConsumerWidget {
  const PlaylistScreen({required this.playlistId, super.key});

  final String playlistId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LibraryState library = ref.watch(libraryControllerProvider);
    final Playlist? playlist = library.playlists
        .where((Playlist p) => p.id == playlistId)
        .firstOrNull;

    if (playlist == null) {
      return const Scaffold(
        body: Center(
          child: EmptyState(
            icon: Icons.queue_music_outlined,
            title: AppStrings.playlistNotFound,
            shell: MeloraShell.mobile,
          ),
        ),
      );
    }

    final bool isImported = playlist.origin == PlaylistOrigin.importedFromSpotify;

    final TrackList list = buildDetailTrackList(
      ref,
      id: playlist.id,
      kind: TrackListKind.playlist,
      title: playlist.name,
      subtitle: playlist.description,
      artworkId: playlist.customArtworkId,
      trackIds: playlist.trackIds,
    );

    return DetailScaffold(
      list: list,
      statsCard: _PlaylistStats(playlist: playlist),
      heroActions: <Widget>[
        PlayAndShuffleButtons(list: list),
        DownloadAllButton(list: list),
        GhostButton(
          label: AppStrings.playlistEdit,
          shell: MeloraShell.mobile,
          onPressed: () => context.go(Routes.playlistEdit(playlist.id)),
        ),
        if (isImported)
          // Visible pero deshabilitado: la feature llega en M20 y M0 no simula
          // que funcione (`m0-client-architecture.md` §1.4 y §9.3).
          const GhostButton(
            label: AppStrings.playlistResync,
            shell: MeloraShell.mobile,
            onPressed: null,
            disabledReason: AppStrings.playlistResyncDisabledHint,
          ),
      ],
      emptyMessage: AppStrings.playlistEmpty,
    );
  }
}

/// Pantalla de un mix del sistema. Comparte anatomía con la playlist, pero
/// **no es editable**: un mix se regenera solo, así que editarlo no tendría
/// sentido. Lo que ofrece es quedárselo como copia.
class MixScreen extends ConsumerWidget {
  const MixScreen({required this.mixId, super.key});

  final String mixId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Mix? mix = mock_mixes.systemMixes
        .where((Mix m) => m.id == mixId)
        .firstOrNull;

    if (mix == null) {
      return const Scaffold(
        body: Center(
          child: EmptyState(
            icon: Icons.auto_awesome_outlined,
            title: AppStrings.mixNotFound,
            shell: MeloraShell.mobile,
          ),
        ),
      );
    }

    final String? attribution = ref
        .watch(lastFmControllerProvider)
        .attributionText;

    final TrackList list = buildDetailTrackList(
      ref,
      id: mix.id,
      kind: TrackListKind.mix,
      title: mix.name,
      subtitle: mix.description,
      artworkId: null,
      trackIds: mix.trackIds,
    );

    return DetailScaffold(
      list: list,
      statsCard: attribution == null
          ? null
          : Text(attribution, style: AppTypography.caption),
      heroActions: <Widget>[
        PlayAndShuffleButtons(list: list),
        DownloadAllButton(list: list),
        GhostButton(
          label: AppStrings.playlistSaveAsPlaylist,
          shell: MeloraShell.mobile,
          onPressed: () {
            ref.read(libraryControllerProvider.notifier).saveMixAsPlaylist(mix);
            ref
                .read(toastControllerProvider.notifier)
                .show(AppStrings.playlistSavedAsPlaylistConfirmation);
          },
        ),
      ],
    );
  }
}

class _PlaylistStats extends StatelessWidget {
  const _PlaylistStats({required this.playlist});

  final Playlist playlist;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: AppSpacing.sm),
      child: Text(
        AppStrings.playlistTrackCountLabel(playlist.trackIds.length),
        style: AppTypography.caption,
      ),
    );
  }
}
