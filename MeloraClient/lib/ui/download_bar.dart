import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../domain/track.dart';
import 'strings/app_strings.dart';

/// Barra de progreso de una descarga y su línea de datos.
///
/// Solo dibuja los campos que [progress] realmente trae: si
/// `bytesPerSecond` o `etaSeconds` son `null`, esa parte de la línea de
/// datos no se dibuja, nunca se inventa ni se sustituye por un guion. Si
/// [progress] es `null`, el widget no dibuja nada.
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
        ClipRRect(
          borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
          child: LinearProgressIndicator(
            value: progress.percent,
            backgroundColor: AppColors.surfaceRaised,
            color: AppColors.colorForAvailability(Availability.downloading),
          ),
        ),
        if (segments.isNotEmpty) ...<Widget>[
          const SizedBox(height: AppSpacing.xs),
          Text(
            segments.join(AppStrings.downloadBarSegmentSeparator),
            style: AppTypography.caption,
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

    return <String>[
      if (downloadedBytes != null && totalBytes != null)
        AppStrings.downloadBarSizeLabel(
          downloadedBytes: downloadedBytes,
          totalBytes: totalBytes,
        ),
      if (bytesPerSecond != null)
        AppStrings.downloadBarSpeedLabel(bytesPerSecond),
      if (etaSeconds != null) AppStrings.downloadBarEtaLabel(etaSeconds),
    ];
  }
}
