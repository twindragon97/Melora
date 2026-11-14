/// «Duplicates» en escritorio (M24d C4, maqueta `docs/design/m24d-desktop.html`
/// D02a-f): tabla A | B con un par por fila, la señal como chip con texto y
/// «Compare» / «⋯» por fila. Con un par abierto la página pasa a dos paneles
/// (D02f): la lista compacta a la izquierda y el panel de comparar a la derecha,
/// sin cambiar de pantalla.
///
/// El panel de comparar (D03) llega en C5: se engancha con [compareBuilder].
/// Sin él, el panel muestra el par y «Not available yet».
///
/// Las reglas (descarte reversible, «Undo» de 5 s, marcas, paginación) son las
/// de `AdminDuplicatesController`; esta pieza solo las dispone. La sección
/// «Dismissed (n)» con «Restore» (D02g) no está aquí.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_duplicates_repository.dart';
import '../../state/admin_duplicates.dart';
import '../../ui/artwork_image.dart';
import '../../ui/hoverable.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';
import 'admin_duplicates_shared.dart';
import 'admin_merge_history_view.dart';
import 'admin_server_hub.dart' show ServerBreadcrumb;

const double _loadMoreExtent = 400;
const double _compactListWidth = 400;
const double _signalColumnWidth = 190;
const double _actionsColumnWidth = 150;
const double _columnGap = 16;

/// Dibuja el panel derecho del par abierto. [close] lo cierra.
typedef DuplicateComparePanelBuilder =
    Widget Function(
      BuildContext context,
      DuplicatePair pair,
      VoidCallback close,
    );

class AdminDuplicatesDesktopView extends ConsumerStatefulWidget {
  const AdminDuplicatesDesktopView({
    this.compareBuilder,
    this.onOpenHistory,
    super.key,
  });

  /// Gancho de D03 (C5). `null`: panel provisional.
  final DuplicateComparePanelBuilder? compareBuilder;

  /// Lleva a 05. `null`: abre `AdminMergeHistoryView` (disposición móvil hasta
  /// que escritorio tenga la suya).
  final VoidCallback? onOpenHistory;

  @override
  ConsumerState<AdminDuplicatesDesktopView> createState() =>
      _AdminDuplicatesDesktopViewState();
}

class _AdminDuplicatesDesktopViewState
    extends ConsumerState<AdminDuplicatesDesktopView> {
  String? _openKey;

  void _open(DuplicatePair pair) => setState(() => _openKey = pair.pairKey);

  void _close() => setState(() => _openKey = null);

  void _toggle(DuplicatePair pair) =>
      _openKey == pair.pairKey ? _close() : _open(pair);

  void _openHistory() {
    final VoidCallback? handler = widget.onOpenHistory;
    if (handler != null) {
      handler();
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (BuildContext _) => const AdminMergeHistoryView(),
      ),
    );
  }

  bool _onScroll(ScrollNotification notification) {
    if (notification.metrics.extentAfter < _loadMoreExtent) {
      ref.read(adminDuplicatesProvider.notifier).loadMore();
    }
    return false;
  }

  @override
  Widget build(BuildContext context) {
    final DuplicatesState state = ref.watch(adminDuplicatesProvider);
    final AdminDuplicatesController controller = ref.read(
      adminDuplicatesProvider.notifier,
    );
    final DuplicatesPhase phase = duplicatesPhase(state);
    final DuplicatePair? open = _openPair(state);

    final Widget body = switch (phase) {
      DuplicatesPhase.loading => const _Skeleton(),
      DuplicatesPhase.failed => _LoadFailed(onTryAgain: controller.refresh),
      DuplicatesPhase.empty => const _EmptyCard(),
      DuplicatesPhase.list =>
        open == null
            ? _Table(state: state, controller: controller, onCompare: _open)
            : _Split(
                state: state,
                controller: controller,
                open: open,
                onSelect: _toggle,
                panel: _panel(state, controller, open),
              ),
    };

    return Stack(
      children: <Widget>[
        NotificationListener<ScrollNotification>(
          onNotification: _onScroll,
          child: SubPage(
            title: AppStrings.duplicatesTitle,
            isAdmin: true,
            desktopBreadcrumb: const ServerBreadcrumb(),
            desktopHeaderAction: _Pill(
              label: AppStrings.duplicatesMergeHistory,
              onTap: _openHistory,
            ),
            children: <Widget>[
              _Segments(
                count: phase == DuplicatesPhase.list ? state.total : null,
              ),
              if (phase == DuplicatesPhase.list && state.pairChanged)
                const _Note(
                  title: AppStrings.duplicatesPairChangedTitle,
                  body: AppStrings.duplicatesPairChangedBody,
                ),
              if (phase == DuplicatesPhase.list && state.hasStaleNotice)
                const _Note(
                  title: AppStrings.mergeStaleTitle,
                  body: AppStrings.mergeStaleBody,
                ),
              body,
              if (phase == DuplicatesPhase.list && state.isLoadingMore)
                const _Skeleton(rows: 1),
              if (phase == DuplicatesPhase.list && state.pairChanged)
                _SecondaryButton(
                  label: AppStrings.duplicatesRefresh,
                  onTap: controller.refresh,
                ),
            ],
          ),
        ),
        if (state.undoable != null)
          Positioned(
            left: 0,
            right: 0,
            bottom: 22,
            child: Center(
              child: DuplicateUndoNotice(
                key: ValueKey<String>(state.undoable!.pairKey),
                compact: true,
                onUndo: controller.undo,
              ),
            ),
          ),
      ],
    );
  }

  /// El par abierto, si sigue en la lista y no está saliendo.
  DuplicatePair? _openPair(DuplicatesState state) {
    for (final DuplicatePair pair in state.pairs) {
      if (pair.pairKey == _openKey && !state.leaving.contains(pair.pairKey)) {
        return pair;
      }
    }
    return null;
  }

  Widget _panel(
    DuplicatesState state,
    AdminDuplicatesController controller,
    DuplicatePair open,
  ) {
    if (state.marks[open.pairKey] == DuplicateMark.changed) {
      return _PairUnavailablePanel(onRefresh: controller.refresh);
    }
    final DuplicateComparePanelBuilder? builder = widget.compareBuilder;
    if (builder != null) {
      return builder(context, open, _close);
    }
    return _PlaceholderPanel(pair: open);
  }
}

String _length(int milliseconds) {
  final int seconds = (milliseconds / 1000).round();
  return '${seconds ~/ 60}:${(seconds % 60).toString().padLeft(2, '0')}';
}

/// «= Same title · same artist · Δ 0:01»: símbolo y palabras, nunca solo color.
String _signalText(DuplicatePair pair) {
  final int? delta = pair.signals.isEmpty
      ? null
      : pair.signals.first.durationDeltaMs;
  return delta == null ? '' : '= ${AppStrings.duplicatesSignal(delta)}';
}

class _Pill extends StatelessWidget {
  const _Pill({required this.label, required this.onTap, this.child});

  final String label;
  final VoidCallback? onTap;
  final Widget? child;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      enabled: onTap != null,
      label: label,
      child: Hoverable(
        onTap: onTap,
        builder: (bool hovered) => Container(
          height: 32,
          padding: const EdgeInsets.symmetric(horizontal: 13),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: hovered ? AppColors.ghostFillStrong : AppColors.ghostFill,
            borderRadius: BorderRadius.circular(99),
          ),
          child: ExcludeSemantics(
            child:
                child ??
                Text(
                  label,
                  style: AppTypography.chip.copyWith(
                    fontSize: 11.5,
                    color: AppColors.textSecondary,
                  ),
                ),
          ),
        ),
      ),
    );
  }
}

/// «Tracks / Artists». Artists queda deshabilitada con «Coming soon» (02j). El
/// recuento solo aparece cuando se sabe: cargando no hay «0».
class _Segments extends StatelessWidget {
  const _Segments({required this.count});

  final int? count;

  @override
  Widget build(BuildContext context) {
    final TextStyle countStyle = AppTypography.chip.copyWith(
      fontSize: 10.5,
      color: AppColors.textFaint,
    );
    return Align(
      alignment: Alignment.centerLeft,
      child: Container(
        padding: const EdgeInsets.all(3),
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AppColors.cardBorder),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Semantics(
              button: true,
              selected: true,
              liveRegion: true,
              label: count == null
                  ? AppStrings.duplicatesTabTracks
                  : '${AppStrings.duplicatesTabTracks}, '
                        '${AppStrings.duplicatesCount(count!)}',
              child: ExcludeSemantics(
                child: Container(
                  height: 34,
                  padding: const EdgeInsets.symmetric(horizontal: 18),
                  decoration: BoxDecoration(
                    color: AppColors.ghostFillStrong,
                    borderRadius: BorderRadius.circular(9),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: <Widget>[
                      Text(
                        AppStrings.duplicatesTabTracks,
                        style: AppTypography.chip.copyWith(
                          fontSize: 12.5,
                          color: AppColors.textPrimary,
                        ),
                      ),
                      if (count != null) ...<Widget>[
                        const SizedBox(width: 8),
                        Text('$count', style: countStyle),
                      ],
                    ],
                  ),
                ),
              ),
            ),
            Semantics(
              button: true,
              enabled: false,
              label:
                  '${AppStrings.duplicatesTabArtists}, '
                  '${AppStrings.duplicatesComingSoon}',
              child: ExcludeSemantics(
                child: Opacity(
                  opacity: 0.5,
                  child: Container(
                    height: 34,
                    padding: const EdgeInsets.symmetric(horizontal: 18),
                    alignment: Alignment.center,
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        Text(
                          AppStrings.duplicatesTabArtists,
                          style: AppTypography.chip.copyWith(
                            fontSize: 12.5,
                            color: AppColors.textMuted,
                          ),
                        ),
                        const SizedBox(width: 8),
                        Text(
                          AppStrings.duplicatesComingSoon,
                          style: countStyle,
                        ),
                      ],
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

class _Card extends StatelessWidget {
  const _Card({required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Container(
      clipBehavior: Clip.antiAlias,
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(children: children),
    );
  }
}

class _Note extends StatelessWidget {
  const _Note({required this.title, required this.body});

  final String title;
  final String body;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
        decoration: BoxDecoration(
          color: AppColors.tint(AppColors.warning, 0.1),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AppColors.tint(AppColors.warning, 0.25)),
        ),
        child: Text.rich(
          TextSpan(
            children: <InlineSpan>[
              TextSpan(
                text: title,
                style: const TextStyle(fontWeight: FontWeight.w700),
              ),
              TextSpan(text: body),
            ],
          ),
          style: AppTypography.body.copyWith(
            fontSize: 12.5,
            height: 1.5,
            color: AppColors.warningLight,
          ),
        ),
      ),
    );
  }
}

class _SecondaryButton extends StatelessWidget {
  const _SecondaryButton({required this.label, required this.onTap});

  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Align(
      alignment: Alignment.centerLeft,
      child: Semantics(
        button: true,
        label: label,
        child: Hoverable(
          onTap: onTap,
          builder: (bool hovered) => Container(
            height: 38,
            padding: const EdgeInsets.symmetric(horizontal: 22),
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: hovered ? AppColors.ghostFill : null,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: AppColors.ghostBorder),
            ),
            child: ExcludeSemantics(
              child: Text(
                label,
                style: AppTypography.button.copyWith(
                  fontSize: 13.5,
                  color: AppColors.textSecondary,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// 02d: el error persiste en la página con «Try again» (guía R3).
class _LoadFailed extends StatelessWidget {
  const _LoadFailed({required this.onTryAgain});

  final VoidCallback onTryAgain;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
        decoration: BoxDecoration(
          color: AppColors.tint(AppColors.error, 0.12),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AppColors.tint(AppColors.error, 0.35)),
        ),
        child: Row(
          children: <Widget>[
            const Icon(
              Icons.error_outline_rounded,
              size: 16,
              color: AppColors.failedLight,
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                AppStrings.duplicatesLoadFailedDesktop,
                style: AppTypography.body.copyWith(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                  height: 1.45,
                  color: AppColors.failedLight,
                ),
              ),
            ),
            const SizedBox(width: 14),
            _Pill(label: AppStrings.duplicatesTryAgain, onTap: onTryAgain),
          ],
        ),
      ),
    );
  }
}

class _EmptyCard extends StatelessWidget {
  const _EmptyCard();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 56),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        children: <Widget>[
          Text(
            AppStrings.duplicatesEmptyTitle,
            style: AppTypography.sectionTitle.copyWith(
              fontSize: 18,
              fontWeight: FontWeight.w800,
            ),
          ),
          const SizedBox(height: 10),
          ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 460),
            child: Text(
              AppStrings.duplicatesEmptyHint,
              textAlign: TextAlign.center,
              style: AppTypography.caption.copyWith(
                height: 1.45,
                color: AppColors.textMuted,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _HeaderCell extends StatelessWidget {
  const _HeaderCell(this.label);

  final String label;

  @override
  Widget build(BuildContext context) {
    return Text(
      label.toUpperCase(),
      style: AppTypography.overline.copyWith(
        fontSize: 10.5,
        letterSpacing: 1.2,
        color: AppColors.textFaint,
      ),
    );
  }
}

/// Esqueleto de carga (D02a): filas sin ningún número, ni «0» ni un vacío.
class _Skeleton extends StatelessWidget {
  const _Skeleton({this.rows = 3});

  final int rows;

  static const List<List<double>> _widths = <List<double>>[
    <double>[160, 100],
    <double>[130, 90],
    <double>[150, 110],
  ];

  Widget _bar(double width, double height, {double radius = 6}) => Container(
    width: width,
    height: height,
    decoration: BoxDecoration(
      color: AppColors.interactiveFillHighlight,
      borderRadius: BorderRadius.circular(radius),
    ),
  );

  Widget _side(int row) => Row(
    children: <Widget>[
      _bar(42, 42, radius: 9),
      const SizedBox(width: 11),
      Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          _bar(_widths[row % 3][0], 13),
          const SizedBox(height: 6),
          _bar(_widths[row % 3][1], 11),
        ],
      ),
    ],
  );

  @override
  Widget build(BuildContext context) {
    return Semantics(
      label: AppStrings.duplicatesLoading,
      child: ExcludeSemantics(
        child: _Card(
          children: <Widget>[
            if (rows > 1) const _TableHeader(),
            for (int i = 0; i < rows; i++)
              Container(
                constraints: const BoxConstraints(minHeight: 68),
                padding: const EdgeInsets.symmetric(
                  horizontal: 18,
                  vertical: 10,
                ),
                decoration: const BoxDecoration(
                  border: Border(
                    bottom: BorderSide(color: AppColors.rowDivider),
                  ),
                ),
                child: Row(
                  children: <Widget>[
                    Expanded(child: _side(i)),
                    const SizedBox(width: _columnGap),
                    Expanded(child: _side(i)),
                    const SizedBox(width: _columnGap),
                    SizedBox(
                      width: _signalColumnWidth,
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: _bar(150, 24, radius: 99),
                      ),
                    ),
                    const SizedBox(width: _columnGap + _actionsColumnWidth),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _TableHeader extends StatelessWidget {
  const _TableHeader();

  @override
  Widget build(BuildContext context) {
    return Container(
      constraints: const BoxConstraints(minHeight: 40),
      padding: const EdgeInsets.symmetric(horizontal: 18),
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: AppColors.rowDivider)),
      ),
      child: const Row(
        children: <Widget>[
          Expanded(child: _HeaderCell(AppStrings.duplicatesColumnTrackA)),
          SizedBox(width: _columnGap),
          Expanded(child: _HeaderCell(AppStrings.duplicatesColumnTrackB)),
          SizedBox(width: _columnGap),
          SizedBox(
            width: _signalColumnWidth,
            child: _HeaderCell(AppStrings.duplicatesColumnWhy),
          ),
          SizedBox(width: _columnGap + _actionsColumnWidth),
        ],
      ),
    );
  }
}

/// Tabla A | B (D02b): sin par abierto.
class _Table extends StatelessWidget {
  const _Table({
    required this.state,
    required this.controller,
    required this.onCompare,
  });

  final DuplicatesState state;
  final AdminDuplicatesController controller;
  final void Function(DuplicatePair pair) onCompare;

  @override
  Widget build(BuildContext context) {
    return _Card(
      children: <Widget>[
        const _TableHeader(),
        for (final DuplicatePair pair in state.pairs)
          _TableRow(
            key: ValueKey<String>(pair.pairKey),
            pair: pair,
            isLeaving: state.leaving.contains(pair.pairKey),
            mark: state.marks[pair.pairKey],
            onCompare: () => onCompare(pair),
            onDismiss: () => controller.dismiss(pair),
            onRetryUndo: () => controller.retryUndo(pair),
            onLeft: () => controller.finishLeaving(pair.pairKey),
          ),
      ],
    );
  }
}

class _Thumb extends StatelessWidget {
  const _Thumb(this.side);

  final DuplicateTrackSummary side;

  @override
  Widget build(BuildContext context) {
    return ArtworkImage.server(
      artworkId: side.artwork?.artworkId,
      fallbackText: side.title,
      size: 42,
      radius: BorderRadius.circular(9),
    );
  }
}

/// «Audio available» / «Downloading…» / «No audio» (las mismas palabras que 03).
String _audioText(DuplicateTrackSummary side) {
  if (side.hasAudio) {
    return AppStrings.mergeAudioAvailable;
  }
  return side.isDownloading
      ? AppStrings.mergeAudioDownloading
      : AppStrings.mergeAudioNone;
}

class _Side extends StatelessWidget {
  const _Side(this.side);

  final DuplicateTrackSummary side;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        _Thumb(side),
        const SizedBox(width: 11),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                side.title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.body.copyWith(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w600,
                  color: AppColors.textPrimary,
                ),
              ),
              const SizedBox(height: 3),
              Text(
                '${side.artistName} · ${_length(side.durationMs)} · '
                '${_audioText(side)}',
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.caption.copyWith(
                  fontSize: 11.5,
                  color: AppColors.textMuted,
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _SignalChip extends StatelessWidget {
  const _SignalChip(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    if (text.isEmpty) {
      return const SizedBox.shrink();
    }
    return Align(
      alignment: Alignment.centerLeft,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: AppColors.ghostFill,
          borderRadius: BorderRadius.circular(14),
        ),
        child: Text(
          text,
          style: AppTypography.chip.copyWith(
            fontSize: 10.5,
            color: AppColors.textSecondary,
          ),
        ),
      ),
    );
  }
}

class _MarkLine extends StatelessWidget {
  const _MarkLine({required this.mark, required this.onRetryUndo});

  final DuplicateMark mark;
  final VoidCallback onRetryUndo;

  @override
  Widget build(BuildContext context) {
    final bool isChanged = mark == DuplicateMark.changed;
    final Color color = isChanged
        ? AppColors.warningLight
        : AppColors.failedLight;
    return Semantics(
      liveRegion: true,
      child: Row(
        children: <Widget>[
          Icon(
            isChanged
                ? Icons.info_outline_rounded
                : Icons.error_outline_rounded,
            size: 16,
            color: color,
          ),
          const SizedBox(width: 6),
          Expanded(
            child: Text(
              duplicateMarkText(mark),
              style: AppTypography.caption.copyWith(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
                height: 1.45,
                color: color,
              ),
            ),
          ),
          if (mark == DuplicateMark.undoFailed)
            _Pill(label: AppStrings.duplicatesTryAgain, onTap: onRetryUndo),
        ],
      ),
    );
  }
}

class _TableRow extends StatelessWidget {
  const _TableRow({
    required this.pair,
    required this.isLeaving,
    required this.mark,
    required this.onCompare,
    required this.onDismiss,
    required this.onRetryUndo,
    required this.onLeft,
    super.key,
  });

  final DuplicatePair pair;
  final bool isLeaving;
  final DuplicateMark? mark;
  final VoidCallback onCompare;
  final VoidCallback onDismiss;
  final VoidCallback onRetryUndo;
  final VoidCallback onLeft;

  Future<void> _openMenu(BuildContext anchor) async {
    final DuplicateRowAction? picked = await showDuplicateRowMenu(anchor);
    switch (picked) {
      case DuplicateRowAction.compare:
        onCompare();
      case DuplicateRowAction.notDuplicate:
        onDismiss();
      case null:
        break;
    }
  }

  @override
  Widget build(BuildContext context) {
    final bool isChanged = mark == DuplicateMark.changed;
    final Widget content = isLeaving
        ? Container(
            constraints: const BoxConstraints(minHeight: 40),
            padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 10),
            decoration: const BoxDecoration(
              color: AppColors.ghostFill,
              border: Border(bottom: BorderSide(color: AppColors.rowDivider)),
            ),
            alignment: Alignment.centerLeft,
            child: Text(
              '${pair.a.title} · ${pair.a.artistName} — '
              '${AppStrings.duplicatesLeaving}',
              style: AppTypography.caption.copyWith(color: AppColors.textMuted),
            ),
          )
        : Container(
            constraints: const BoxConstraints(minHeight: 68),
            padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 10),
            decoration: const BoxDecoration(
              border: Border(bottom: BorderSide(color: AppColors.rowDivider)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Row(
                  children: <Widget>[
                    Expanded(child: _Side(pair.a)),
                    const SizedBox(width: _columnGap),
                    Expanded(child: _Side(pair.b)),
                    const SizedBox(width: _columnGap),
                    SizedBox(
                      width: _signalColumnWidth,
                      child: _SignalChip(_signalText(pair)),
                    ),
                    const SizedBox(width: _columnGap),
                    SizedBox(
                      width: _actionsColumnWidth,
                      child: Opacity(
                        opacity: isChanged ? 0.45 : 1,
                        child: IgnorePointer(
                          ignoring: isChanged,
                          // La columna es de 150 px como en la maqueta; con una
                          // tipografía más ancha los botones encogen, no se
                          // salen.
                          child: FittedBox(
                            fit: BoxFit.scaleDown,
                            alignment: Alignment.centerRight,
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: <Widget>[
                                _Pill(
                                  label: AppStrings.duplicatesCompare,
                                  onTap: onCompare,
                                ),
                                const SizedBox(width: 8),
                                Builder(
                                  builder: (BuildContext anchor) => _Pill(
                                    label: AppStrings.duplicatesMoreActions,
                                    onTap: () => _openMenu(anchor),
                                    child: const Icon(
                                      Icons.more_horiz_rounded,
                                      size: 18,
                                      color: AppColors.textSecondary,
                                    ),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
                if (mark != null) ...<Widget>[
                  const SizedBox(height: 8),
                  _MarkLine(mark: mark!, onRetryUndo: onRetryUndo),
                ],
              ],
            ),
          );
    return DuplicateRowExit(
      isLeaving: isLeaving,
      onLeft: onLeft,
      child: Opacity(opacity: isChanged ? 0.6 : 1, child: content),
    );
  }
}

/// Dos paneles (D02f): lista compacta de pares y, a la derecha, el panel.
class _Split extends StatelessWidget {
  const _Split({
    required this.state,
    required this.controller,
    required this.open,
    required this.onSelect,
    required this.panel,
  });

  final DuplicatesState state;
  final AdminDuplicatesController controller;
  final DuplicatePair open;
  final void Function(DuplicatePair pair) onSelect;
  final Widget panel;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        SizedBox(
          width: _compactListWidth,
          child: _Card(
            children: <Widget>[
              Container(
                constraints: const BoxConstraints(minHeight: 40),
                padding: const EdgeInsets.symmetric(horizontal: 18),
                alignment: Alignment.centerLeft,
                decoration: const BoxDecoration(
                  border: Border(
                    bottom: BorderSide(color: AppColors.rowDivider),
                  ),
                ),
                child: const _HeaderCell(AppStrings.duplicatesColumnPairs),
              ),
              for (final DuplicatePair pair in state.pairs)
                _CompactRow(
                  key: ValueKey<String>(pair.pairKey),
                  pair: pair,
                  isSelected: pair.pairKey == open.pairKey,
                  isLeaving: state.leaving.contains(pair.pairKey),
                  mark: state.marks[pair.pairKey],
                  onTap: () => onSelect(pair),
                  onLeft: () => controller.finishLeaving(pair.pairKey),
                ),
            ],
          ),
        ),
        const SizedBox(width: 22),
        Expanded(child: panel),
      ],
    );
  }
}

class _CompactRow extends StatelessWidget {
  const _CompactRow({
    required this.pair,
    required this.isSelected,
    required this.isLeaving,
    required this.mark,
    required this.onTap,
    required this.onLeft,
    super.key,
  });

  final DuplicatePair pair;
  final bool isSelected;
  final bool isLeaving;
  final DuplicateMark? mark;
  final VoidCallback onTap;
  final VoidCallback onLeft;

  @override
  Widget build(BuildContext context) {
    final int? delta = pair.signals.isEmpty
        ? null
        : pair.signals.first.durationDeltaMs;
    final String detail = mark != null
        ? duplicateMarkText(mark!)
        : delta == null
        ? pair.a.artistName
        : '${pair.a.artistName} · ${AppStrings.duplicatesSignal(delta)}';
    final Widget row = Semantics(
      button: true,
      selected: isSelected,
      child: Hoverable(
        onTap: onTap,
        builder: (bool hovered) => Container(
          constraints: const BoxConstraints(minHeight: 68),
          padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 10),
          decoration: BoxDecoration(
            color: isSelected
                ? AppColors.tint(AppColors.blue, 0.1)
                : hovered
                ? AppColors.ghostFill
                : null,
            border: const Border(
              bottom: BorderSide(color: AppColors.rowDivider),
            ),
          ),
          child: Row(
            children: <Widget>[
              Container(
                width: 3,
                height: 42,
                margin: const EdgeInsets.only(right: 8),
                color: isSelected ? AppColors.blue : Colors.transparent,
              ),
              _Thumb(pair.a),
              const SizedBox(width: 11),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      pair.a.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: AppTypography.body.copyWith(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w600,
                        color: AppColors.textPrimary,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      detail,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: AppTypography.caption.copyWith(
                        fontSize: 11.5,
                        color: mark == null
                            ? AppColors.textMuted
                            : mark == DuplicateMark.changed
                            ? AppColors.warningLight
                            : AppColors.failedLight,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
    return DuplicateRowExit(isLeaving: isLeaving, onLeft: onLeft, child: row);
  }
}

class _PanelBlock extends StatelessWidget {
  const _PanelBlock({required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: children,
      ),
    );
  }
}

/// D02f: otro admin cambió el par que se abrió.
class _PairUnavailablePanel extends StatelessWidget {
  const _PairUnavailablePanel({required this.onRefresh});

  final VoidCallback onRefresh;

  @override
  Widget build(BuildContext context) {
    return _PanelBlock(
      children: <Widget>[
        Text(
          AppStrings.duplicatesPairUnavailable,
          style: AppTypography.sectionTitle.copyWith(
            fontSize: 16,
            fontWeight: FontWeight.w800,
          ),
        ),
        const SizedBox(height: 14),
        const _Note(
          title: AppStrings.duplicatesPairChangedTitle,
          body: AppStrings.duplicatesPairChangedBody,
        ),
        const SizedBox(height: 14),
        _SecondaryButton(
          label: AppStrings.duplicatesRefreshTheList,
          onTap: onRefresh,
        ),
      ],
    );
  }
}

/// El hueco de D03 hasta C5.
class _PlaceholderPanel extends StatelessWidget {
  const _PlaceholderPanel({required this.pair});

  final DuplicatePair pair;

  @override
  Widget build(BuildContext context) {
    return _PanelBlock(
      children: <Widget>[
        Text(
          '${pair.a.title} · ${pair.a.artistName}',
          style: AppTypography.sectionTitle.copyWith(
            fontSize: 16,
            fontWeight: FontWeight.w800,
          ),
        ),
        const SizedBox(height: 10),
        Text(
          AppStrings.duplicatesProvisional,
          style: AppTypography.caption.copyWith(color: AppColors.textMuted),
        ),
      ],
    );
  }
}
