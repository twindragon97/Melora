/// Playlist y mix (M:L1179-1186 sobre la plantilla de detalle).
///
/// Tres variantes, y la diferencia importa:
/// - **Propia**: editable (`D-10`). Botón de editar en el hero.
/// - **Importada de Spotify**: es una **copia**, no una sincronización
///   (`D-31`). Conserva su origen para un "Re-sync" manual que en M0 está
///   **visible pero deshabilitado**, con su motivo (§9.3).
/// - **Mix del sistema**: de **solo lectura** (`D-13`). No se edita; se puede
///   guardar como una playlist normal.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/mix.dart';
import '../../data/api/playlists_repository.dart' show PlaylistSummary;
import '../../domain/track_list.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../mock/mock_mixes.dart' as mock_mixes;
import '../../state/catalog_controller.dart';
import '../../state/playlists_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/strings/app_strings.dart';
import 'detail_meta.dart';
import 'detail_scaffold.dart';

class PlaylistScreen extends ConsumerWidget {
  const PlaylistScreen({required this.playlistId, super.key});

  final String playlistId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaylistSummary? playlist = ref
        .watch(playlistsControllerProvider)
        .playlists
        .where((PlaylistSummary p) => p.id == playlistId)
        .firstOrNull;

    if (playlist == null) {
      return const _NotFound(
        icon: Icons.queue_music_outlined,
        message: AppStrings.playlistNotFound,
      );
    }

    final String owner =
        ref.watch(sessionControllerProvider).user?.username ?? '';

    final TrackList list = buildDetailTrackList(
      ref,
      id: playlist.id,
      kind: TrackListKind.playlist,
      title: playlist.name,
      // Provisional hasta C4: las filas vendrán del detalle del servidor.
      trackIds: const <String>[],
    );

    return DetailScaffold(
      list: list,
      kicker: AppStrings.detailKindPlaylist,
      meta: <String>[
        owner,
        AppStrings.playlistTrackCountLabel(playlist.trackCount),
      ].where((String part) => part.isNotEmpty).join(' · '),
      coverGradientKey: mock_catalog.coverGradientForList(playlist.id),
      extraButtons: <Widget>[
        HeroSquareButton(
          icon: Icons.edit_outlined,
          tooltip: AppStrings.playlistEdit,
          onPressed: () => context.push(Routes.playlistEdit(playlist.id)),
        ),
      ],
      emptyMessage: AppStrings.playlistEmpty,
    );
  }
}

/// Mix del sistema: misma anatomía que una playlist, pero de solo lectura.
class MixScreen extends ConsumerWidget {
  const MixScreen({required this.mixId, super.key});

  final String mixId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Mix? mix = mock_mixes.systemMixes
        .where((Mix m) => m.id == mixId)
        .firstOrNull;

    if (mix == null) {
      return const _NotFound(
        icon: Icons.auto_awesome_outlined,
        message: AppStrings.mixNotFound,
      );
    }

    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final String name =
        ref.watch(sessionControllerProvider).user?.displayName ?? '';

    final TrackList list = buildDetailTrackList(
      ref,
      id: mix.id,
      kind: TrackListKind.mix,
      title: mix.name,
      trackIds: mix.trackIds,
    );

    return DetailScaffold(
      list: list,
      kicker: AppStrings.mixBadge(mix.strategy.name),
      meta: <String>[
        AppStrings.mixMadeFor(name),
        ...songsAndMinutes(catalog, mix.trackIds),
      ].join(' · '),
      coverGradientKey: mock_catalog.coverGradientForList(mix.id),
      // «Save as playlist» oculto hasta M23 (guardar mix): no hay forma de
      // crear una playlist real con los ids de atrezo del mix.
    );
  }
}

class _NotFound extends StatelessWidget {
  const _NotFound({required this.icon, required this.message});

  final IconData icon;
  final String message;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.app,
      body: Center(
        child: EmptyState(
          icon: icon,
          title: message,
          shell: MeloraShell.mobile,
        ),
      ),
    );
  }
}
