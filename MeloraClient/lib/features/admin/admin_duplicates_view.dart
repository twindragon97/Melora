/// «Duplicates» en móvil (M24d C1, maqueta `docs/design/m24d-mobile.html` 02):
/// pestañas Tracks / Artists, un par por fila con su señal en texto, «Compare»
/// y «Not a duplicate». Descartar saca la fila animada y deja un aviso con
/// «Undo» de 5 s (guía de feedback R1, R3, R4, R5, R10, R11).
///
/// Cada pestaña lee su propio proveedor y conserva su lista y su posición de
/// scroll al cambiar de la una a la otra. Artists no se pide hasta que se abre
/// por primera vez.
///
/// «Compare» de pistas abre 03 (`AdminMergeCompareView`) salvo que se pase
/// [AdminDuplicatesView.onCompare]. El de artistas abre 03c/03d
/// (`AdminMergeCompareArtistsView`) salvo que se pase
/// [AdminDuplicatesView.onCompareArtists].
/// «Merge history» abre 05 (`AdminMergeHistoryView`) salvo que se pase
/// [AdminDuplicatesView.onOpenHistory].
/// La sección «Dismissed (n)» con «Restore» (02g) no está en esta pieza.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_duplicates_repository.dart';
import '../../state/admin_duplicate_artists.dart';
import '../../state/admin_duplicates.dart';
import '../../ui/artwork_image.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';
import '../profile/sub_page.dart' show AdminBadge;
import 'admin_duplicates_shared.dart';
import 'admin_merge_compare_artists_view.dart';
import 'admin_merge_compare_view.dart';
import 'admin_merge_history_view.dart';

const double _loadMoreExtent = 400;

/// Los `kind` de señal que manda el servidor para pares de artistas.
const String _signalSameName = 'same_name';
const String _signalSameMbid = 'same_mbid';

enum _DuplicatesTab { tracks, artists }

class AdminDuplicatesView extends ConsumerStatefulWidget {
  const AdminDuplicatesView({
    this.onCompare,
    this.onCompareArtists,
    this.onOpenHistory,
    super.key,
  });

  /// Lleva a 03. `null`: abre `AdminMergeCompareView`.
  final void Function(DuplicatePair pair)? onCompare;

  /// Lleva a 03c/03d. `null`: abre `AdminMergeCompareArtistsView`.
  final void Function(DuplicateArtistPair pair)? onCompareArtists;

  /// Lleva a 05. `null`: abre `AdminMergeHistoryView`.
  final VoidCallback? onOpenHistory;

  @override
  ConsumerState<AdminDuplicatesView> createState() =>
      _AdminDuplicatesViewState();
}

class _AdminDuplicatesViewState extends ConsumerState<AdminDuplicatesView> {
  _DuplicatesTab _tab = _DuplicatesTab.tracks;
  bool _hasOpenedArtists = false;

  void _selectTab(_DuplicatesTab tab) {
    if (tab == _tab) {
      return;
    }
    setState(() {
      _tab = tab;
      _hasOpenedArtists = _hasOpenedArtists || tab == _DuplicatesTab.artists;
    });
  }

  void _compareTracks(DuplicatePair pair) {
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

  void _compareArtists(DuplicateArtistPair pair) {
    final void Function(DuplicateArtistPair)? handler = widget.onCompareArtists;
    if (handler != null) {
      handler(pair);
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (BuildContext _) => AdminMergeCompareArtistsView(pair: pair),
      ),
    );
  }

  void _openHistory() {
    final VoidCallback? handler = widget.onOpenHistory;
    if (handler != null) {
      handler();
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (BuildContext _) => AdminMergeHistoryView(
          initialKind: _tab == _DuplicatesTab.artists
              ? DuplicateKind.artist
              : DuplicateKind.track,
        ),
      ),
    );
  }

  /// El «Undo» vive aquí y no dentro de cada pestaña: así sigue visible
  /// mientras su ventana está viva aunque el admin cambie de pestaña. Si hay
  /// uno en cada una, manda el de la pestaña abierta.
  _PendingUndo? _pendingUndo() {
    final String? trackKey = ref
        .watch(adminDuplicatesProvider)
        .undoable
        ?.pairKey;
    final String? artistKey = _hasOpenedArtists
        ? ref.watch(adminDuplicateArtistsProvider).undoable?.pairKey
        : null;
    final _PendingUndo? tracks = trackKey == null
        ? null
        : _PendingUndo(_DuplicatesTab.tracks, trackKey);
    final _PendingUndo? artists = artistKey == null
        ? null
        : _PendingUndo(_DuplicatesTab.artists, artistKey);
    return _tab == _DuplicatesTab.artists
        ? artists ?? tracks
        : tracks ?? artists;
  }

  /// Al deshacer se vuelve a la pestaña del par, para que se vea volver.
  void _undo(_DuplicatesTab tab) {
    if (tab == _DuplicatesTab.tracks) {
      ref.read(adminDuplicatesProvider.notifier).undo();
    } else {
      ref.read(adminDuplicateArtistsProvider.notifier).undo();
    }
    _selectTab(tab);
  }

  @override
  Widget build(BuildContext context) {
    final _PendingUndo? pending = _pendingUndo();
    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: Stack(
          children: <Widget>[
            IndexedStack(
              index: _tab.index,
              sizing: StackFit.expand,
              children: <Widget>[
                _TracksTab(
                  onSelectTab: _selectTab,
                  onOpenHistory: _openHistory,
                  onCompare: _compareTracks,
                ),
                if (_hasOpenedArtists)
                  _ArtistsTab(
                    onSelectTab: _selectTab,
                    onOpenHistory: _openHistory,
                    onCompare: _compareArtists,
                  )
                else
                  const SizedBox.shrink(),
              ],
            ),
            if (pending != null)
              _UndoToast(
                key: ValueKey<String>(pending.pairKey),
                onUndo: () => _undo(pending.tab),
              ),
          ],
        ),
      ),
    );
  }
}

/// El descarte que se puede deshacer ahora: de qué pestaña es y qué par.
class _PendingUndo {
  const _PendingUndo(this.tab, this.pairKey);

  final _DuplicatesTab tab;
  final String pairKey;
}

class _TracksTab extends ConsumerWidget {
  const _TracksTab({
    required this.onSelectTab,
    required this.onOpenHistory,
    required this.onCompare,
  });

  final void Function(_DuplicatesTab tab) onSelectTab;
  final VoidCallback onOpenHistory;
  final void Function(DuplicatePair pair) onCompare;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final DuplicatesState state = ref.watch(adminDuplicatesProvider);
    final AdminDuplicatesController controller = ref.read(
      adminDuplicatesProvider.notifier,
    );
    return _DuplicatesBody(
      tab: _DuplicatesTab.tracks,
      onSelectTab: onSelectTab,
      onOpenHistory: onOpenHistory,
      phase: duplicatesPhase(state),
      isForbidden: false,
      total: state.total,
      pairChanged: state.pairChanged,
      hasStaleNotice: state.hasStaleNotice,
      isLoadingMore: state.isLoadingMore,
      emptyHint: AppStrings.duplicatesEmptyHint,
      onRefresh: controller.refresh,
      onLoadMore: controller.loadMore,
      rows: <Widget>[
        for (final DuplicatePair pair in state.pairs)
          _PairRow(
            key: ValueKey<String>(pair.pairKey),
            thumbs: _Thumbs(
              first: _ThumbSource(pair.a.artwork?.artworkId, pair.a.title),
              second: _ThumbSource(pair.b.artwork?.artworkId, pair.b.title),
              isCircle: false,
            ),
            title: pair.a.title,
            subtitle: pair.a.artistName,
            signal: pair.signals.isEmpty
                ? ''
                : pair.signals.first.durationDeltaMs == null
                ? ''
                : AppStrings.duplicatesSignal(
                    pair.signals.first.durationDeltaMs!,
                  ),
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

class _ArtistsTab extends ConsumerWidget {
  const _ArtistsTab({
    required this.onSelectTab,
    required this.onOpenHistory,
    required this.onCompare,
  });

  final void Function(_DuplicatesTab tab) onSelectTab;
  final VoidCallback onOpenHistory;
  final void Function(DuplicateArtistPair pair) onCompare;

  static String _signalText(DuplicateArtistPair pair) =>
      AppStrings.duplicatesArtistSignal(
        hasSameName: pair.signals.any(
          (DuplicateSignal signal) => signal.kind == _signalSameName,
        ),
        hasSameMbid: pair.signals.any(
          (DuplicateSignal signal) => signal.kind == _signalSameMbid,
        ),
      );

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final ArtistDuplicatesState state = ref.watch(
      adminDuplicateArtistsProvider,
    );
    final AdminDuplicateArtistsController controller = ref.read(
      adminDuplicateArtistsProvider.notifier,
    );
    return _DuplicatesBody(
      tab: _DuplicatesTab.artists,
      onSelectTab: onSelectTab,
      onOpenHistory: onOpenHistory,
      phase: artistDuplicatesPhase(state),
      isForbidden: state.isForbidden,
      total: state.total,
      pairChanged: state.pairChanged,
      hasStaleNotice: state.hasStaleNotice,
      isLoadingMore: state.isLoadingMore,
      emptyHint: AppStrings.duplicatesEmptyHintArtists,
      onRefresh: controller.refresh,
      onLoadMore: controller.loadMore,
      rows: <Widget>[
        for (final DuplicateArtistPair pair in state.pairs)
          _PairRow(
            key: ValueKey<String>(pair.pairKey),
            thumbs: _Thumbs(
              first: _ThumbSource(pair.a.artwork?.artworkId, pair.a.name),
              second: _ThumbSource(pair.b.artwork?.artworkId, pair.b.name),
              isCircle: true,
            ),
            title: pair.a.name,
            subtitle: AppStrings.duplicatesArtistsSubtitle,
            signal: _signalText(pair),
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

/// Una pestaña entera: cabecera, selector, avisos y lista. El aviso de «Undo»
/// no está aquí sino en la vista, para que sobreviva al cambio de pestaña.
/// Es la misma disposición para pistas y artistas; lo que cambia llega ya
/// resuelto. Tiene su propio scroll, que `IndexedStack` conserva.
class _DuplicatesBody extends StatefulWidget {
  const _DuplicatesBody({
    required this.tab,
    required this.onSelectTab,
    required this.onOpenHistory,
    required this.phase,
    required this.isForbidden,
    required this.total,
    required this.pairChanged,
    required this.hasStaleNotice,
    required this.isLoadingMore,
    required this.emptyHint,
    required this.onRefresh,
    required this.onLoadMore,
    required this.rows,
  });

  final _DuplicatesTab tab;
  final void Function(_DuplicatesTab tab) onSelectTab;
  final VoidCallback onOpenHistory;
  final DuplicatesPhase phase;
  final bool isForbidden;
  final int total;
  final bool pairChanged;
  final bool hasStaleNotice;
  final bool isLoadingMore;
  final String emptyHint;
  final VoidCallback onRefresh;
  final VoidCallback onLoadMore;
  final List<Widget> rows;

  @override
  State<_DuplicatesBody> createState() => _DuplicatesBodyState();
}

class _DuplicatesBodyState extends State<_DuplicatesBody> {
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
    final bool isLoading = widget.phase == DuplicatesPhase.loading;
    final bool isFailed = widget.phase == DuplicatesPhase.failed;
    final bool isEmpty = widget.phase == DuplicatesPhase.empty;
    final bool showList = widget.phase == DuplicatesPhase.list;

    // El estado de carga lleva la insignia «Admin» y nada más (02a).
    final Widget trailing = isLoading
        ? const AdminBadge()
        : _Pill(
            label: AppStrings.duplicatesMergeHistory,
            onTap: widget.onOpenHistory,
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
      _Tabs(selected: widget.tab, onSelect: widget.onSelectTab),
      if (widget.pairChanged && showList)
        const _Note(
          title: AppStrings.duplicatesPairChangedTitle,
          body: AppStrings.duplicatesPairChangedBody,
          color: AppColors.warning,
          textColor: AppColors.warningLight,
        ),
      if (widget.hasStaleNotice && showList)
        const _Note(
          title: AppStrings.mergeStaleTitle,
          body: AppStrings.mergeStaleBody,
          color: AppColors.warning,
          textColor: AppColors.warningLight,
        ),
      if (isLoading) const _Skeleton(),
      if (isFailed && widget.isForbidden)
        const _Note(
          title: AppStrings.duplicatesForbiddenTitle,
          body: AppStrings.duplicatesForbiddenBody,
          color: AppColors.error,
          textColor: AppColors.failedLight,
        ),
      if (isFailed && !widget.isForbidden) ...<Widget>[
        const _Note(
          title: AppStrings.duplicatesLoadFailedTitle,
          body: AppStrings.duplicatesLoadFailedBody,
          color: AppColors.error,
          textColor: AppColors.failedLight,
        ),
        _SecondaryButton(
          label: AppStrings.duplicatesTryAgain,
          onTap: widget.onRefresh,
        ),
      ],
      if (isEmpty) _EmptyCard(hint: widget.emptyHint),
      if (showList) ...<Widget>[
        _CountLabel(count: widget.total),
        _Card(children: widget.rows),
        if (widget.isLoadingMore) const _Skeleton(rows: 1),
        if (widget.pairChanged)
          _SecondaryButton(
            label: AppStrings.duplicatesRefresh,
            onTap: widget.onRefresh,
          ),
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

/// «Tracks / Artists» (02b, 02i). Cambiar de pestaña es inmediato: la lista de
/// cada una ya existe o se pide al abrirla.
class _Tabs extends StatelessWidget {
  const _Tabs({required this.selected, required this.onSelect});

  final _DuplicatesTab selected;
  final void Function(_DuplicatesTab tab) onSelect;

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
            isSelected: selected == _DuplicatesTab.tracks,
            onTap: () => onSelect(_DuplicatesTab.tracks),
          ),
          _TabButton(
            label: AppStrings.duplicatesTabArtists,
            isSelected: selected == _DuplicatesTab.artists,
            onTap: () => onSelect(_DuplicatesTab.artists),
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
  const _EmptyCard({required this.hint});

  final String hint;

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
            hint,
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

/// Lo que hace falta para pintar una miniatura: el id de carátula y el texto de
/// las iniciales de respaldo.
class _ThumbSource {
  const _ThumbSource(this.artworkId, this.fallbackText);

  final String? artworkId;
  final String fallbackText;
}

/// Las dos miniaturas solapadas de un par. Cuadradas para pistas, redondas
/// para artistas (la clase `av` de la maqueta 02i).
class _Thumbs extends StatelessWidget {
  const _Thumbs({
    required this.first,
    required this.second,
    required this.isCircle,
  });

  final _ThumbSource first;
  final _ThumbSource second;
  final bool isCircle;

  Widget _thumb(_ThumbSource source, {required bool overlap}) {
    return Padding(
      padding: EdgeInsets.only(left: overlap ? 30 : 0),
      child: Container(
        width: 44,
        height: 44,
        padding: const EdgeInsets.all(2),
        decoration: BoxDecoration(
          color: AppColors.surface,
          shape: isCircle ? BoxShape.circle : BoxShape.rectangle,
          borderRadius: isCircle ? null : BorderRadius.circular(10),
        ),
        child: ArtworkImage.server(
          artworkId: source.artworkId,
          fallbackText: source.fallbackText,
          size: 40,
          circle: isCircle,
          radius: isCircle ? null : BorderRadius.circular(8),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: 74,
      height: 44,
      child: Stack(
        children: <Widget>[
          _thumb(first, overlap: false),
          _thumb(second, overlap: true),
        ],
      ),
    );
  }
}

/// Una fila de par, de pistas o de artistas. Al empezar a salir se desvanece y
/// se desliza 24 px y luego pliega su alto (02f); con movimiento reducido sale
/// en seco.
class _PairRow extends StatefulWidget {
  const _PairRow({
    required this.thumbs,
    required this.title,
    required this.subtitle,
    required this.signal,
    required this.isLeaving,
    required this.mark,
    required this.onCompare,
    required this.onDismiss,
    required this.onRetryUndo,
    required this.onLeft,
    super.key,
  });

  final Widget thumbs;
  final String title;
  final String subtitle;

  /// Vacío: no se pinta la píldora de señal.
  final String signal;
  final bool isLeaving;
  final DuplicateMark? mark;
  final VoidCallback onCompare;
  final VoidCallback onDismiss;
  final VoidCallback onRetryUndo;
  final VoidCallback onLeft;

  @override
  State<_PairRow> createState() => _PairRowState();
}

class _PairRowState extends State<_PairRow> {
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

  @override
  Widget build(BuildContext context) {
    final bool isChanged = widget.mark == DuplicateMark.changed;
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
              widget.thumbs,
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      widget.title,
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
                      widget.subtitle,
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
            if (widget.signal.isNotEmpty) ...<Widget>[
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
                  widget.signal,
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
