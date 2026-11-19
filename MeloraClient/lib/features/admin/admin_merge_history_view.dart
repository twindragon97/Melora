/// «Merge history» en móvil (M24d C3, maqueta `docs/design/m24d-mobile.html`
/// 05b-05h): el registro de fusiones, el más reciente primero, con «Undo
/// merge» por fila.
///
/// Si el servidor dice que no se puede deshacer, la razón va en texto en
/// lugar del botón. Si el `409` llega al pulsar, la razón del servidor queda
/// bajo la fila y no se va sola (guía de feedback R3, R4, R5).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_duplicates_repository.dart';
import '../../state/admin_merge_history.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';

const double _loadMoreExtent = 400;
const Duration _highlightDuration = Duration(milliseconds: 300);

bool _isMotionReduced(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context) ||
    View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

enum _HistoryTab { tracks, artists }

/// Una fila lista para pintar. Las dos pestañas la rellenan desde su propia
/// entrada: la fila no sabe de qué tipo es y por tanto no puede decir nada
/// que solo valga para uno (el audio, por ejemplo).
class _RowData {
  const _RowData({
    required this.mergeId,
    required this.title,
    required this.mergedAt,
    required this.actor,
    required this.undoneAt,
    required this.canUndo,
    required this.blockedText,
    required this.isUndoing,
    required this.isJustUndone,
    required this.note,
    required this.onUndo,
  });

  final String mergeId;
  final String title;
  final DateTime mergedAt;
  final String actor;
  final DateTime? undoneAt;
  final bool canUndo;

  /// Motivo del bloqueo ya redactado; `null` si no hay bloqueo que contar.
  final String? blockedText;
  final bool isUndoing;
  final bool isJustUndone;
  final String? note;
  final VoidCallback onUndo;
}

/// Historial móvil con pestañas Tracks / Artists (D-377, desviación consciente
/// de 05b, que dibuja una lista mezclada: el servidor sirve un tipo por
/// petición y mezclarlos pediría dos cursores). Cada pestaña lee su estado y
/// la de artistas no se pide hasta abrirla.
class AdminMergeHistoryView extends StatefulWidget {
  const AdminMergeHistoryView({
    this.initialKind = DuplicateKind.track,
    super.key,
  });

  /// La pestaña con la que abre: la del tipo desde el que se llegó.
  final DuplicateKind initialKind;

  @override
  State<AdminMergeHistoryView> createState() => _AdminMergeHistoryViewState();
}

class _AdminMergeHistoryViewState extends State<AdminMergeHistoryView> {
  late _HistoryTab _tab = widget.initialKind == DuplicateKind.artist
      ? _HistoryTab.artists
      : _HistoryTab.tracks;
  late bool _hasOpenedArtists = _tab == _HistoryTab.artists;

  void _selectTab(_HistoryTab tab) {
    if (tab == _tab) {
      return;
    }
    setState(() {
      _tab = tab;
      _hasOpenedArtists = _hasOpenedArtists || tab == _HistoryTab.artists;
    });
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: IndexedStack(
          index: _tab.index,
          sizing: StackFit.expand,
          children: <Widget>[
            _TracksHistory(tab: _tab, onSelectTab: _selectTab),
            if (_hasOpenedArtists)
              _ArtistsHistory(tab: _tab, onSelectTab: _selectTab)
            else
              const SizedBox.shrink(),
          ],
        ),
      ),
    );
  }
}

class _TracksHistory extends ConsumerWidget {
  const _TracksHistory({required this.tab, required this.onSelectTab});

  final _HistoryTab tab;
  final void Function(_HistoryTab tab) onSelectTab;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final MergeHistoryState state = ref.watch(adminMergeHistoryProvider);
    final AdminMergeHistoryController controller = ref.read(
      adminMergeHistoryProvider.notifier,
    );
    return _HistoryList(
      tab: tab,
      onSelectTab: onSelectTab,
      load: state.load,
      isLoadingMore: state.isLoadingMore,
      isLocked: state.undoing.isNotEmpty,
      onRefresh: controller.refresh,
      onLoadMore: controller.loadMore,
      rows: <_RowData>[
        for (final MergeHistoryEntry entry in state.entries)
          _RowData(
            mergeId: entry.mergeId,
            title: AppStrings.mergeHistoryRowTitle(
              entry.absorbed.title,
              entry.survivor.title,
            ),
            mergedAt: entry.mergedAt,
            actor: entry.actorDisplayName,
            undoneAt: entry.undoneAt,
            canUndo: entry.canUndo,
            blockedText: entry.blockedBy == null
                ? null
                : AppStrings.mergeUndoBlockedReason(
                    entry.blockedBy!,
                    entry.survivor.title,
                  ),
            isUndoing: state.undoing.contains(entry.mergeId),
            isJustUndone: state.justUndone.contains(entry.mergeId),
            note: state.notes[entry.mergeId],
            onUndo: () => controller.undo(entry),
          ),
      ],
    );
  }
}

class _ArtistsHistory extends ConsumerWidget {
  const _ArtistsHistory({required this.tab, required this.onSelectTab});

  final _HistoryTab tab;
  final void Function(_HistoryTab tab) onSelectTab;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final ArtistMergeHistoryState state = ref.watch(
      adminArtistMergeHistoryProvider,
    );
    final AdminArtistMergeHistoryController controller = ref.read(
      adminArtistMergeHistoryProvider.notifier,
    );
    return _HistoryList(
      tab: tab,
      onSelectTab: onSelectTab,
      load: state.load,
      isLoadingMore: state.isLoadingMore,
      isLocked: state.undoing.isNotEmpty,
      onRefresh: controller.refresh,
      onLoadMore: controller.loadMore,
      rows: <_RowData>[
        for (final ArtistMergeHistoryEntry entry in state.entries)
          _RowData(
            mergeId: entry.mergeId,
            title: AppStrings.mergeHistoryRowTitle(
              entry.absorbed.name,
              entry.survivor.name,
            ),
            mergedAt: entry.mergedAt,
            actor: entry.actorDisplayName,
            undoneAt: entry.undoneAt,
            canUndo: entry.canUndo,
            blockedText: entry.blockedBy == null
                ? null
                : AppStrings.artistMergeUndoBlockedReason(
                    entry.blockedBy!,
                    entry.survivor.name,
                  ),
            isUndoing: state.undoing.contains(entry.mergeId),
            isJustUndone: state.justUndone.contains(entry.mergeId),
            note: state.notes[entry.mergeId],
            onUndo: () => controller.undo(entry),
          ),
      ],
    );
  }
}

/// La lista de una pestaña, con su propio scroll: cambiar de pestaña no pierde
/// la posición de ninguna.
class _HistoryList extends StatefulWidget {
  const _HistoryList({
    required this.tab,
    required this.onSelectTab,
    required this.load,
    required this.rows,
    required this.isLoadingMore,
    required this.isLocked,
    required this.onRefresh,
    required this.onLoadMore,
  });

  final _HistoryTab tab;
  final void Function(_HistoryTab tab) onSelectTab;
  final MergeHistoryLoad load;
  final List<_RowData> rows;
  final bool isLoadingMore;

  /// Hay un undo en vuelo en alguna fila: ninguna otra se puede pulsar.
  final bool isLocked;
  final VoidCallback onRefresh;
  final VoidCallback onLoadMore;

  @override
  State<_HistoryList> createState() => _HistoryListState();
}

class _HistoryListState extends State<_HistoryList> {
  final ScrollController _scroll = ScrollController();

  @override
  void initState() {
    super.initState();
    _scroll.addListener(() {
      if (_scroll.hasClients &&
          _scroll.position.extentAfter < _loadMoreExtent) {
        widget.onLoadMore();
      }
    });
  }

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final bool isEmpty =
        widget.load == MergeHistoryLoad.loaded && widget.rows.isEmpty;

    final List<Widget> blocks = <Widget>[
      const PageHeader(title: AppStrings.mergeHistoryTitle, small: true),
      _Tabs(selected: widget.tab, onSelect: widget.onSelectTab),
      if (widget.load == MergeHistoryLoad.loading) const _Skeleton(),
      if (widget.load == MergeHistoryLoad.failed) ...<Widget>[
        const _ErrorNote(),
        _SecondaryButton(
          label: AppStrings.duplicatesTryAgain,
          onTap: widget.onRefresh,
        ),
      ],
      if (isEmpty) const _EmptyCard(),
      if (widget.load == MergeHistoryLoad.loaded && !isEmpty) ...<Widget>[
        _Card(
          children: <Widget>[
            for (final _RowData row in widget.rows)
              _EntryRow(
                key: ValueKey<String>(row.mergeId),
                row: row,
                isLocked: widget.isLocked,
              ),
          ],
        ),
        if (widget.isLoadingMore) const _Skeleton(rows: 1),
      ],
    ];

    return ListView(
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
    );
  }
}

/// «Tracks / Artists», el mismo segmentado que la pantalla de duplicados
/// (02i). Cambiar de pestaña es inmediato.
class _Tabs extends StatelessWidget {
  const _Tabs({required this.selected, required this.onSelect});

  final _HistoryTab selected;
  final void Function(_HistoryTab tab) onSelect;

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
          _TabButton(
            label: AppStrings.duplicatesTabTracks,
            isSelected: selected == _HistoryTab.tracks,
            onTap: () => onSelect(_HistoryTab.tracks),
          ),
          _TabButton(
            label: AppStrings.duplicatesTabArtists,
            isSelected: selected == _HistoryTab.artists,
            onTap: () => onSelect(_HistoryTab.artists),
          ),
        ],
      ),
    );
  }
}

class _TabButton extends StatelessWidget {
  const _TabButton({
    required this.label,
    required this.isSelected,
    required this.onTap,
  });

  final String label;
  final bool isSelected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Expanded(
      child: Semantics(
        button: true,
        selected: isSelected,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: onTap,
          child: Container(
            height: 36,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: isSelected
                  ? AppColors.tint(AppColors.blue, 0.2)
                  : Colors.transparent,
              borderRadius: BorderRadius.circular(11),
            ),
            child: Text(
              label,
              style: AppTypography.chip.copyWith(
                fontSize: 13,
                color: isSelected ? AppColors.blueNote : AppColors.textMuted,
              ),
            ),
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

class _ErrorNote extends StatelessWidget {
  const _ErrorNote();

  @override
  Widget build(BuildContext context) {
    return Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
        decoration: BoxDecoration(
          color: AppColors.tint(AppColors.error, 0.1),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: AppColors.tint(AppColors.error, 0.28)),
        ),
        child: Text.rich(
          const TextSpan(
            children: <InlineSpan>[
              TextSpan(
                text: AppStrings.mergeHistoryLoadFailedTitle,
                style: TextStyle(fontWeight: FontWeight.w700),
              ),
              TextSpan(text: AppStrings.mergeHistoryLoadFailedBody),
            ],
          ),
          style: AppTypography.body.copyWith(
            fontSize: 12.5,
            height: 1.5,
            color: AppColors.failedLight,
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
            AppStrings.mergeHistoryEmptyTitle,
            textAlign: TextAlign.center,
            style: AppTypography.sectionTitle.copyWith(
              fontSize: 16,
              fontWeight: FontWeight.w800,
            ),
          ),
          const SizedBox(height: 10),
          Text(
            AppStrings.mergeHistoryEmptyHint,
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

/// Esqueleto de carga (05c): barras sin ningún texto ni número.
class _Skeleton extends StatelessWidget {
  const _Skeleton({this.rows = 3});

  final int rows;

  static const List<double> _titleWidths = <double>[240, 210, 250];
  static const List<double> _metaWidths = <double>[130, 120, 140];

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
      label: AppStrings.mergeHistoryLoading,
      child: ExcludeSemantics(
        child: _Card(
          children: <Widget>[
            for (int i = 0; i < rows; i++)
              Container(
                width: double.infinity,
                padding: const EdgeInsets.symmetric(
                  horizontal: 15,
                  vertical: 13,
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    _bar(_titleWidths[i % 3], 14),
                    const SizedBox(height: 8),
                    _bar(_metaWidths[i % 3], 11),
                    if (i % 3 != 2) ...<Widget>[
                      const SizedBox(height: 8),
                      _bar(90, 28, radius: 99),
                    ],
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _EntryRow extends StatelessWidget {
  const _EntryRow({required this.row, required this.isLocked, super.key});

  final _RowData row;

  /// Hay un undo en vuelo en alguna fila: ninguna otra se puede pulsar.
  final bool isLocked;

  @override
  Widget build(BuildContext context) {
    final DateTime? undoneAt = row.undoneAt;
    final bool isUndone = undoneAt != null;
    final String? blockedText = row.blockedText;
    final bool isJustUndone = row.isJustUndone;
    final String? note = row.note;
    final String chipText = isUndone
        ? AppStrings.mergeHistoryUndone(undoneAt, DateTime.now())
        : AppStrings.mergeHistoryMerged;

    final Widget content = Padding(
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Expanded(
                child: Text(
                  row.title,
                  style: AppTypography.body.copyWith(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                    height: 1.3,
                    color: AppColors.textPrimary,
                  ),
                ),
              ),
              const SizedBox(width: 10),
              _Chip(text: chipText, isDone: !isUndone),
            ],
          ),
          const SizedBox(height: 8),
          Text(
            AppStrings.mergeHistoryMeta(row.mergedAt, row.actor),
            style: AppTypography.caption.copyWith(
              fontSize: 12,
              fontWeight: FontWeight.w500,
              color: AppColors.textMuted,
            ),
          ),
          if (isUndone && isJustUndone) ...<Widget>[
            const SizedBox(height: 8),
            Semantics(
              liveRegion: true,
              child: Text(
                AppStrings.mergeHistoryPairBack,
                style: AppTypography.caption.copyWith(
                  fontSize: 12,
                  color: AppColors.textMuted,
                ),
              ),
            ),
          ] else if (!isUndone && row.canUndo) ...<Widget>[
            const SizedBox(height: 8),
            _UndoButton(
              isUndoing: row.isUndoing,
              isLocked: isLocked,
              onTap: row.onUndo,
            ),
          ] else if (!isUndone && blockedText != null) ...<Widget>[
            const SizedBox(height: 8),
            _ReasonText(text: blockedText, color: AppColors.warningLight),
          ],
          if (note != null) ...<Widget>[
            const SizedBox(height: 8),
            _ReasonText(text: note, color: AppColors.failedLight),
          ],
        ],
      ),
    );

    return AnimatedContainer(
      duration: _isMotionReduced(context) ? Duration.zero : _highlightDuration,
      decoration: BoxDecoration(
        color: isJustUndone ? AppColors.tint(AppColors.success, 0.08) : null,
        border: Border(
          left: BorderSide(
            color: isJustUndone ? AppColors.success : Colors.transparent,
            width: 3,
          ),
          bottom: const BorderSide(color: AppColors.rowDivider),
        ),
      ),
      child: content,
    );
  }
}

class _Chip extends StatelessWidget {
  const _Chip({required this.text, required this.isDone});

  /// `isDone` es «Merged» (verde); lo contrario es «Undone» (neutro).
  final String text;
  final bool isDone;

  @override
  Widget build(BuildContext context) {
    final Color color = isDone ? AppColors.success : AppColors.textSecondary;
    return Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: isDone ? AppColors.tint(color, 0.14) : AppColors.ghostFill,
          borderRadius: BorderRadius.circular(99),
        ),
        child: Text(
          text,
          style: AppTypography.chip.copyWith(fontSize: 10.5, color: color),
        ),
      ),
    );
  }
}

class _ReasonText extends StatelessWidget {
  const _ReasonText({required this.text, required this.color});

  final String text;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      liveRegion: true,
      child: Text(
        text,
        style: AppTypography.caption.copyWith(
          fontSize: 12,
          fontWeight: FontWeight.w600,
          height: 1.45,
          color: color,
        ),
      ),
    );
  }
}

/// «Undo merge» / «Undoing…». Mientras hay un undo en vuelo en cualquier fila,
/// todas quedan atenuadas y sin respuesta (05f).
class _UndoButton extends StatelessWidget {
  const _UndoButton({
    required this.isUndoing,
    required this.isLocked,
    required this.onTap,
  });

  final bool isUndoing;
  final bool isLocked;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final String label = isUndoing
        ? AppStrings.mergeHistoryUndoing
        : AppStrings.mergeHistoryUndoMerge;
    return Align(
      alignment: Alignment.centerLeft,
      child: Semantics(
        button: true,
        enabled: !isLocked,
        label: label,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: isLocked ? null : onTap,
          child: Opacity(
            opacity: isLocked && !isUndoing ? 0.45 : 1,
            child: Container(
              constraints: const BoxConstraints(minHeight: 32),
              padding: const EdgeInsets.symmetric(horizontal: 12),
              decoration: BoxDecoration(
                color: AppColors.tint(AppColors.blue, 0.16),
                borderRadius: BorderRadius.circular(99),
              ),
              child: ExcludeSemantics(
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    if (isUndoing) ...<Widget>[
                      Container(
                        width: 11,
                        height: 11,
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          border: Border.all(
                            color: AppColors.tint(AppColors.blueLight, 0.3),
                            width: 2,
                          ),
                        ),
                      ),
                      const SizedBox(width: 7),
                    ],
                    Text(
                      label,
                      style: AppTypography.chip.copyWith(
                        fontSize: 11.5,
                        color: AppColors.blueLight,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
