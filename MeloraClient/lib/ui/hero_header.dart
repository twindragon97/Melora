import 'package:flutter/material.dart';

import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import '../domain/track.dart';
import '../domain/track_list.dart';
import 'strings/app_strings.dart';

/// Cabecera de detalle de álbum, artista o playlist.
///
/// 128 px de alto en móvil, 196 px y título de hasta 46 px en desktop
/// (`m0-client-architecture.md` §4). Los botones ([actions]) los construye
/// quien use esta cabecera: en móvil, compactos; en desktop, con texto. Esta
/// cabecera solo decide su propio tamaño y el de su título, no el de sus
/// botones.
class HeroHeader extends StatelessWidget {
  const HeroHeader({
    required this.shell,
    required this.title,
    required this.artwork,
    this.subtitle,
    this.actions = const <Widget>[],
    this.statsCard,
    this.downloadSummary,
    super.key,
  });

  final MeloraShell shell;
  final String title;

  /// Carátula ya construida por quien llama (`ArtworkImage` o el mosaico de
  /// `PlaylistCard`/`MixCard`), con el tamaño que corresponda a su shell.
  final Widget artwork;
  final String? subtitle;

  /// `Play`, `Shuffle`, `Download all` y acciones extra como `Save album` o
  /// `Follow`.
  final List<Widget> actions;

  /// Tarjeta de estadísticas opcional (por ejemplo, de artista).
  final Widget? statsCard;

  /// Resumen agregado de descarga de la lista. Solo se muestran los
  /// contadores distintos de cero.
  final TrackListDownloadSummary? downloadSummary;

  @override
  Widget build(BuildContext context) {
    final bool isDesktop = shell == MeloraShell.desktop;
    final double height = isDesktop
        ? AppSpacing.heroHeightDesktop
        : AppSpacing.heroHeightMobile;
    final TextStyle titleStyle = isDesktop
        ? AppTypography.heroDesktop
        : AppTypography.screenTitle(shell);
    final TrackListDownloadSummary? summary = downloadSummary;
    final String? summaryLine = summary == null ? null : _summaryLine(summary);

    return SizedBox(
      height: height,
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: <Widget>[
          artwork,
          const SizedBox(width: AppSpacing.lg),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisAlignment: MainAxisAlignment.end,
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                Text(
                  title,
                  maxLines: isDesktop ? 1 : 2,
                  overflow: TextOverflow.ellipsis,
                  style: titleStyle,
                ),
                if (subtitle != null) ...<Widget>[
                  const SizedBox(height: AppSpacing.xs),
                  Text(subtitle!, style: AppTypography.rowSubtitle),
                ],
                if (summaryLine != null) ...<Widget>[
                  const SizedBox(height: AppSpacing.xs),
                  Text(summaryLine, style: AppTypography.caption),
                ],
                if (actions.isNotEmpty) ...<Widget>[
                  const SizedBox(height: AppSpacing.sm),
                  Wrap(
                    spacing: AppSpacing.sm,
                    runSpacing: AppSpacing.sm,
                    children: actions,
                  ),
                ],
                if (statsCard != null) ...<Widget>[
                  const SizedBox(height: AppSpacing.sm),
                  statsCard!,
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }

  /// Une, en el orden de `TrackListDownloadSummary`, los contadores
  /// distintos de cero con su etiqueta de disponibilidad. `cancelled` no
  /// tiene una `Availability` propia, así que usa su propia etiqueta.
  String? _summaryLine(TrackListDownloadSummary summary) {
    final List<String> segments = <String>[
      if (summary.available != 0)
        '${summary.available} ${AppStrings.availabilityLabel(Availability.available, shell)}',
      if (summary.downloading != 0)
        '${summary.downloading} ${AppStrings.availabilityLabel(Availability.downloading, shell)}',
      if (summary.queued != 0)
        '${summary.queued} ${AppStrings.availabilityLabel(Availability.queued, shell)}',
      if (summary.needsPick != 0)
        '${summary.needsPick} ${AppStrings.availabilityLabel(Availability.needsPick, shell)}',
      if (summary.failed != 0)
        '${summary.failed} ${AppStrings.availabilityLabel(Availability.failed, shell)}',
      if (summary.cancelled != 0)
        '${summary.cancelled} ${AppStrings.downloadSummaryCancelledLabel}',
    ];
    if (segments.isEmpty) {
      return null;
    }
    return segments.join(AppStrings.downloadBarSegmentSeparator);
  }
}
