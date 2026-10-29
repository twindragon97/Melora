/// Progreso de la importación que aún llena una playlist, en su cabecera
/// (M20 C5, `m20-spotify-import.md` §4.2): `ProgressStrip` + recuento, de
/// `active_import`. La espera de Spotify es indeterminada y rotulada, para que
/// no parezca una pausa ni un fallo.
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/playlists_repository.dart' show ActivePlaylistImport;
import '../../ui/progress_strip.dart';
import '../../ui/strings/app_strings.dart';

class PlaylistImportProgress extends StatelessWidget {
  const PlaylistImportProgress({required this.activeImport, super.key});

  final ActivePlaylistImport activeImport;

  @override
  Widget build(BuildContext context) {
    final int? total = activeImport.total;
    final bool isReading = activeImport.state == 'reading';
    final bool isDeterminate = !isReading && total != null && total > 0;
    final int done = isDeterminate
        ? (total - activeImport.pending).clamp(0, total)
        : 0;
    final String label = isReading
        ? AppStrings.importHeaderReading
        : isDeterminate
        ? AppStrings.importHeaderFinding(done, total)
        : AppStrings.importHeaderFindingUnknown;

    return Semantics(
      container: true,
      liveRegion: true,
      label: label,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 320),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              ExcludeSemantics(
                child: isDeterminate
                    ? ProgressStrip(fraction: done / total, height: 6)
                    : const IndeterminateProgressStrip(),
              ),
              const SizedBox(height: 6),
              ExcludeSemantics(
                child: Text(
                  label,
                  style: AppTypography.caption.copyWith(
                    color: AppColors.textSecondary,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
