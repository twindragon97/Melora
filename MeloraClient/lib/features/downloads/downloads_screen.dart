/// Descargas del móvil, copiada del prototipo (M:L286-321): título, píldora
/// "Saved to your server", grupos con rótulo de color y contador, estado vacío
/// y la nota del servidor al pie.
///
/// `D-34`: cada usuario ve **solo sus propias solicitudes**. La cola real del
/// servidor es global, pero aquí no aparece quién más ha pedido una canción ni
/// cuántos la esperan; esa vista, con atribución, vive en Administración y
/// exige permiso (`D-45`).
///
/// Los grupos siguen el modelo de `D-82`. El prototipo tenía tres —Downloading,
/// Queued, Failed—; se añaden Matching y Needs your pick, que el prototipo no
/// modelaba, y se mantienen **separados** Failed y Needs your pick porque son
/// problemas distintos con acciones distintas. Lo terminado sale de la lista,
/// igual que en el prototipo: un toast lo anuncia y la pista ya está en su
/// sitio.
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
import '../../data/api/downloads_responses.dart';
import '../../domain/track.dart';
import '../../state/download_sync_store.dart';
import '../../state/pause_all_optimism.dart';
import '../../state/server_downloads_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/rotation_highlight.dart';
import '../../ui/rotation_slide.dart';
import '../../ui/download_progress_bar.dart';
import '../../ui/button_size.dart';
import '../../ui/error_state.dart';
import '../../ui/loading_state.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import '../../state/import_sync.dart';
import '../common/page_layout.dart';
import 'active_import_cards.dart';
import 'download_row_support.dart';
import 'pause_all.dart';
import 'queue_rotation.dart';
import 'live_updates_paused.dart';

/// Grupos, en el orden del recorrido de una descarga. `Queued` incluye las
/// filas que aún se están identificando (spec M14 §5).
const List<Availability> _groupOrder = <Availability>[
  Availability.downloading,
  Availability.queued,
  Availability.needsPick,
  Availability.failed,
];

/// Cada fila va al grupo de su `row_state` tal cual (el almacén no recalcula).
List<DownloadListRow> _rowsOfGroup(
  List<DownloadListRow> rows,
  Availability group,
) {
  final Set<DownloadRowState> states = switch (group) {
    Availability.downloading => <DownloadRowState>{
      DownloadRowState.downloading,
    },
    Availability.queued => <DownloadRowState>{
      DownloadRowState.matching,
      DownloadRowState.queued,
    },
    Availability.needsPick => <DownloadRowState>{DownloadRowState.needsPick},
    Availability.failed => <DownloadRowState>{DownloadRowState.failed},
    _ => const <DownloadRowState>{},
  };
  return <DownloadListRow>[
    for (final DownloadListRow row in rows)
      if (states.contains(row.rowState)) row,
  ];
}

class DownloadsScreen extends ConsumerStatefulWidget {
  const DownloadsScreen({super.key});

  @override
  ConsumerState<DownloadsScreen> createState() => _DownloadsScreenState();
}

class _DownloadsScreenState extends ConsumerState<DownloadsScreen>
    with DownloadsVisibilityReporter<DownloadsScreen> {
  @override
  Widget build(BuildContext context) {
    final ServerDownloadsState downloads = ref.watch(serverDownloadsProvider);
    final DownloadSyncState sync = ref.watch(downloadSyncStoreProvider);
    final List<DownloadListRow> rows = ref.watch(displayedDownloadRowsProvider);
    // El almacén con filas manda: una lectura REST descartada por el suelo no
    // marca `isLoaded` y no debe dejar el esqueleto sobre filas ya pintables.
    final bool isLoaded = downloads.isLoaded || sync.hasRowsSnapshot;

    final bool hasActiveImports = ref.watch(
      importSyncProvider.select((ImportSyncState s) => s.active.isNotEmpty),
    );

    final List<Widget> content = <Widget>[
      if (hasActiveImports) const ActiveImportCards(shell: MeloraShell.mobile),
      if (!isLoaded && !downloads.hasError)
        const LoadingState(lineCount: 5)
      else if (!isLoaded)
        ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.homeLoadError,
          shell: MeloraShell.mobile,
          onRetry: () => ref.read(serverDownloadsProvider.notifier).refresh(),
        )
      else ...<Widget>[
        if (downloads.hasError) const _RefreshErrorNote(),
        if (rows.isEmpty)
          const _Empty()
        else
          for (final Availability group in _groupOrder)
            if (_rowsOfGroup(rows, group).isNotEmpty)
              _Group(availability: group, rows: _rowsOfGroup(rows, group)),
        const _ServerNote(),
      ],
    ];

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: ListView(
          padding: const EdgeInsets.fromLTRB(
            pageSideGap,
            pageTopGap,
            pageSideGap,
            pageBottomGap,
          ),
          children: <Widget>[
            const LiveUpdatesPausedNote(),
            Row(
              children: <Widget>[
                Expanded(
                  child: Text(
                    AppStrings.downloadsTitle,
                    style: AppTypography.screenTitle(MeloraShell.mobile),
                  ),
                ),
                const PauseAllButton(shell: MeloraShell.mobile),
              ],
            ),
            const SizedBox(height: 11),
            const Align(alignment: Alignment.centerLeft, child: _ServerChip()),
            for (final Widget widget in content) ...<Widget>[
              const SizedBox(height: 22),
              widget,
            ],
          ],
        ),
      ),
    );
  }
}

/// Aviso no bloqueante: la lista de debajo es la última que llegó.
class _RefreshErrorNote extends StatelessWidget {
  const _RefreshErrorNote();

  @override
  Widget build(BuildContext context) {
    return Text(
      AppStrings.downloadsRefreshError,
      style: AppTypography.caption,
    );
  }
}

/// Píldora azul "Saved to your server, not your phone" (M:L290-293).
class _ServerChip extends StatelessWidget {
  const _ServerChip();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 8),
      decoration: BoxDecoration(
        color: AppColors.tint(AppColors.blue, 0.1),
        borderRadius: BorderRadius.circular(99),
        border: Border.all(color: AppColors.tint(AppColors.blue, 0.22)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: 7,
            height: 7,
            decoration: BoxDecoration(
              color: AppColors.blueLight,
              shape: BoxShape.circle,
              boxShadow: <BoxShadow>[
                BoxShadow(color: AppColors.blue, blurRadius: 10),
              ],
            ),
          ),
          const SizedBox(width: 9),
          Text(
            AppStrings.savedToServerNotYourDevice(MeloraShell.mobile),
            style: AppTypography.chip.copyWith(
              fontSize: 12,
              color: AppColors.blueLight,
            ),
          ),
        ],
      ),
    );
  }
}

/// Grupo de descargas (M:L305-315): rótulo en mayúsculas del color del estado,
/// contador a la derecha y las filas.
class _Group extends StatelessWidget {
  const _Group({required this.availability, required this.rows});

  final Availability availability;
  final List<DownloadListRow> rows;

  @override
  Widget build(BuildContext context) {
    final Color color = AppColors.colorForAvailability(availability);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Row(
          crossAxisAlignment: CrossAxisAlignment.baseline,
          textBaseline: TextBaseline.alphabetic,
          children: <Widget>[
            Expanded(
              child: Text(
                AppStrings.availabilityLabel(
                  availability,
                  MeloraShell.mobile,
                ).toUpperCase(),
                style: AppTypography.stateOverline.copyWith(color: color),
              ),
            ),
            Text(
              '${rows.length}',
              style: AppTypography.chip.copyWith(
                fontSize: 12,
                color: AppColors.textFaint,
              ),
            ),
          ],
        ),
        const SizedBox(height: 6),
        for (final DownloadListRow row in rows)
          RotationSlide(
            key: ValueKey<String>(row.key),
            rowKey: row.key,
            child: RotationHighlight(
              highlightKey: row.key,
              borderRadius: 14,
              child: _DownloadRow(row: row),
            ),
          ),
      ],
    );
  }
}

/// Fila del servidor: portada de relleno (aún no hay carátula), título y
/// artistas del `display_snapshot`, y a la derecha lo que el estado permite.
class _DownloadRow extends ConsumerWidget {
  const _DownloadRow({required this.row});

  final DownloadListRow row;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Availability availability = availabilityOfRow(row);
    final Color stateColor = AppColors.colorForAvailability(availability);
    final String subtitle = downloadRowSubtitle(row);
    final bool isNeedsPick = row.rowState == DownloadRowState.needsPick;
    final bool isBusy = watchDownloadRowBusy(ref, row);
    final String? waitLabel = downloadRowWaitLabel(row);
    final String? positionLabel = downloadRowQueuePositionLabel(row);

    return Material(
      type: MaterialType.transparency,
      child: InkWell(
        onTap: isNeedsPick && row.resolutionId != null
            ? () => openDownloadRowPick(context, ref, row)
            : isDownloadRowRotatable(row)
            ? () => rotateDownloadRow(context, row)
            : null,
        borderRadius: BorderRadius.circular(14),
        hoverColor: AppColors.veil(0x0B),
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 62),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 9),
            child: Row(
              children: <Widget>[
                downloadRowCover(
                  row,
                  size: 48,
                  radius: BorderRadius.circular(11),
                  initialsFontSize: 15,
                  gloss: CoverGloss.row,
                  dimmed: availability == Availability.failed,
                ),
                const SizedBox(width: 13),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: <Widget>[
                      Text(
                        downloadRowTitle(row),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: AppTypography.rowTitle,
                      ),
                      if (subtitle.isNotEmpty) ...<Widget>[
                        const SizedBox(height: 4),
                        Text(
                          subtitle,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppTypography.rowSubtitle,
                        ),
                      ],
                      const SizedBox(height: 4),
                      Row(
                        children: <Widget>[
                          Container(
                            width: 5,
                            height: 5,
                            decoration: BoxDecoration(
                              color: stateColor,
                              shape: BoxShape.circle,
                            ),
                          ),
                          const SizedBox(width: 5),
                          Flexible(
                            child: Text(
                              AppStrings.availabilityLabel(
                                availability,
                                MeloraShell.mobile,
                              ),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: AppTypography.statusLabel.copyWith(
                                color: stateColor,
                              ),
                            ),
                          ),
                        ],
                      ),
                      if (waitLabel != null) ...<Widget>[
                        const SizedBox(height: 4),
                        Text(
                          waitLabel,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: AppTypography.rowSubtitle,
                        ),
                      ],
                      if (availability == Availability.downloading &&
                          !isPausedByYou(row)) ...<Widget>[
                        const SizedBox(height: 6),
                        DownloadProgressBar(
                          fraction: determinateProgress(row),
                          height: 4,
                          trackColor: AppColors.veil(0x17),
                          gradient: AppGradients.progressCyan,
                        ),
                      ],
                    ],
                  ),
                ),
                const SizedBox(width: 10),
                if (positionLabel != null)
                  Text(positionLabel, style: AppTypography.rowTrailing),
                if (availability == Availability.downloading &&
                    determinateProgress(row) != null)
                  Text(
                    '${(determinateProgress(row)! * 100).round()}%',
                    style: AppTypography.rowTrailing,
                  ),
                if (isNeedsPick && row.resolutionId != null)
                  _RowPill(
                    label: AppStrings.rowActionChoose,
                    color: AppColors.violet,
                    onTap: () => openDownloadRowPick(context, ref, row),
                  ),
                if (row.canRetry)
                  _RowPill(
                    label: AppStrings.actionRetryDownload,
                    color: AppColors.error.withValues(alpha: 0.9),
                    onTap: isBusy
                        ? null
                        : () => runDownloadRowAction(
                            context,
                            ref,
                            row,
                            (ServerDownloadsController c) => c.retry(row),
                          ),
                  ),
                if (row.canCancel)
                  IconButton(
                    onPressed: isBusy
                        ? null
                        : () => runDownloadRowAction(
                            context,
                            ref,
                            row,
                            (ServerDownloadsController c) => c.cancel(row),
                          ),
                    icon: Icon(
                      Icons.close_rounded,
                      size: 18,
                      color: AppColors.textMuted,
                    ),
                    visualDensity: VisualDensity.compact,
                    tooltip: AppStrings.downloadsCancelRequest,
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _RowPill extends StatelessWidget {
  const _RowPill({required this.label, required this.color, this.onTap});

  final String label;
  final Color color;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        height: 32,
        padding: const EdgeInsets.symmetric(horizontal: 13),
        decoration: BoxDecoration(
          color: color,
          borderRadius: BorderRadius.circular(99),
        ),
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

/// Estado vacío de Descargas (M:L295-304): cuadrado de 104 px con degradado y
/// un cuadrado discontinuo dentro, título, explicación y "Find music".
class _Empty extends StatelessWidget {
  const _Empty();

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 34),
      child: Column(
        children: <Widget>[
          Container(
            width: 104,
            height: 104,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              gradient: AppGradients.emptyDownloads,
              borderRadius: BorderRadius.circular(30),
            ),
            child: CustomPaint(
              size: const Size(42, 42),
              painter: DashedSquarePainter(color: AppColors.veil(0x4D)),
            ),
          ),
          const SizedBox(height: 13),
          Text(
            AppStrings.downloadsEmpty,
            style: AppTypography.sheetTitle,
          ),
          const SizedBox(height: 13),
          ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 250),
            child: Text(
              AppStrings.downloadsEmptySub,
              textAlign: TextAlign.center,
              style: AppTypography.body,
            ),
          ),
          const SizedBox(height: 19),
          PrimaryButton(
            label: AppStrings.downloadsFindMusic,
            size: ButtonSize.pill,
            cyan: true,
            shell: MeloraShell.mobile,
            onPressed: () => context.go(Routes.search),
          ),
        ],
      ),
    );
  }
}

/// Cuadrado de 42 px con borde discontinuo de 2 px y radio 14 (M:L298).
///
/// El color entra como campo y se compara en [shouldRepaint]: si se leyera de
/// `AppColors` dentro de [paint], un cambio de tema no repintaría el cuadrado.
@visibleForTesting
class DashedSquarePainter extends CustomPainter {
  const DashedSquarePainter({required this.color});

  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final Paint paint = Paint()
      ..color = color
      ..strokeWidth = 2
      ..style = PaintingStyle.stroke;
    final Path path = Path()
      ..addRRect(
        RRect.fromRectAndRadius(Offset.zero & size, const Radius.circular(14)),
      );
    for (final PathMetric metric in path.computeMetrics()) {
      double distance = 0;
      while (distance < metric.length) {
        canvas.drawPath(metric.extractPath(distance, distance + 5), paint);
        distance += 9;
      }
    }
  }

  @override
  bool shouldRepaint(covariant DashedSquarePainter oldDelegate) =>
      oldDelegate.color != color;
}

/// Nota del servidor al pie (M:L316-319).
class _ServerNote extends StatelessWidget {
  const _ServerNote();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(15),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            AppStrings.downloadsServerNote,
            style: AppTypography.cardTitle.copyWith(height: 1.2),
          ),
          const SizedBox(height: 7),
          Text(
            AppStrings.downloadsServerNoteSub,
            style: AppTypography.caption,
          ),
        ],
      ),
    );
  }
}
