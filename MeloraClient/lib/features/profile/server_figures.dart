/// Cifras de la tarjeta del servidor.
///
/// Salen únicamente de `GET /server/stats`: ninguna cifra viene del mock. Las
/// ve cualquier usuario. Móvil y escritorio comparten el modelo y la
/// fila de cifras; cada shell pinta su propia tarjeta y sus textos de error.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/server_stats_repository.dart';
import '../../ui/strings/app_strings.dart';

enum ServerCardPhase { loading, ready, failed }

/// Una cifra. `value` nulo = esqueleto (nunca «0» mientras carga); `label`
/// nulo = esqueleto del rótulo (solo el móvil lo esquematiza).
class ServerFigure {
  const ServerFigure({
    required this.value,
    required this.label,
    this.isMuted = false,
    this.isCompact = false,
  });

  final String? value;
  final String? label;

  /// «—» y «No music yet» van en gris.
  final bool isMuted;

  /// «No music yet» del escritorio, en 15 px en vez de 17.
  final bool isCompact;
}

class ServerCardView {
  const ServerCardView({
    required this.phase,
    required this.versionLabel,
    required this.figures,
  });

  final ServerCardPhase phase;

  /// `null` = sin línea de versión (en carga el móvil pinta un esqueleto).
  final String? versionLabel;
  final List<ServerFigure> figures;
}

/// Cifras y versión de la tarjeta según la fase: carga (esqueleto), fallo
/// (guiones en gris) o estadísticas aplicadas, con o sin datos de disco.
ServerCardView buildServerCardView(
  AsyncValue<ServerStatsResult> result, {
  required bool isDesktop,
}) {
  // `isLoading` primero: al reintentar, Riverpod conserva el valor anterior y
  // sin esto el fallo seguiría pintado en vez del esqueleto.
  if (result.isLoading) {
    return ServerCardView(
      phase: ServerCardPhase.loading,
      versionLabel: null,
      figures: <ServerFigure>[
        ServerFigure(
          value: null,
          label: isDesktop ? AppStrings.profileStatTracks : null,
        ),
        ServerFigure(
          value: null,
          label: isDesktop ? AppStrings.profileStatAlbums : null,
        ),
        ServerFigure(
          value: null,
          label: isDesktop ? AppStrings.serverCardUsedOf('…') : null,
        ),
      ],
    );
  }
  final ServerStatsResult? loaded = result.value;
  if (loaded is! ServerStatsApplied) {
    const String dash = AppStrings.serverCardUnknown;
    return ServerCardView(
      phase: ServerCardPhase.failed,
      versionLabel: isDesktop ? null : AppStrings.serverCardVersion(dash),
      figures: <ServerFigure>[
        ServerFigure(
          value: dash,
          label: AppStrings.profileStatTracks,
          isMuted: true,
        ),
        ServerFigure(
          value: dash,
          label: AppStrings.profileStatAlbums,
          isMuted: true,
        ),
        ServerFigure(
          value: dash,
          label: isDesktop
              ? AppStrings.profileStatOnDisk
              : AppStrings.serverCardUsedOf(dash),
          isMuted: true,
        ),
      ],
    );
  }
  final ServerStats stats = loaded.stats;
  final ServerDisk? disk = stats.disk;
  final ServerFigure diskFigure = disk == null
      ? ServerFigure(
          value: AppStrings.serverCardUnknown,
          label: isDesktop
              ? AppStrings.profileStatOnDisk
              : AppStrings.serverCardUsedOf(AppStrings.serverCardUnknown),
          isMuted: true,
        )
      : ServerFigure(
          value: AppStrings.serverCardDiskBytes(disk.usedBytes),
          label: AppStrings.serverCardUsedOf(
            AppStrings.serverCardDiskBytes(disk.totalBytes),
          ),
        );
  return ServerCardView(
    phase: ServerCardPhase.ready,
    versionLabel: AppStrings.serverCardVersion(stats.serverVersion),
    figures: stats.trackCount == 0
        ? <ServerFigure>[
            ServerFigure(
              value: AppStrings.serverCardNoMusic,
              label: isDesktop
                  ? AppStrings.serverCardNoMusicDesktopHint
                  : AppStrings.serverCardNoMusicMobileHint,
              isMuted: true,
              isCompact: isDesktop,
            ),
            diskFigure,
          ]
        : <ServerFigure>[
            ServerFigure(
              value: AppStrings.compactCount(stats.trackCount),
              label: AppStrings.profileStatTracks,
            ),
            ServerFigure(
              value: AppStrings.compactCount(stats.albumCount),
              label: AppStrings.profileStatAlbums,
            ),
            diskFigure,
          ],
  );
}

/// Barra gris de esqueleto. Quieta a propósito: no hay animación que parar con
/// `disableAnimations`/`reduceMotion`.
class ServerSkeletonBar extends StatelessWidget {
  const ServerSkeletonBar({
    super.key,
    required this.width,
    required this.height,
  });

  final double width;
  final double height;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: width,
      height: height,
      decoration: BoxDecoration(
        color: AppColors.cardBorder,
        borderRadius: BorderRadius.circular(4),
      ),
    );
  }
}

/// La fila de cifras, igual en las dos tarjetas.
class ServerFiguresRow extends StatelessWidget {
  const ServerFiguresRow({
    super.key,
    required this.view,
    required this.labelFontSize,
  });

  final ServerCardView view;
  final double labelFontSize;

  static const List<double> _valueWidths = <double>[58, 34, 52];
  static const List<double> _labelWidths = <double>[38, 38, 72];

  @override
  Widget build(BuildContext context) {
    // `Wrap` y no `Row`: «No music yet» con su rótulo no cabe en una línea en
    // un móvil estrecho.
    final Wrap row = Wrap(
      spacing: 22,
      runSpacing: 10,
      children: <Widget>[
        for (int i = 0; i < view.figures.length; i++)
          _column(view.figures[i], i),
      ],
    );
    if (view.phase != ServerCardPhase.loading) {
      return row;
    }
    // Una sola etiqueta para el esqueleto entero, en vez de tres barras mudas.
    return Semantics(
      label: AppStrings.serverCardLoading,
      container: true,
      child: ExcludeSemantics(child: row),
    );
  }

  Widget _column(ServerFigure figure, int index) {
    final String? value = figure.value;
    final String? label = figure.label;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        if (value == null)
          ServerSkeletonBar(width: _valueWidths[index], height: 19)
        else
          Text(
            value,
            style: AppTypography.sectionTitle.copyWith(
              fontSize: figure.isCompact ? 15 : 17,
              fontWeight: FontWeight.w800,
              letterSpacing: 0,
              color: figure.isMuted ? AppColors.textSecondary : null,
            ),
          ),
        const SizedBox(height: 3),
        if (label == null)
          ServerSkeletonBar(width: _labelWidths[index], height: 11)
        else
          Text(
            label,
            style: AppTypography.caption.copyWith(fontSize: labelFontSize),
          ),
      ],
    );
  }
}
