/// «Duplicates» en móvil (M24d C1, maqueta `docs/design/m24d-mobile.html` 02):
/// pestañas Tracks / Artists, un par por fila con su señal en texto, «Compare»
/// y «Not a duplicate». Descartar saca la fila animada y deja un aviso con
/// «Undo» de 5 s (guía de feedback R1, R3, R4, R5, R10, R11).
///
/// «Compare» abre 03 (`AdminMergeCompareView`) salvo que se pase [onCompare].
/// «Merge history» abre 05 (`AdminMergeHistoryView`) salvo que se pase
/// [onOpenHistory].
/// La sección «Dismissed (n)» con «Restore» (02g) no está en esta pieza.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_duplicates_repository.dart';
import '../../state/admin_duplicates.dart';
import '../../ui/artwork_image.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';
import '../profile/sub_page.dart' show AdminBadge;
import 'admin_duplicates_shared.dart';
import 'admin_merge_compare_view.dart';
import 'admin_merge_history_view.dart';

const double _loadMoreExtent = 400;

class AdminDuplicatesView extends ConsumerStatefulWidget {
  const AdminDuplicatesView({this.onCompare, this.onOpenHistory, super.key});

  /// Lleva a 03. `null`: abre `AdminMergeCompareView`.
  final void Function(DuplicatePair pair)? onCompare;

  /// Lleva a 05. `null`: abre `AdminMergeHistoryView`.
  final VoidCallback? onOpenHistory;

  @override
  ConsumerState<AdminDuplicatesView> createState() =>
      _AdminDuplicatesViewState();
}

class _AdminDuplicatesViewState extends ConsumerState<AdminDuplicatesView> {
  final ScrollController _scroll = ScrollController();

  @override
  void initState() {
    super.initState();
    _scroll.addListener(() {
      if (_scroll.hasClients &&
          _scroll.position.extentAfter < _loadMoreExtent) {
        ref.read(adminDuplicatesProvider.notifier).loadMore();
      }
    });
  }

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  void _compare(DuplicatePair pair) {
    final void Function(DuplicatePair)? handler = widget.onCompare;
    if (handler != null) {
      handler(pair);
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (BuildContext _) => AdminMergeCompareView(pair: pair),
      ),
    );
  }

  void _openHistory() {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (BuildContext _) => const AdminMergeHistoryView(),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final DuplicatesState state = ref.watch(adminDuplicatesProvider);
    final AdminDuplicatesController controller = ref.read(
      adminDuplicatesProvider.notifier,
    );
    final DuplicatesPhase phase = duplicatesPhase(state);
    final bool isLoading = phase == DuplicatesPhase.loading;
    final bool isFailed = phase == DuplicatesPhase.failed;
    final bool isEmpty = phase == DuplicatesPhase.empty;
    final bool showList = phase == DuplicatesPhase.list;

    // El estado de carga lleva la insignia «Admin» y nada más (02a).
    final Widget trailing = isLoading
        ? const AdminBadge()
        : _Pill(
            label: AppStrings.duplicatesMergeHistory,
            onTap: widget.onOpenHistory ?? _openHistory,
          );

    final List<Widget> blocks = <Widget>[
      PageHeader(
        title: AppStrings.duplicatesTitle,
        small: true,
        trailing: trailing,
      ),
      if (showList)
        Text(
          AppStrings.duplicatesLead,
          style: AppTypography.body.copyWith(
            fontSize: 13.5,
            height: 1.55,
            color: AppColors.textMuted,
          ),
        ),
      const _Tabs(),
      if (state.pairChanged && showList) ...<Widget>[
        const _Note(
          title: AppStrings.duplicatesPairChangedTitle,
          body: AppStrings.duplicatesPairChangedBody,
          color: AppColors.warning,
          textColor: AppColors.warningLight,
        ),
      ],
      if (state.hasStaleNotice && showList)
        const _Note(
          title: AppStrings.mergeStaleTitle,
          body: AppStrings.mergeStaleBody,
          color: AppColors.warning,
          textColor: AppColors.warningLight,
        ),
      if (isLoading) const _Skeleton(),
      if (isFailed) ...<Widget>[
        const _Note(
          title: AppStrings.duplicatesLoadFailedTitle,
          body: AppStrings.duplicatesLoadFailedBody,
          color: AppColors.error,
          textColor: AppColors.failedLight,
        ),
        _SecondaryButton(
          label: AppStrings.duplicatesTryAgain,
          onTap: controller.refresh,
        ),
      ],
      if (isEmpty) const _EmptyCard(),
      if (showList) ...<Widget>[
        _CountLabel(count: state.total),
        _Card(
          children: <Widget>[
            for (final DuplicatePair pair in state.pairs)
              _PairTile(
                key: ValueKey<String>(pair.pairKey),
                pair: pair,
                isLeaving: state.leaving.contains(pair.pairKey),
                mark: state.marks[pair.pairKey],
                onCompare: () => _compare(pair),
                onDismiss: () => controller.dismiss(pair),
                onRetryUndo: () => controller.retryUndo(pair),
                onLeft: () => controller.finishLeaving(pair.pairKey),
              ),
          ],
        ),
        if (state.isLoadingMore) const _Skeleton(rows: 1),
        if (state.pairChanged)
          _SecondaryButton(
            label: AppStrings.duplicatesRefresh,
            onTap: controller.refresh,
          ),
      ],
    ];

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: Stack(
          children: <Widget>[
            ListView(
              controller: _scroll,
              padding: const EdgeInsets.fromLTRB(
                pageSideGap,
                pageTopGap,
                pageSideGap,
                pageBottomGap + 80,
              ),
              children: <Widget>[
                for (int i = 0; i < blocks.length; i++) ...<Widget>[
                  if (i != 0) const SizedBox(height: 20),
                  blocks[i],
                ],
              ],
            ),
            if (state.undoable != null)
              _UndoToast(
                key: ValueKey<String>(state.undoable!.pairKey),
                onUndo: controller.undo,
              ),
          ],
        ),
      ),
    );
  }
}

class _Pill extends StatelessWidget {
  const _Pill({required this.label, required this.onTap});

  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: label,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: Container(
          constraints: const BoxConstraints(minHeight: 32),
          padding: const EdgeInsets.symmetric(horizontal: 12),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: AppColors.tint(AppColors.blue, 0.16),
            borderRadius: BorderRadius.circular(99),
          ),
          child: ExcludeSemantics(
            child: Text(
              label,
              style: AppTypography.chip.copyWith(
                fontSize: 11.5,
                color: AppColors.blueLight,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// «Tracks / Artists». Artists queda deshabilitada con «Coming soon» (02j).
class _Tabs extends StatelessWidget {
  const _Tabs();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(
        color: AppColors.ghostFill,
        borderRadius: BorderRadius.circular(14),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Semantics(
              button: true,
              selected: true,
              child: Container(
                height: 36,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: AppColors.tint(AppColors.blue, 0.2),
                  borderRadius: BorderRadius.circular(11),
                ),
                child: Text(
                  AppStrings.duplicatesTabTracks,
                  style: AppTypography.chip.copyWith(
                    fontSize: 13,
                    color: AppColors.blueNote,
                  ),
                ),
              ),
            ),
          ),
          Expanded(
            child: Semantics(
              button: true,
              enabled: false,
              label:
                  '${AppStrings.duplicatesTabArtists}, '
                  '${AppStrings.duplicatesComingSoon}',
              child: ExcludeSemantics(
                child: Opacity(
                  opacity: 0.45,
                  child: Container(
                    height: 36,
                    alignment: Alignment.center,
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        Text(
                          AppStrings.duplicatesTabArtists,
                          style: AppTypography.chip.copyWith(
                            fontSize: 13,
                            color: AppColors.textMuted,
                          ),
                        ),
                        const SizedBox(width: 7),
                        Flexible(
                          child: Text(
                            AppStrings.duplicatesComingSoon,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: AppTypography.chip.copyWith(
                              fontSize: 10,
                              color: AppColors.textMuted,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _CountLabel extends StatelessWidget {
  const _CountLabel({required this.count});

  final int count;

  @override
  Widget build(BuildContext context) {
    final String text = AppStrings.duplicatesCount(count);
    return Semantics(
      liveRegion: true,
      label: text,
      child: ExcludeSemantics(
        child: Text(
          text.toUpperCase(),
          style: AppTypography.overline.copyWith(
            fontSize: 11.5,
            letterSpacing: 1.2,
            color: AppColors.textFaint,
          ),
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
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(children: children),
    );
  }
}

class _Note extends StatelessWidget {
  const _Note({
    required this.title,
    required this.body,
    required this.color,
    required this.textColor,
  });

  final String title;
  final String body;
  final Color color;
  final Color textColor;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
        decoration: BoxDecoration(
          color: AppColors.tint(color, 0.1),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: AppColors.tint(color, 0.28)),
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
            color: textColor,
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
    return Semantics(
      button: true,
      label: label,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: Container(
          height: 50,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: AppColors.ghostFillStrong,
            borderRadius: BorderRadius.circular(15),
          ),
          child: ExcludeSemantics(
            child: Text(
              label,
              style: AppTypography.button.copyWith(
                fontSize: 14,
                color: AppColors.textSecondary,
              ),
            ),
          ),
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
      padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 34),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        children: <Widget>[
          Text(
            AppStrings.duplicatesEmptyTitle,
            textAlign: TextAlign.center,
            style: AppTypography.sectionTitle.copyWith(
              fontSize: 16,
              fontWeight: FontWeight.w800,
            ),
          ),
          const SizedBox(height: 10),
          Text(
            AppStrings.duplicatesEmptyHint,
            textAlign: TextAlign.center,
            style: AppTypography.caption.copyWith(
              height: 1.45,
              color: AppColors.textMuted,
            ),
          ),
        ],
      ),
    );
  }
}

/// Esqueleto de carga (02a): filas sin ningún número, ni «0» ni un vacío.
class _Skeleton extends StatelessWidget {
  const _Skeleton({this.rows = 3});

  final int rows;

  static const List<List<double>> _widths = <List<double>>[
    <double>[150, 90, 190],
    <double>[130, 100, 170],
    <double>[160, 80, 200],
  ];

  Widget _bar(double width, double height, {double radius = 6}) => Container(
    width: width,
    height: height,
    decoration: BoxDecoration(
      color: AppColors.interactiveFillHighlight,
      borderRadius: BorderRadius.circular(radius),
    ),
  );

  @override
  Widget build(BuildContext context) {
    return Semantics(
      label: AppStrings.duplicatesLoading,
      child: ExcludeSemantics(
        child: _Card(
          children: <Widget>[
            for (int i = 0; i < rows; i++)
              Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: 15,
                  vertical: 13,
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Row(
                      children: <Widget>[
                        _bar(44 + 30, 44, radius: 10),
                        const SizedBox(width: 12),
                        Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: <Widget>[
                            _bar(_widths[i % 3][0], 14),
                            const SizedBox(height: 6),
                            _bar(_widths[i % 3][1], 11),
                          ],
                        ),
                      ],
                    ),
                    const SizedBox(height: 10),
                    _bar(_widths[i % 3][2], 22, radius: 99),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}

/// Una fila de par. Al empezar a salir se desvanece y se desliza 24 px y luego
/// pliega su alto (02f); con movimiento reducido sale en seco.
class _PairTile extends StatefulWidget {
  const _PairTile({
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

  @override
  State<_PairTile> createState() => _PairTileState();
}

class _PairTileState extends State<_PairTile> {
  Future<void> _openMenu(BuildContext anchor) async {
    final DuplicateRowAction? picked = await showDuplicateRowMenu(anchor);
    switch (picked) {
      case DuplicateRowAction.compare:
        widget.onCompare();
      case DuplicateRowAction.notDuplicate:
        widget.onDismiss();
      case null:
        break;
    }
  }

  Widget _thumb(DuplicateTrackSummary side, {required bool overlap}) {
    return Padding(
      padding: EdgeInsets.only(left: overlap ? 30 : 0),
      child: Container(
        width: 44,
        height: 44,
        padding: const EdgeInsets.all(2),
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(10),
        ),
        child: ArtworkImage.server(
          artworkId: side.artwork?.artworkId,
          fallbackText: side.title,
          size: 40,
          radius: BorderRadius.circular(8),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final DuplicatePair pair = widget.pair;
    final bool isChanged = widget.mark == DuplicateMark.changed;
    final int? delta = pair.signals.isEmpty
        ? null
        : pair.signals.first.durationDeltaMs;
    final String signal = delta == null
        ? ''
        : AppStrings.duplicatesSignal(delta);
    final String? markText = switch (widget.mark) {
      DuplicateMark.dismissFailed => AppStrings.duplicatesDismissFailed,
      DuplicateMark.undoFailed => AppStrings.duplicatesUndoFailed,
      DuplicateMark.changed => AppStrings.duplicatesPairChangedRow,
      null => null,
    };

    final Widget content = Container(
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: AppColors.rowDivider)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              SizedBox(
                width: 74,
                height: 44,
                child: Stack(
                  children: <Widget>[
                    _thumb(pair.a, overlap: false),
                    _thumb(pair.b, overlap: true),
                  ],
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      pair.a.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: AppTypography.body.copyWith(
                        fontSize: 14,
                        fontWeight: FontWeight.w700,
                        color: AppColors.textPrimary,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      pair.a.artistName,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: AppTypography.caption.copyWith(
                        fontSize: 12,
                        color: AppColors.textMuted,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          if (!widget.isLeaving) ...<Widget>[
            if (signal.isNotEmpty) ...<Widget>[
              const SizedBox(height: 10),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 5,
                ),
                decoration: BoxDecoration(
                  color: AppColors.tint(AppColors.blue, 0.12),
                  borderRadius: BorderRadius.circular(99),
                ),
                child: Text(
                  signal,
                  style: AppTypography.chip.copyWith(
                    fontSize: 10.5,
                    color: AppColors.blueNote,
                  ),
                ),
              ),
            ],
            if (markText != null) ...<Widget>[
              const SizedBox(height: 10),
              Semantics(
                liveRegion: true,
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Icon(
                      isChanged
                          ? Icons.info_outline_rounded
                          : Icons.error_outline_rounded,
                      size: 16,
                      color: isChanged
                          ? AppColors.warningLight
                          : AppColors.failedLight,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        markText,
                        style: AppTypography.caption.copyWith(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w600,
                          height: 1.45,
                          color: isChanged
                              ? AppColors.warningLight
                              : AppColors.failedLight,
                        ),
                      ),
                    ),
                    if (widget.mark == DuplicateMark.undoFailed)
                      _Pill(
                        label: AppStrings.duplicatesTryAgain,
                        onTap: widget.onRetryUndo,
                      ),
                  ],
                ),
              ),
            ],
            const SizedBox(height: 10),
            Row(
              children: <Widget>[
                Expanded(
                  child: Opacity(
                    opacity: isChanged ? 0.45 : 1,
                    child: IgnorePointer(
                      ignoring: isChanged,
                      child: SizedBox(
                        width: double.infinity,
                        child: _Pill(
                          label: AppStrings.duplicatesCompare,
                          onTap: widget.onCompare,
                        ),
                      ),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Builder(
                  builder: (BuildContext anchor) => Semantics(
                    button: true,
                    label: AppStrings.duplicatesMoreActions,
                    child: GestureDetector(
                      behavior: HitTestBehavior.opaque,
                      onTap: isChanged ? null : () => _openMenu(anchor),
                      child: Container(
                        width: 32,
                        height: 32,
                        decoration: const BoxDecoration(
                          color: AppColors.ghostFillStrong,
                          shape: BoxShape.circle,
                        ),
                        child: const ExcludeSemantics(
                          child: Icon(
                            Icons.more_horiz_rounded,
                            size: 18,
                            color: AppColors.textSecondary,
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );

    return DuplicateRowExit(
      isLeaving: widget.isLeaving,
      onLeft: widget.onLeft,
      child: Opacity(opacity: isChanged ? 0.5 : 1, child: content),
    );
  }
}

/// El aviso de 02f, a todo el ancho. Esta pantalla vive dentro del shell, cuya
/// barra de navegación y mini-player se pintan encima de la vista: con
/// `bottom: 26` el aviso quedaba tapado y nunca se veía (medido en emulador).
/// Se coloca a la misma altura que los toasts del shell.
class _UndoToast extends StatelessWidget {
  const _UndoToast({required this.onUndo, super.key});

  final VoidCallback onUndo;

  @override
  Widget build(BuildContext context) {
    return Positioned(
      left: 14,
      right: 14,
      bottom:
          AppSpacing.mobileToastBottomOffset +
          MediaQuery.paddingOf(context).bottom,
      child: DuplicateUndoNotice(onUndo: onUndo),
    );
  }
}
