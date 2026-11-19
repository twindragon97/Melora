/// «Merge history» en escritorio (M24d C6, maqueta `docs/design/m24d-desktop.html`
/// D05b-D05h): tabla de cinco columnas (Merge, When, By, Status y la acción),
/// la más reciente primero.
///
/// Las reglas son las de `AdminMergeHistoryController` y se reutilizan tal
/// cual: la razón de un bloqueo sale del servidor (`undo_blocked_by` del
/// listado o el `reason` del `409`), nunca de lo que haya en pantalla, y el
/// del `409` queda bajo la fila hasta el siguiente intento. El actor se
/// enseña como lo manda el servidor, también «deleted user».
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_duplicates_repository.dart';
import '../../state/admin_merge_history.dart';
import '../../ui/hoverable.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';
import 'admin_duplicates_shared.dart';
import 'admin_server_hub.dart' show ServerBreadcrumb;

const double _loadMoreExtent = 400;
const double _columnGap = 16;
const double _dateColumnWidth = 150;
const double _actorColumnWidth = 150;
const double _actionColumnWidth = 200;
const Duration _highlightDuration = Duration(milliseconds: 300);

enum _HistoryTab { tracks, artists }

/// Lo que una pestaña necesita para pintarse: cada una lo saca de su propio
/// estado, así que ninguna ve ni pisa el de la otra.
class _HistoryPage {
  const _HistoryPage({
    required this.load,
    required this.isLoadingMore,
    required this.isLocked,
    required this.rows,
    required this.onRefresh,
    required this.onLoadMore,
  });

  final MergeHistoryLoad load;
  final bool isLoadingMore;
  final bool isLocked;
  final List<_RowData> rows;
  final VoidCallback onRefresh;
  final VoidCallback onLoadMore;
}

class _RowData {
  const _RowData({
    required this.mergeId,
    required this.title,
    required this.kindLine,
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
  final String kindLine;
  final DateTime mergedAt;
  final String actor;
  final DateTime? undoneAt;
  final bool canUndo;
  final String? blockedText;
  final bool isUndoing;
  final bool isJustUndone;
  final String? note;
  final VoidCallback onUndo;
}

/// Pestañas Tracks / Artists (D-377, desviación consciente de D05b, que
/// dibuja una lista mezclada: el servidor sirve un tipo por petición y
/// mezclarlos pediría dos cursores). La de artistas no se pide hasta abrirla.
class AdminMergeHistoryDesktopView extends ConsumerStatefulWidget {
  const AdminMergeHistoryDesktopView({
    this.initialKind = DuplicateKind.track,
    super.key,
  });

  /// La pestaña con la que abre: la del tipo desde el que se llegó.
  final DuplicateKind initialKind;

  @override
  ConsumerState<AdminMergeHistoryDesktopView> createState() =>
      _AdminMergeHistoryDesktopViewState();
}

class _AdminMergeHistoryDesktopViewState
    extends ConsumerState<AdminMergeHistoryDesktopView> {
  late _HistoryTab _tab = widget.initialKind == DuplicateKind.artist
      ? _HistoryTab.artists
      : _HistoryTab.tracks;

  /// Una vez abierta, la pestaña de artistas se sigue observando aunque se
  /// vuelva a pistas, para que su estado (autoDispose) no se pierda.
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

  _HistoryPage _tracksPage() {
    final MergeHistoryState state = ref.watch(adminMergeHistoryProvider);
    final AdminMergeHistoryController controller = ref.read(
      adminMergeHistoryProvider.notifier,
    );
    return _HistoryPage(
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
            kindLine: AppStrings.mergeHistoryKindTrack(
              entry.survivor.artistName,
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

  _HistoryPage _artistsPage() {
    final ArtistMergeHistoryState state = ref.watch(
      adminArtistMergeHistoryProvider,
    );
    final AdminArtistMergeHistoryController controller = ref.read(
      adminArtistMergeHistoryProvider.notifier,
    );
    return _HistoryPage(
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
            kindLine: AppStrings.mergeHistoryKindArtist,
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

  @override
  Widget build(BuildContext context) {
    final _HistoryPage tracks = _tracksPage();
    final _HistoryPage? artists = _hasOpenedArtists ? _artistsPage() : null;
    final _HistoryPage page = _tab == _HistoryTab.artists && artists != null
        ? artists
        : tracks;
    final bool isEmpty =
        page.load == MergeHistoryLoad.loaded && page.rows.isEmpty;

    return NotificationListener<ScrollNotification>(
      onNotification: (ScrollNotification notification) {
        if (notification.metrics.extentAfter < _loadMoreExtent) {
          page.onLoadMore();
        }
        return false;
      },
      child: SubPage(
        title: AppStrings.mergeHistoryTitle,
        isAdmin: true,
        desktopBreadcrumb: const _Breadcrumb(),
        children: <Widget>[
          _Tabs(selected: _tab, onSelect: _selectTab),
          if (page.load == MergeHistoryLoad.loading) const _Skeleton(),
          if (page.load == MergeHistoryLoad.failed)
            _LoadFailed(onTryAgain: page.onRefresh),
          if (isEmpty) const _EmptyCard(),
          if (page.load == MergeHistoryLoad.loaded && !isEmpty) ...<Widget>[
            _Card(
              children: <Widget>[
                const _HeaderRow(),
                for (final _RowData row in page.rows)
                  _EntryRow(
                    key: ValueKey<String>('${_tab.name}-${row.mergeId}'),
                    row: row,
                    isLocked: page.isLocked,
                  ),
              ],
            ),
            if (page.isLoadingMore) const _Skeleton(rows: 1),
          ],
        ],
      ),
    );
  }
}

/// «Tracks / Artists»: segmentado de ancho fijo, cambiar es inmediato.
class _Tabs extends StatelessWidget {
  const _Tabs({required this.selected, required this.onSelect});

  final _HistoryTab selected;
  final void Function(_HistoryTab tab) onSelect;

  @override
  Widget build(BuildContext context) {
    return Align(
      alignment: Alignment.centerLeft,
      child: Container(
        width: 280,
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
        label: label,
        child: Hoverable(
          onTap: onTap,
          builder: (bool hovered) => ExcludeSemantics(
            child: Container(
              height: 34,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: isSelected
                    ? AppColors.tint(AppColors.blue, 0.2)
                    : hovered
                    ? AppColors.ghostFillStrong
                    : Colors.transparent,
                borderRadius: BorderRadius.circular(11),
              ),
              child: Text(
                label,
                style: AppTypography.chip.copyWith(
                  fontSize: 12.5,
                  color: isSelected ? AppColors.blueNote : AppColors.textMuted,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// «Server › Duplicates › Merge history»: «Duplicates» vuelve a la lista.
class _Breadcrumb extends StatelessWidget {
  const _Breadcrumb();

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        const ServerBreadcrumb(),
        const SizedBox(width: 6),
        Semantics(
          button: true,
          child: Hoverable(
            onTap: () => Navigator.of(context).maybePop(),
            builder: (bool hovered) => Text(
              AppStrings.mergeHistoryBreadcrumbDuplicates,
              style: AppTypography.chip.copyWith(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                color: hovered ? AppColors.textSecondary : AppColors.textFaint,
              ),
            ),
          ),
        ),
      ],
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

/// Las cinco columnas de la maqueta (`.hr`): 1.6fr, 150, 150, 1.1fr, 200.
class _Columns extends StatelessWidget {
  const _Columns({
    required this.merge,
    required this.when,
    required this.by,
    required this.status,
    required this.action,
  });

  final Widget merge;
  final Widget when;
  final Widget by;
  final Widget status;
  final Widget action;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        Expanded(flex: 16, child: merge),
        const SizedBox(width: _columnGap),
        SizedBox(width: _dateColumnWidth, child: when),
        const SizedBox(width: _columnGap),
        SizedBox(width: _actorColumnWidth, child: by),
        const SizedBox(width: _columnGap),
        Expanded(
          flex: 11,
          child: Align(alignment: Alignment.centerLeft, child: status),
        ),
        const SizedBox(width: _columnGap),
        SizedBox(width: _actionColumnWidth, child: action),
      ],
    );
  }
}

class _HeaderRow extends StatelessWidget {
  const _HeaderRow();

  static Widget _cell(String label) => Text(
    label.toUpperCase(),
    style: AppTypography.overline.copyWith(
      fontSize: 10.5,
      letterSpacing: 1.2,
      color: AppColors.textFaint,
    ),
  );

  @override
  Widget build(BuildContext context) {
    return Container(
      constraints: const BoxConstraints(minHeight: 40),
      padding: const EdgeInsets.symmetric(horizontal: 18),
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: AppColors.rowDivider)),
      ),
      child: _Columns(
        merge: _cell(AppStrings.mergeHistoryColMerge),
        when: _cell(AppStrings.mergeHistoryColWhen),
        by: _cell(AppStrings.mergeHistoryColBy),
        status: _cell(AppStrings.mergeHistoryColStatus),
        action: const SizedBox.shrink(),
      ),
    );
  }
}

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
            Expanded(
              child: Text(
                '⚠ ${AppStrings.mergeHistoryLoadFailedDesktop}',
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
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 56),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Text(
        AppStrings.mergeHistoryEmptyTitle,
        textAlign: TextAlign.center,
        style: AppTypography.sectionTitle.copyWith(
          fontSize: 18,
          fontWeight: FontWeight.w800,
        ),
      ),
    );
  }
}

/// Esqueleto de carga (D05c): barras sin ningún texto ni número.
class _Skeleton extends StatelessWidget {
  const _Skeleton({this.rows = 3});

  final int rows;

  static const List<double> _titleWidths = <double>[260, 220, 240];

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
            if (rows > 1) const _HeaderRow(),
            for (int i = 0; i < rows; i++)
              Container(
                constraints: const BoxConstraints(minHeight: 66),
                padding: const EdgeInsets.symmetric(
                  horizontal: 18,
                  vertical: 10,
                ),
                decoration: const BoxDecoration(
                  border: Border(
                    bottom: BorderSide(color: AppColors.rowDivider),
                  ),
                ),
                child: _Columns(
                  merge: Align(
                    alignment: Alignment.centerLeft,
                    child: _bar(_titleWidths[i % 3], 13),
                  ),
                  when: Align(
                    alignment: Alignment.centerLeft,
                    child: _bar(110, 12),
                  ),
                  by: Align(
                    alignment: Alignment.centerLeft,
                    child: _bar(60, 12),
                  ),
                  status: _bar(90, 22, radius: 99),
                  action: const SizedBox.shrink(),
                ),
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
  final VoidCallback? onTap;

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
            child: Text(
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

class _EntryRow extends StatelessWidget {
  const _EntryRow({required this.row, required this.isLocked, super.key});

  final _RowData row;

  /// Hay un undo en vuelo en alguna fila: ninguna otra se puede pulsar.
  final bool isLocked;

  bool get isUndoing => row.isUndoing;
  bool get isJustUndone => row.isJustUndone;

  static TextStyle get _hint => AppTypography.caption.copyWith(
    fontSize: 12,
    height: 1.45,
    color: AppColors.textMuted,
  );

  Widget _action() {
    final String? blockedText = row.blockedText;
    if (row.undoneAt != null) {
      return isJustUndone
          ? Semantics(
              liveRegion: true,
              child: Text(
                AppStrings.mergeHistoryPairBackDesktop,
                textAlign: TextAlign.right,
                style: _hint,
              ),
            )
          : const SizedBox.shrink();
    }
    if (row.canUndo) {
      return Align(
        alignment: Alignment.centerRight,
        child: _UndoPill(
          isUndoing: isUndoing,
          isLocked: isLocked,
          onTap: row.onUndo,
        ),
      );
    }
    if (blockedText != null) {
      return Semantics(
        liveRegion: true,
        child: Text(blockedText, textAlign: TextAlign.right, style: _hint),
      );
    }
    return const SizedBox.shrink();
  }

  @override
  Widget build(BuildContext context) {
    final DateTime? undoneAt = row.undoneAt;
    final bool isUndone = undoneAt != null;
    final String? persistentNote = row.note;

    final Widget cells = Container(
      constraints: const BoxConstraints(minHeight: 66),
      padding: EdgeInsets.fromLTRB(18, 10, 18, persistentNote == null ? 10 : 0),
      child: _Columns(
        merge: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(
              row.title,
              style: AppTypography.body.copyWith(
                fontSize: 13.5,
                fontWeight: FontWeight.w600,
                color: AppColors.textPrimary,
              ),
            ),
            const SizedBox(height: 3),
            Text(
              row.kindLine,
              style: AppTypography.caption.copyWith(
                fontSize: 12,
                color: AppColors.textMuted,
              ),
            ),
          ],
        ),
        when: Text(AppStrings.mergeHistoryWhen(row.mergedAt), style: _hint),
        by: Text(row.actor, style: _hint),
        status: _StatusChip(
          text: isUndone
              ? AppStrings.mergeHistoryUndoneChip(undoneAt)
              : AppStrings.mergeHistoryMergedChip,
          isDone: !isUndone,
        ),
        action: _action(),
      ),
    );

    return AnimatedContainer(
      duration: isDuplicatesMotionReduced(context)
          ? Duration.zero
          : _highlightDuration,
      decoration: BoxDecoration(
        color: isJustUndone
            ? AppColors.tint(AppColors.keepGreen, 0.08)
            : isUndoing
            ? AppColors.tint(AppColors.blue, 0.1)
            : null,
        border: Border(
          left: BorderSide(
            color: isJustUndone
                ? AppColors.keepGreen
                : isUndoing
                ? AppColors.blue
                : Colors.transparent,
            width: 3,
          ),
          bottom: const BorderSide(color: AppColors.rowDivider),
        ),
      ),
      child: Opacity(
        opacity: isJustUndone ? 0.65 : 1,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            cells,
            if (persistentNote != null)
              Padding(
                padding: const EdgeInsets.fromLTRB(18, 0, 18, 14),
                child: _Persist(persistentNote),
              ),
          ],
        ),
      ),
    );
  }
}

/// `.persist`: la razón que dio el servidor, hasta el siguiente intento.
class _Persist extends StatelessWidget {
  const _Persist(this.text);

  final String text;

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
        child: Text(
          '⚠ $text',
          style: AppTypography.body.copyWith(
            fontSize: 12.5,
            fontWeight: FontWeight.w600,
            height: 1.45,
            color: AppColors.failedLight,
          ),
        ),
      ),
    );
  }
}

/// `isDone` es «✓ Merged» (verde); lo contrario es «↶ Undone» (neutro).
class _StatusChip extends StatelessWidget {
  const _StatusChip({required this.text, required this.isDone});

  final String text;
  final bool isDone;

  @override
  Widget build(BuildContext context) {
    final Color color = isDone ? AppColors.keepGreen : AppColors.textSecondary;
    return Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: isDone ? AppColors.tint(color, 0.13) : AppColors.ghostFill,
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

/// «Undo merge» / «Undoing…». Mientras hay un undo en vuelo en cualquier fila,
/// todas quedan atenuadas y sin respuesta (D05f).
class _UndoPill extends StatelessWidget {
  const _UndoPill({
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
    return Semantics(
      button: true,
      enabled: !isLocked,
      label: label,
      child: Hoverable(
        onTap: isLocked ? null : onTap,
        builder: (bool hovered) => Opacity(
          opacity: isLocked ? 0.45 : 1,
          child: Container(
            height: 32,
            padding: const EdgeInsets.symmetric(horizontal: 13),
            decoration: BoxDecoration(
              color: hovered && !isLocked
                  ? AppColors.ghostFillStrong
                  : AppColors.ghostFill,
              borderRadius: BorderRadius.circular(99),
            ),
            child: ExcludeSemantics(
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  if (isUndoing) ...<Widget>[
                    Container(
                      width: 12,
                      height: 12,
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        border: Border.all(
                          color: AppColors.tint(AppColors.textSecondary, 0.35),
                          width: 2,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                  ],
                  Text(
                    label,
                    style: AppTypography.chip.copyWith(
                      fontSize: 11.5,
                      color: AppColors.textSecondary,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
