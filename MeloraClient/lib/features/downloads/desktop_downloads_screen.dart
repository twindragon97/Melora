/// Descargas de escritorio, copiada del prototipo (D:L343-421): título con la
/// línea "Saved to your server", cifras, grupos por estado en tarjetas y la
/// nota del servidor.
///
/// `D-34`: cada usuario ve **solo sus propias solicitudes**. Los grupos siguen
/// `D-82`: Failed y Needs your pick van separados porque se resuelven con
/// acciones distintas. ✕ retira la solicitud del usuario.
///
/// Diferencias con el prototipo, por decisión:
/// - Sin "Clear finished": lo terminado ya sale de la lista solo. "Pause all"
///   existe desde M15 C3 (D-229).
/// - "Server free space" solo con `server.status.read` (M16 C3). Además de las del
///   prototipo, una quinta tarjeta con las fallidas (D-271).
/// - La barra solo en las filas que descargan (D-271).
library;

import 'dart:async';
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
import '../../data/api/server_storage_repository.dart';
import '../../domain/track.dart';
import '../../domain/user.dart' show Permission;
import '../../state/download_sync_store.dart';
import '../../state/pause_all_optimism.dart';
import '../../state/session_controller.dart';
import '../../state/server_downloads_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/rotation_highlight.dart';
import '../../ui/rotation_slide.dart';
import '../../ui/download_progress_bar.dart';
import '../../ui/error_state.dart';
import '../../ui/hoverable.dart';
import '../../ui/loading_state.dart';
import '../../ui/state_chip.dart';
import '../../ui/strings/app_strings.dart';
import '../../state/import_sync.dart';
import '../common/desktop_page.dart';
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

/// Valor de la tarjeta "Speed" (spec M16 §3): suma de la velocidad de mis
/// filas que descargan; "—" sin filas descargando, con pausa propia o si
/// ninguna trae velocidad.
@visibleForTesting
String downloadsSpeedLabel(List<DownloadListRow> rows) {
  double total = 0;
  bool hasSpeed = false;
  for (final DownloadListRow row in rows) {
    final double? speed = row.speedBps;
    if (row.rowState != DownloadRowState.downloading ||
        isPausedByYou(row) ||
        speed == null) {
      continue;
    }
    total += speed;
    hasSpeed = true;
  }
  return hasSpeed
      ? AppStrings.downloadBarSpeedLabel(total)
      : AppStrings.downloadsSpeedNone;
}

class DesktopDownloadsScreen extends ConsumerStatefulWidget {
  const DesktopDownloadsScreen({super.key});

  @override
  ConsumerState<DesktopDownloadsScreen> createState() =>
      _DesktopDownloadsScreenState();
}

class _DesktopDownloadsScreenState extends ConsumerState<DesktopDownloadsScreen>
    with DownloadsVisibilityReporter<DesktopDownloadsScreen> {
  @override
  Widget build(BuildContext context) {
    final ServerDownloadsState downloads = ref.watch(serverDownloadsProvider);
    final DownloadSyncState sync = ref.watch(downloadSyncStoreProvider);
    final List<DownloadListRow> rows = ref.watch(displayedDownloadRowsProvider);
    // El almacén con filas manda: una lectura REST descartada por el suelo no
    // marca `isLoaded` y no debe dejar el esqueleto sobre filas ya pintables.
    final bool isLoaded = downloads.isLoaded || sync.hasRowsSnapshot;
    final bool canReadServerStatus = ref.watch(
      sessionControllerProvider.select(
        (SessionState session) =>
            session.permissions.contains(Permission.serverStatusRead),
      ),
    );

    final bool hasActiveImports = ref.watch(
      importSyncProvider.select((ImportSyncState s) => s.active.isNotEmpty),
    );

    final List<Widget> content = <Widget>[
      if (!isLoaded && !downloads.hasError)
        const LoadingState(lineCount: 6)
      else if (!isLoaded)
        ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.homeLoadError,
          shell: MeloraShell.desktop,
          onRetry: () => ref.read(serverDownloadsProvider.notifier).refresh(),
        )
      else ...<Widget>[
        if (downloads.hasError)
          Text(
            AppStrings.downloadsRefreshError,
            style: AppTypography.caption,
          ),
        DesktopGrid(
          minTileWidth: 180,
          children: <Widget>[
            _Stat(
              label: AppStrings.availabilityLabel(
                Availability.downloading,
                MeloraShell.desktop,
              ),
              value: '${sync.summary.downloading}',
              color: AppColors.blueLight,
            ),
            _Stat(
              label: AppStrings.availabilityLabel(
                Availability.queued,
                MeloraShell.desktop,
              ),
              value: '${sync.summary.queued + sync.summary.matching}',
              color: AppColors.warning,
            ),
            _Stat(
              label: AppStrings.downloadsSpeedLabel,
              value: downloadsSpeedLabel(rows),
              color: AppColors.textPrimary,
            ),
            if (canReadServerStatus) const _ServerFreeSpaceStat(),
            _Stat(
              label: AppStrings.availabilityLabel(
                Availability.failed,
                MeloraShell.desktop,
              ),
              value: '${sync.summary.failed}',
              color: AppColors.errorSoft,
            ),
          ],
        ),
        if (rows.isEmpty)
          const _Empty()
        else
          for (final Availability group in _groupOrder)
            if (_rowsOfGroup(rows, group).isNotEmpty)
              _Group(availability: group, rows: _rowsOfGroup(rows, group)),
        const _ServerNote(),
      ],
    ];

    return DesktopPage(
      gap: 24,
      children: <Widget>[
        Row(
          crossAxisAlignment: CrossAxisAlignment.end,
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: <Widget>[
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  const LiveUpdatesPausedNote(),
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
                        decoration: BoxDecoration(
                          color: AppColors.blueLight,
                          shape: BoxShape.circle,
                          boxShadow: <BoxShadow>[
                            BoxShadow(color: AppColors.blue, blurRadius: 9),
                          ],
                        ),
                      ),
                      const SizedBox(width: 9),
                      Text(
                        AppStrings.savedToServerNotYourDevice(
                          MeloraShell.desktop,
                        ),
                        style: AppTypography.chip.copyWith(
                          fontSize: 12.5,
                          color: AppColors.blueLight,
                        ),
                      ),
                    ],
                  ),
                ],
              ),
            ),
            const PauseAllButton(shell: MeloraShell.desktop),
          ],
        ),
        if (hasActiveImports)
          const ActiveImportCards(shell: MeloraShell.desktop),
        ...content,
      ],
    );
  }
}

/// Cadencia de la tarjeta «Server free space» (spec M16 §2).
const Duration _freeSpaceRefreshInterval = Duration(seconds: 30);

/// Tarjeta «Server free space». Solo se monta con `server.status.read`, y vive
/// lo que viva la pantalla: al salir se cancela el temporizador. Sin dato o con
/// error enseña «—», sin aviso.
class _ServerFreeSpaceStat extends ConsumerStatefulWidget {
  const _ServerFreeSpaceStat();

  @override
  ConsumerState<_ServerFreeSpaceStat> createState() =>
      _ServerFreeSpaceStatState();
}

class _ServerFreeSpaceStatState extends ConsumerState<_ServerFreeSpaceStat> {
  Timer? _timer;
  int? _freeBytes;

  @override
  void initState() {
    super.initState();
    _timer = Timer.periodic(_freeSpaceRefreshInterval, (_) => _refresh());
    _refresh();
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _refresh() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    final ServerStorageReading? reading = await ref
        .read(serverStorageRepositoryProvider)
        .fetchStorage(baseUrl: baseUrl);
    if (!mounted) {
      return;
    }
    setState(() => _freeBytes = reading?.freeBytes);
  }

  @override
  Widget build(BuildContext context) {
    final int? freeBytes = _freeBytes;
    return _Stat(
      label: AppStrings.downloadsServerFreeSpaceLabel,
      value: freeBytes == null
          ? AppStrings.downloadsSpeedNone
          : AppStrings.serverFreeSpaceBytes(freeBytes),
      color: AppColors.success,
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
class _Group extends StatelessWidget {
  const _Group({required this.availability, required this.rows});

  final Availability availability;
  final List<DownloadListRow> rows;

  @override
  Widget build(BuildContext context) {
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
              '${rows.length}',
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
            color: AppColors.surfaceSunken,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: AppColors.veil(0x0F)),
          ),
          child: Column(
            children: <Widget>[
              for (int i = 0; i < rows.length; i++)
                RotationSlide(
                  key: ValueKey<String>(rows[i].key),
                  rowKey: rows[i].key,
                  child: RotationHighlight(
                    highlightKey: rows[i].key,
                    borderRadius: 0,
                    child: _DownloadRow(
                      row: rows[i],
                      showDivider: i != rows.length - 1,
                    ),
                  ),
                ),
            ],
          ),
        ),
      ],
    );
  }
}

/// Fila de descarga (D:L386-411): título, progreso, estado y acciones. Sale
/// de una fila del servidor; sin carátula todavía, con la de relleno.
class _DownloadRow extends ConsumerWidget {
  const _DownloadRow({required this.row, required this.showDivider});

  final DownloadListRow row;
  final bool showDivider;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Availability availability = availabilityOfRow(row);
    final double? fraction = availability == Availability.downloading
        ? determinateProgress(row)
        : 0;
    final String subtitle = downloadRowSubtitle(row);
    final bool isBusy = watchDownloadRowBusy(ref, row);
    final String? positionLabel = downloadRowQueuePositionLabel(row);

    final Widget? pill = switch (row.rowState) {
      DownloadRowState.failed when row.canRetry => _Pill(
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
      DownloadRowState.needsPick when row.resolutionId != null => _Pill(
        label: AppStrings.rowActionChoose,
        color: AppColors.violet,
        onTap: () => openDownloadRowPick(context, ref, row),
      ),
      _ => null,
    };

    final Widget content = Container(
      constraints: const BoxConstraints(minHeight: 64),
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
      decoration: showDivider
          ? BoxDecoration(
              border: Border(bottom: BorderSide(color: AppColors.veil(0x0A))),
            )
          : null,
      child: Row(
        children: <Widget>[
          Expanded(
            child: Row(
              children: <Widget>[
                downloadRowCover(
                  row,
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
                        downloadRowTitle(row),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: AppTypography.rowTitle.copyWith(fontSize: 14),
                      ),
                      if (subtitle.isNotEmpty) ...<Widget>[
                        const SizedBox(height: 3),
                        Text(
                          subtitle,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppTypography.caption.copyWith(fontSize: 12),
                        ),
                      ],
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
                if (availability == Availability.downloading &&
                    !isPausedByYou(row)) ...<Widget>[
                  DownloadProgressBar(
                    fraction: fraction,
                    height: 5,
                    trackColor: AppColors.veil(0x17),
                    gradient: AppGradients.progressCyan,
                  ),
                  const SizedBox(height: 6),
                ],
                Text(
                  _meta(),
                  maxLines: 2,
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
            width: 172,
            child: Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: <Widget>[
                if (positionLabel != null) ...<Widget>[
                  Text(positionLabel, style: AppTypography.rowTrailing),
                  const SizedBox(width: 10),
                ],
                if (pill != null) ...<Widget>[pill, const SizedBox(width: 7)],
                if (row.canCancel)
                  Tooltip(
                    message: AppStrings.downloadsCancelRequest,
                    child: Hoverable(
                      onTap: isBusy
                          ? null
                          : () => runDownloadRowAction(
                              context,
                              ref,
                              row,
                              (ServerDownloadsController c) => c.cancel(row),
                            ),
                      builder: (bool hovered) => Container(
                        width: 32,
                        height: 32,
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          color: hovered
                              ? AppColors.tint(AppColors.error, 0.2)
                              : AppColors.veil(0x0F),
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
    );
    if (!isDownloadRowRotatable(row)) {
      return content;
    }
    return Material(
      type: MaterialType.transparency,
      child: InkWell(
        onTap: () => rotateDownloadRow(context, row),
        child: content,
      ),
    );
  }

  /// Línea bajo la barra. Solo con datos reales: tamaño, velocidad y ETA si
  /// el servidor los manda; si no, el porcentaje o qué está pasando.
  String _meta() {
    final Availability availability = availabilityOfRow(row);
    if (isPausedByYou(row)) {
      return downloadRowWaitLabel(row)!;
    }
    if (availability == Availability.downloading) {
      return AppStrings.desktopDownloadRowMeta(downloadProgressOfRow(row)) ??
          AppStrings.availabilityLabel(availability, MeloraShell.desktop);
    }
    return downloadRowWaitLabel(row) ??
        AppStrings.availabilityLabel(availability, MeloraShell.desktop);
  }
}

class _Pill extends StatelessWidget {
  const _Pill({required this.label, required this.color, this.onTap});

  final String label;
  final Color color;
  final VoidCallback? onTap;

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
      painter: _DashedBorderPainter(radius: 18, color: AppColors.veil(0x1A)),
      child: Container(
        padding: const EdgeInsets.all(50),
        decoration: BoxDecoration(
          color: AppColors.surfaceSunken,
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
              child: CustomPaint(
                size: const Size(38, 38),
                painter: _DashedBorderPainter(
                  radius: 12,
                  color: AppColors.veil(0x4D),
                  dash: 5,
                  width: 2,
                ),
              ),
            ),
            const SizedBox(height: 13),
            Text(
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
    required this.color,
    this.dash = 6,
    this.width = 1,
  });

  final double radius;
  final Color color;
  final double dash;
  final double width;

  @override
  void paint(Canvas canvas, Size size) {
    final Paint paint = Paint()
      ..color = color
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
      oldDelegate.color != color ||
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
          Text(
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
