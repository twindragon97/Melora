import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';
import '../domain/track.dart';
import 'download_progress_bar.dart';
import 'strings/app_strings.dart';

/// Barra de progreso de una descarga y su línea de datos.
///
/// Con tamaño conocido, una velocidad o ETA `null` se dibuja como "—" /
/// "ETA —" (D-272, descarga parada); sin tamaño (fase indeterminada) esa
/// parte no se dibuja. Si [progress] es `null`, el widget no dibuja nada.
class DownloadBar extends StatelessWidget {
  const DownloadBar({required this.progress, super.key});

  final DownloadProgress? progress;

  @override
  Widget build(BuildContext context) {
    final DownloadProgress? progress = this.progress;
    if (progress == null) {
      return const SizedBox.shrink();
    }

    final List<String> segments = _dataSegments(progress);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        // Barra de 4 px con el degradado de progreso (`TrackRow.dc.html` L43).
        DownloadProgressBar(
          fraction: progress.determinateFraction,
          height: 4,
          trackColor: AppColors.progressTrack,
          gradient: AppGradients.progress,
        ),
        if (segments.isNotEmpty) ...<Widget>[
          const SizedBox(height: 5),
          Text(
            segments.join(AppStrings.downloadBarSegmentSeparator),
            style: AppTypography.downloadMeta,
          ),
        ],
      ],
    );
  }

  List<String> _dataSegments(DownloadProgress progress) {
    final int? downloadedBytes = progress.downloadedBytes;
    final int? totalBytes = progress.totalBytes;
    final double? bytesPerSecond = progress.bytesPerSecond;
    final int? etaSeconds = progress.etaSeconds;
    // Fase de descarga con tamaño conocido: ahí un dato ausente es "parada"
    // (D-272), no "aún sin datos".
    final bool hasMeasurableBytes =
        downloadedBytes != null &&
        totalBytes != null &&
        progress.determinateFraction != null;

    return <String>[
      if (downloadedBytes != null && totalBytes != null)
        AppStrings.downloadBarSizeLabel(
          downloadedBytes: downloadedBytes,
          totalBytes: totalBytes,
        ),
      if (bytesPerSecond != null)
        AppStrings.downloadBarSpeedLabel(bytesPerSecond)
      else if (hasMeasurableBytes)
        AppStrings.downloadBarSpeedUnknown,
      if (etaSeconds != null)
        AppStrings.downloadBarEtaLabel(etaSeconds)
      else if (hasMeasurableBytes)
        AppStrings.downloadBarEtaUnknown,
    ];
  }
}
