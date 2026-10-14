/// Descargas de escritorio, copiada del prototipo (D:L343-421): título con la
/// línea "Saved to your server", cifras, grupos por estado en tarjetas y la
/// nota del servidor.
///
/// `D-34`: cada usuario ve **solo sus propias solicitudes**. Los grupos siguen
/// `D-82`: Failed y Needs your pick van separados porque se resuelven con
/// acciones distintas. ✕ retira la solicitud del usuario.
///
/// Diferencias con el prototipo, por decisión:
/// - Sin "Pause all" ni "Clear finished": no hay una pausa por usuario (pausar
///   la cola del servidor es de Administración) y lo terminado ya sale de la
///   lista solo. Un botón sin función real no se enseña.
/// - Sin la cifra "Server free space": el servidor no informa de la capacidad
///   del disco. En su lugar, las fallidas.
library;

import 'dart:ui' show PathMetric;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/download.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../state/downloads_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/error_state.dart';
import '../../ui/hoverable.dart';
import '../../ui/loading_state.dart';
import '../../ui/state_chip.dart';
import '../../ui/strings/app_strings.dart';
import '../common/desktop_page.dart';
import '../common/track_items.dart';
import '../detail/desktop_track_menu.dart';
import '../detail/detail_scaffold.dart' show handleTrackAction;

const List<Availability> _groupOrder = <Availability>[
  Availability.downloading,
  Availability.matching,
  Availability.queued,
  Availability.needsPick,
  Availability.failed,
];

class DesktopDownloadsScreen extends ConsumerWidget {
  const DesktopDownloadsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SectionLoadState loadState = ref
        .watch(uiFlagsControllerProvider)
        .downloadsState;
    final DownloadsState downloads = ref.watch(downloadsControllerProvider);
    final List<TrackListItem> items = loadState == SectionLoadState.empty
        ? const <TrackListItem>[]
        : watchTrackItems(
            ref,
            <String>{
              for (final DownloadRequest request in downloads.requests)
                request.trackId,
            }.toList(),
          );

    int count(Availability availability) =>
        items.where((TrackListItem i) => i.availability == availability).length;
    final double bytesPerSecond = items
        .where((TrackListItem i) => i.availability == Availability.downloading)
        .fold<double>(
          0,
          (double sum, TrackListItem i) =>
              sum + (i.downloadProgress?.bytesPerSecond ?? 0),
        );

    final List<Widget> content = switch (loadState) {
      SectionLoadState.loading => const <Widget>[LoadingState(lineCount: 6)],
      SectionLoadState.error => <Widget>[
        ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.homeLoadError,
          shell: MeloraShell.desktop,
          onRetry: () => ref
              .read(uiFlagsControllerProvider.notifier)
              .setDownloadsState(SectionLoadState.normal),
        ),
      ],
      SectionLoadState.empty || SectionLoadState.normal => <Widget>[
        DesktopGrid(
          minTileWidth: 180,
          children: <Widget>[
            _Stat(
              label: AppStrings.availabilityLabel(
                Availability.downloading,
                MeloraShell.desktop,
              ),
              value: '${count(Availability.downloading)}',
              color: AppColors.blueLight,
            ),
            _Stat(
              label: AppStrings.availabilityLabel(
                Availability.queued,
                MeloraShell.desktop,
              ),
              value: '${count(Availability.queued)}',
              color: AppColors.warning,
            ),
            _Stat(
              label: AppStrings.desktopDownloadsSpeed,
              value: bytesPerSecond == 0
                  ? '—'
                  : AppStrings.downloadBarSpeedLabel(bytesPerSecond),
              color: AppColors.textPrimary,
            ),
            _Stat(
              label: AppStrings.availabilityLabel(
                Availability.failed,
                MeloraShell.desktop,
              ),
              value: '${count(Availability.failed)}',
              color: AppColors.errorSoft,
            ),
          ],
        ),
        if (items.isEmpty)
          const _Empty()
        else
          for (final Availability availability in _groupOrder)
            if (count(availability) > 0)
              _Group(
                availability: availability,
                items: <TrackListItem>[
                  for (final TrackListItem item in items)
                    if (item.availability == availability) item,
                ],
              ),
        const _ServerNote(),
      ],
    };

    return DesktopPage(
      gap: 24,
      children: <Widget>[
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(
              AppStrings.downloadsTitle,
              style: AppTypography.desktopPageTitle.copyWith(
                fontSize: 28,
                letterSpacing: -1,
              ),
            ),
            const SizedBox(height: 8),
            Row(
              children: <Widget>[
                Container(
                  width: 7,
                  height: 7,
                  decoration: const BoxDecoration(
                    color: AppColors.blueLight,
                    shape: BoxShape.circle,
                    boxShadow: <BoxShadow>[
                      BoxShadow(color: AppColors.blue, blurRadius: 9),
                    ],
                  ),
                ),
                const SizedBox(width: 9),
                Text(
                  AppStrings.savedToServerNotYourDevice(MeloraShell.desktop),
                  style: AppTypography.chip.copyWith(
                    fontSize: 12.5,
                    color: AppColors.blueLight,
                  ),
                ),
              ],
            ),
          ],
        ),
        ...content,
      ],
    );
  }
}

class _Stat extends StatelessWidget {
  const _Stat({required this.label, required this.value, required this.color});

  final String label;
  final String value;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 17, vertical: 15),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            label.toUpperCase(),
            style: AppTypography.fieldLabel.copyWith(
              fontSize: 10.5,
              letterSpacing: 1.2,
              color: AppColors.textFaint,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            value,
            style: AppTypography.desktopPageTitle.copyWith(
              fontSize: 23,
              letterSpacing: -0.6,
              color: color,
            ),
          ),
        ],
      ),
    );
  }
}

/// Grupo (D:L380-414): rótulo del color del estado, contador y las filas en
/// una tarjeta.
class _Group extends ConsumerWidget {
  const _Group({required this.availability, required this.items});

  final Availability availability;
  final List<TrackListItem> items;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Row(
          crossAxisAlignment: CrossAxisAlignment.baseline,
          textBaseline: TextBaseline.alphabetic,
          children: <Widget>[
            Text(
              AppStrings.availabilityLabel(
                availability,
                MeloraShell.desktop,
              ).toUpperCase(),
              style: AppTypography.overline.copyWith(
                color: AppColors.colorForAvailability(availability),
              ),
            ),
            const SizedBox(width: 10),
            Text(
              '${items.length}',
              style: AppTypography.chip.copyWith(
                fontSize: 12,
                color: AppColors.textFaint,
              ),
            ),
          ],
        ),
        const SizedBox(height: 10),
        Container(
          clipBehavior: Clip.antiAlias,
          decoration: BoxDecoration(
            color: const Color(0xFF0F111E),
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: const Color(0x0FFFFFFF)),
          ),
          child: Column(
            children: <Widget>[
              for (int i = 0; i < items.length; i++)
                _DownloadRow(
                  item: items[i],
                  queuePosition: availability == Availability.queued
                      ? i + 1
                      : null,
                  showDivider: i != items.length - 1,
                ),
            ],
          ),
        ),
      ],
    );
  }
}

/// Fila de descarga (D:L386-411): título, progreso, estado y acciones.
class _DownloadRow extends ConsumerWidget {
  const _DownloadRow({
    required this.item,
    required this.queuePosition,
    required this.showDivider,
  });

  final TrackListItem item;
  final int? queuePosition;
  final bool showDivider;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Availability availability = item.availability;
    final DownloadProgress? progress = item.downloadProgress;
    final double fraction = availability == Availability.downloading
        ? (progress?.percent ?? 0).clamp(0.0, 1.0)
        : 0;

    final Widget? pill = switch (availability) {
      Availability.failed => _Pill(
        label: AppStrings.actionRetryDownload,
        color: AppColors.error.withValues(alpha: 0.9),
        onTap: () =>
            handleTrackAction(context, ref, item, TrackAction.retryDownload),
      ),
      Availability.needsPick => _Pill(
        label: AppStrings.rowActionChoose,
        color: AppColors.violet,
        onTap: () =>
            handleTrackAction(context, ref, item, TrackAction.choosePick),
      ),
      _ => null,
    };

    return GestureDetector(
      onSecondaryTapUp: (TapUpDetails details) =>
          showDesktopTrackMenu(context, ref, item, details.globalPosition),
      child: Container(
        constraints: const BoxConstraints(minHeight: 64),
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
        decoration: showDivider
            ? const BoxDecoration(
                border: Border(bottom: BorderSide(color: Color(0x0AFFFFFF))),
              )
            : null,
        child: Row(
          children: <Widget>[
            Expanded(
              child: Row(
                children: <Widget>[
                  ArtworkImage(
                    artwork: item.artwork,
                    fallbackText: item.track.artworkFallbackText,
                    size: 42,
                    radius: BorderRadius.circular(9),
                    initialsFontSize: 13,
                    gloss: CoverGloss.none,
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        Text(
                          item.track.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppTypography.rowTitle.copyWith(fontSize: 14),
                        ),
                        const SizedBox(height: 3),
                        Text(
                          item.track.artistName,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppTypography.caption.copyWith(fontSize: 12),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(width: 16),
            SizedBox(
              width: 260,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  ClipRRect(
                    borderRadius: BorderRadius.circular(3),
                    child: Container(
                      height: 5,
                      color: const Color(0x17FFFFFF),
                      alignment: Alignment.centerLeft,
                      child: FractionallySizedBox(
                        alignment: Alignment.centerLeft,
                        widthFactor: fraction,
                        child: DecoratedBox(
                          decoration: BoxDecoration(
                            gradient: AppGradients.progressCyan,
                          ),
                          child: const SizedBox.expand(),
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    _meta(),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.caption.copyWith(
                      fontSize: 11,
                      color: AppColors.textFaint,
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(width: 16),
            SizedBox(
              width: 150,
              child: Align(
                alignment: Alignment.centerLeft,
                child: StateChip(
                  availability: availability,
                  shell: MeloraShell.desktop,
                ),
              ),
            ),
            const SizedBox(width: 16),
            SizedBox(
              width: 130,
              child: Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: <Widget>[
                  if (pill != null) ...<Widget>[pill, const SizedBox(width: 7)],
                  Tooltip(
                    message: AppStrings.downloadsCancelRequest,
                    child: Hoverable(
                      onTap: () => ref
                          .read(downloadsControllerProvider.notifier)
                          .cancelRequest(item.track.id),
                      builder: (bool hovered) => Container(
                        width: 32,
                        height: 32,
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          color: hovered
                              ? AppColors.tint(AppColors.error, 0.2)
                              : const Color(0x0FFFFFFF),
                        ),
                        child: Icon(
                          Icons.close_rounded,
                          size: 13,
                          color: hovered
                              ? AppColors.errorLight
                              : AppColors.textMuted,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  /// Línea bajo la barra. Solo con datos reales: tamaño, velocidad y ETA si
  /// el progreso los trae; si no, qué está pasando.
  String _meta() {
    final DownloadProgress? progress = item.downloadProgress;
    return switch (item.availability) {
      Availability.downloading when progress != null =>
        AppStrings.desktopDownloadRowMeta(progress),
      Availability.queued when queuePosition != null =>
        AppStrings.desktopQueuePosition(queuePosition!),
      _ => AppStrings.availabilityLabel(item.availability, MeloraShell.desktop),
    };
  }
}

class _Pill extends StatelessWidget {
  const _Pill({required this.label, required this.color, required this.onTap});

  final String label;
  final Color color;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Container(
        height: 32,
        padding: const EdgeInsets.symmetric(horizontal: 13),
        decoration: BoxDecoration(
          color: color,
          borderRadius: BorderRadius.circular(99),
        ),
        foregroundDecoration: hovered
            ? BoxDecoration(
                color: const Color(0x1FFFFFFF),
                borderRadius: BorderRadius.circular(99),
              )
            : null,
        child: Center(
          widthFactor: 1,
          child: Text(
            label,
            style: AppTypography.buttonSmall.copyWith(
              fontSize: 11.5,
              color: Colors.white,
            ),
          ),
        ),
      ),
    );
  }
}

/// Vacío (D:L364-373): tarjeta discontinua con el icono y "Find music".
class _Empty extends StatelessWidget {
  const _Empty();

  @override
  Widget build(BuildContext context) {
    return CustomPaint(
      painter: const _DashedBorderPainter(radius: 18),
      child: Container(
        padding: const EdgeInsets.all(50),
        decoration: BoxDecoration(
          color: const Color(0xFF0F111E),
          borderRadius: BorderRadius.circular(18),
        ),
        child: Column(
          children: <Widget>[
            Container(
              width: 92,
              height: 92,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                gradient: AppGradients.emptyDownloads,
                borderRadius: BorderRadius.circular(26),
              ),
              child: const CustomPaint(
                size: Size(38, 38),
                painter: _DashedBorderPainter(radius: 12, dash: 5, width: 2),
              ),
            ),
            const SizedBox(height: 13),
            const Text(
              AppStrings.downloadsEmpty,
              style: AppTypography.sheetTitle,
            ),
            const SizedBox(height: 13),
            ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 340),
              child: Text(
                AppStrings.downloadsEmptySub,
                textAlign: TextAlign.center,
                style: AppTypography.body.copyWith(fontSize: 13),
              ),
            ),
            const SizedBox(height: 17),
            Hoverable(
              onTap: () => context.go(Routes.search),
              builder: (bool hovered) => Container(
                height: 42,
                padding: const EdgeInsets.symmetric(horizontal: 20),
                decoration: BoxDecoration(
                  gradient: AppGradients.ctaCyan,
                  borderRadius: BorderRadius.circular(11),
                ),
                foregroundDecoration: hovered
                    ? BoxDecoration(
                        color: const Color(0x1AFFFFFF),
                        borderRadius: BorderRadius.circular(11),
                      )
                    : null,
                child: Center(
                  widthFactor: 1,
                  child: Text(
                    AppStrings.downloadsFindMusic,
                    style: AppTypography.button.copyWith(
                      fontSize: 13,
                      color: Colors.white,
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Borde discontinuo redondeado.
class _DashedBorderPainter extends CustomPainter {
  const _DashedBorderPainter({
    required this.radius,
    this.dash = 6,
    this.width = 1,
  });

  final double radius;
  final double dash;
  final double width;

  @override
  void paint(Canvas canvas, Size size) {
    final Paint paint = Paint()
      ..color = width > 1 ? const Color(0x4DFFFFFF) : const Color(0x1AFFFFFF)
      ..strokeWidth = width
      ..style = PaintingStyle.stroke;
    final Path path = Path()
      ..addRRect(
        RRect.fromRectAndRadius(Offset.zero & size, Radius.circular(radius)),
      );
    for (final PathMetric metric in path.computeMetrics()) {
      double distance = 0;
      while (distance < metric.length) {
        canvas.drawPath(metric.extractPath(distance, distance + dash), paint);
        distance += dash * 1.8;
      }
    }
  }

  @override
  bool shouldRepaint(covariant _DashedBorderPainter oldDelegate) =>
      oldDelegate.radius != radius ||
      oldDelegate.dash != dash ||
      oldDelegate.width != width;
}

/// Nota del servidor al pie (D:L416-419).
class _ServerNote extends StatelessWidget {
  const _ServerNote();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Text(
            AppStrings.downloadsServerNote,
            style: AppTypography.cardTitle,
          ),
          const SizedBox(height: 6),
          ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 620),
            child: Text(
              AppStrings.downloadsServerNoteSub,
              style: AppTypography.caption.copyWith(height: 1.55),
            ),
          ),
        ],
      ),
    );
  }
}
