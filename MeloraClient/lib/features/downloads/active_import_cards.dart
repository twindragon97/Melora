/// Tarjetas de las importaciones de Spotify que aún no han terminado, en
/// Descargas (M20 C5b, D-281.5): el progreso de la importación en segundo
/// plano se ve en la propia playlist y aquí. Una tarjeta por importación, con el
/// nombre, el mismo progreso que la cabecera de la playlist y un toque que abre
/// la playlist. Al terminar sale de `importSyncProvider` y la tarjeta se va; el
/// aviso de fin ya lo da el propio `ImportSync`. Sin importaciones activas no
/// pinta nada.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/playlists_repository.dart' show ActivePlaylistImport;
import '../../data/api/spotify_imports_repository.dart' show SpotifyImport;
import '../../state/import_sync.dart';
import '../../ui/strings/app_strings.dart';
import '../detail/playlist_import_progress.dart';

class ActiveImportCards extends ConsumerWidget {
  const ActiveImportCards({required this.shell, super.key});

  final MeloraShell shell;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final List<SpotifyImport> imports = ref
        .watch(importSyncProvider.select((ImportSyncState s) => s.active))
        .values
        .toList();
    if (imports.isEmpty) {
      return const SizedBox.shrink();
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        for (int i = 0; i < imports.length; i++) ...<Widget>[
          if (i > 0) const SizedBox(height: 10),
          _ImportCard(job: imports[i], shell: shell),
        ],
      ],
    );
  }
}

class _ImportCard extends StatelessWidget {
  const _ImportCard({required this.job, required this.shell});

  final SpotifyImport job;
  final MeloraShell shell;

  @override
  Widget build(BuildContext context) {
    final bool isDesktop = shell == MeloraShell.desktop;
    final String? playlistId = job.playlistId;
    final String name = (job.name ?? '').isEmpty
        ? AppStrings.importCardFallbackName
        : job.name!;
    final BorderRadius radius = BorderRadius.circular(isDesktop ? 14 : 18);

    return Material(
      color: AppColors.surface,
      shape: RoundedRectangleBorder(
        borderRadius: radius,
        side: const BorderSide(color: AppColors.cardBorder),
      ),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: playlistId == null
            ? null
            : () => context.go(Routes.playlist(playlistId)),
        child: Padding(
          padding: isDesktop
              ? const EdgeInsets.symmetric(horizontal: 18, vertical: 14)
              : const EdgeInsets.all(15),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                name,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: isDesktop
                    ? AppTypography.cardTitle
                    : AppTypography.cardTitle.copyWith(height: 1.2),
              ),
              PlaylistImportProgress(
                activeImport: ActivePlaylistImport(
                  id: job.id,
                  state: job.state.name,
                  pending: job.counts.pending,
                  total: job.counts.total,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
