/// «Compare» de artistas en móvil (M24d C7-4a, maqueta 03c/03d de
/// `docs/design/m24d-mobile.html`).
///
/// Solo pinta, preselecciona y bloquea. Quién se queda lo propone el servidor
/// (`suggested_survivor_id`) y si hay conflicto de MusicBrainz lo dice
/// `blocked`: el cliente no re-deriva ninguna de las dos cosas. «Merge» abre la
/// confirmación (04c), que hace la llamada y se cierra con el resultado
/// (C7-4b).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_duplicates_repository.dart';
import '../../state/admin_duplicate_artists.dart';
import '../../state/admin_merge_history.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';
import 'admin_merge_compare_view.dart' show mergeReasonMaxLength;

const double _columnGap = 10;
const double _avatarSize = 84;

enum _Load { loading, loaded, failed }

class AdminMergeCompareArtistsView extends ConsumerStatefulWidget {
  const AdminMergeCompareArtistsView({required this.pair, super.key});

  final DuplicateArtistPair pair;

  @override
  ConsumerState<AdminMergeCompareArtistsView> createState() =>
      _AdminMergeCompareArtistsViewState();
}

class _AdminMergeCompareArtistsViewState
    extends ConsumerState<AdminMergeCompareArtistsView> {
  ArtistMergePreview? _preview;
  _Load _load = _Load.loading;

  /// Quién se queda. Empieza en lo que propone el servidor.
  String? _survivorId;

  /// El servidor dijo `merge.mbid_conflict` al fusionar: es el mismo estado que
  /// `blocked` (03d), así que se pinta igual y «Merge» queda apagado.
  bool _hasMbidConflict = false;

  @override
  void initState() {
    super.initState();
    _start();
  }

  Future<void> _start() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final AdminDuplicateArtistsController controller = ref.read(
      adminDuplicateArtistsProvider.notifier,
    );
    final NavigatorState navigator = Navigator.of(context);
    setState(() => _load = _Load.loading);
    final ArtistMergePreviewResult result = baseUrl == null
        ? const ArtistMergePreviewFailure()
        : await ref
              .read(adminDuplicatesRepositoryProvider)
              .fetchArtistMergePreview(
                baseUrl: baseUrl,
                absorbedId: widget.pair.a.id,
                survivorId: widget.pair.b.id,
              );
    if (!mounted) {
      return;
    }
    switch (result) {
      case ArtistMergePreviewLoaded(:final ArtistMergePreview preview):
        setState(() {
          _preview = preview;
          _survivorId = preview.suggestedSurvivorId;
          _load = _Load.loaded;
        });
      case ArtistMergePreviewGone():
        // Alguno ya no existe o ya está fusionado: se vuelve a la lista marcada.
        controller.markChanged(widget.pair.pairKey);
        navigator.pop();
      case ArtistMergePreviewFailure():
        setState(() => _load = _Load.failed);
    }
  }

  void _notDuplicate() {
    ref.read(adminDuplicateArtistsProvider.notifier).dismiss(widget.pair);
    Navigator.of(context).pop();
  }

  Map<String, MergeArtistDetail> _detailsById(ArtistMergePreview preview) =>
      <String, MergeArtistDetail>{
        preview.absorbed.id: preview.absorbed,
        preview.survivor.id: preview.survivor,
      };

  Future<void> _openConfirm(
    ArtistMergePreview preview,
    String survivorId,
  ) async {
    final Map<String, MergeArtistDetail> byId = _detailsById(preview);
    final MergeArtistDetail survivor = byId[survivorId]!;
    final MergeArtistDetail absorbed =
        byId[survivorId == widget.pair.a.id
            ? widget.pair.b.id
            : widget.pair.a.id]!;
    final AdminDuplicateArtistsController controller = ref.read(
      adminDuplicateArtistsProvider.notifier,
    );
    final NavigatorState navigator = Navigator.of(context);
    final MergeResult? result = await showModalBottomSheet<MergeResult>(
      context: context,
      useRootNavigator: true,
      isScrollControlled: true,
      isDismissible: false,
      enableDrag: false,
      backgroundColor: Colors.transparent,
      barrierColor: AppColors.sheetScrim,
      builder: (BuildContext _) =>
          _ArtistMergeConfirmSheet(absorbed: absorbed, survivor: survivor),
    );
    if (!mounted) {
      return;
    }
    switch (result) {
      case MergeDone(:final String mergeId):
        // El aviso sobrevive a esta pantalla, así que su «Undo» no puede
        // usar el `ref` de ella.
        final ProviderContainer container = ProviderScope.containerOf(context);
        final String survivorName = survivor.name;
        ref.read(toastControllerProvider.notifier).showWithActions(
          AppStrings.mergeArtistDoneToast(survivorName),
          <ToastAction>[
            ToastAction(
              label: AppStrings.mergeToastUndo,
              onPressed: () => undoMergeFromToast(
                container,
                mergeId: mergeId,
                survivorTitle: survivorName,
                kind: DuplicateKind.artist,
              ),
            ),
          ],
        );
        controller.leaveAfterMerge(widget.pair);
        navigator.pop();
      case MergeFailed(failure: MergeFailure.stale):
        controller.refreshAfterStale();
        navigator.pop();
      case MergeFailed(failure: MergeFailure.mbidConflict):
        setState(() => _hasMbidConflict = true);
      case MergeFailed():
      case null:
        break;
    }
  }

  @override
  Widget build(BuildContext context) {
    final ArtistMergePreview? preview = _preview;
    final String? survivorId = _survivorId;
    final bool isBlocked =
        preview != null && (preview.blocked || _hasMbidConflict);
    final List<Widget> blocks = <Widget>[
      PageHeader(
        title: AppStrings.mergeCompareTitle,
        small: true,
        onBack: () => Navigator.of(context).pop(),
      ),
      if (preview != null) ...<Widget>[
        if (isBlocked)
          const _Banner(text: AppStrings.mergeArtistBlockedBanner)
        else
          Text(
            AppStrings.mergeCompareLead,
            style: AppTypography.body.copyWith(
              fontSize: 13.5,
              height: 1.55,
              color: AppColors.textMuted,
            ),
          ),
        _columns(preview, isBlocked: isBlocked),
        _FullButton(
          label: AppStrings.mergeAction,
          isPrimary: true,
          isEnabled: !isBlocked && survivorId != null,
          onTap: () => _openConfirm(preview, survivorId!),
        ),
        _FullButton(
          label: AppStrings.duplicatesNotDuplicate,
          isEnabled: true,
          onTap: _notDuplicate,
        ),
      ] else if (_load == _Load.failed) ...<Widget>[
        const _Banner(
          text:
              AppStrings.mergeLoadFailedTitle + AppStrings.mergeLoadFailedBody,
        ),
        _FullButton(
          label: AppStrings.duplicatesTryAgain,
          isEnabled: true,
          onTap: _start,
        ),
      ] else
        Semantics(
          label: AppStrings.mergeLoading,
          child: const ExcludeSemantics(child: _ColumnsSkeleton()),
        ),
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
            for (int i = 0; i < blocks.length; i++) ...<Widget>[
              if (i != 0) const SizedBox(height: 14),
              blocks[i],
            ],
          ],
        ),
      ),
    );
  }

  /// Bloqueado, elegir no sirve de nada (Merge está apagado): el selector no
  /// responde, aunque 03d conserve las insignias y «Added».
  Widget _columns(ArtistMergePreview preview, {required bool isBlocked}) {
    final Map<String, MergeArtistDetail> byId = _detailsById(preview);
    Widget column(String id) => Expanded(
      child: _ArtistColumn(
        detail: byId[id]!,
        isKept: id == _survivorId,
        onPick: isBlocked
            ? null
            : () {
                if (id != _survivorId) {
                  setState(() => _survivorId = id);
                }
              },
      ),
    );
    return IntrinsicHeight(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          column(widget.pair.a.id),
          const SizedBox(width: _columnGap),
          column(widget.pair.b.id),
        ],
      ),
    );
  }
}

class _ArtistColumn extends StatelessWidget {
  const _ArtistColumn({
    required this.detail,
    required this.isKept,
    required this.onPick,
  });

  final MergeArtistDetail detail;
  final bool isKept;

  /// `null`: el selector no responde (caso bloqueado).
  final VoidCallback? onPick;

  @override
  Widget build(BuildContext context) {
    final String? youtube = detail.youtubeChannelId;
    final String? mbid = detail.mbid;
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(
          color: isKept
              ? AppColors.tint(AppColors.success, 0.55)
              : AppColors.cardBorder,
          width: isKept ? 1.5 : 1,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          _Chip(
            label: isKept
                ? AppStrings.mergeKeeps
                : AppStrings.mergeWillBeMerged,
            color: isKept ? AppColors.success : AppColors.textSecondary,
          ),
          const SizedBox(height: 11),
          Center(
            child: ArtworkImage.server(
              artworkId: detail.artwork?.artworkId,
              fallbackText: detail.name,
              size: _avatarSize,
              circle: true,
            ),
          ),
          const SizedBox(height: 11),
          SizedBox(
            width: double.infinity,
            child: Text(
              detail.name,
              textAlign: TextAlign.center,
              style: AppTypography.body.copyWith(
                fontSize: 14,
                height: 1.25,
                fontWeight: FontWeight.w800,
                color: AppColors.textPrimary,
              ),
            ),
          ),
          const SizedBox(height: 11),
          _Fact(
            AppStrings.mergeArtistYoutube,
            youtube ?? AppStrings.mergeArtistNoYoutube,
            isMuted: youtube == null,
            isMono: youtube != null,
          ),
          _Fact(
            AppStrings.mergeArtistMusicBrainz,
            mbid ?? AppStrings.mergeArtistNoMusicBrainz,
            isMuted: mbid == null,
            isMono: mbid != null,
          ),
          _Fact(
            AppStrings.mergeArtistInCatalog,
            AppStrings.mergeArtistCounts(detail.trackCount, detail.albumCount),
          ),
          _Fact(
            AppStrings.mergeAdded,
            AppStrings.mergeArtistDate(detail.createdAt),
          ),
          const Spacer(),
          Semantics(
            button: true,
            inMutuallyExclusiveGroup: true,
            checked: isKept,
            enabled: onPick != null,
            label: AppStrings.mergeKeepThisOne,
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: onPick,
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 36),
                child: ExcludeSemantics(
                  child: Row(
                    children: <Widget>[
                      Container(
                        width: 18,
                        height: 18,
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          border: Border.all(
                            color: isKept
                                ? AppColors.success
                                : AppColors.veil(0x3D),
                            width: 2,
                          ),
                        ),
                        child: isKept
                            ? Center(
                                child: Container(
                                  width: 8,
                                  height: 8,
                                  decoration: BoxDecoration(
                                    shape: BoxShape.circle,
                                    color: AppColors.success,
                                  ),
                                ),
                              )
                            : null,
                      ),
                      const SizedBox(width: 8),
                      Flexible(
                        child: Text(
                          AppStrings.mergeKeepThisOne,
                          style: AppTypography.chip.copyWith(
                            fontSize: 12,
                            color: isKept
                                ? AppColors.success
                                : AppColors.textSecondary,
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
    );
  }
}

class _Chip extends StatelessWidget {
  const _Chip({required this.label, required this.color});

  final String label;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Align(
      alignment: AlignmentDirectional.centerStart,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: AppColors.tint(color, 0.14),
          borderRadius: BorderRadius.circular(99),
        ),
        child: Text(
          label,
          style: AppTypography.chip.copyWith(fontSize: 10.5, color: color),
        ),
      ),
    );
  }
}

class _Fact extends StatelessWidget {
  const _Fact(
    this.label,
    this.value, {
    this.isMuted = false,
    this.isMono = false,
  });

  final String label;
  final String value;
  final bool isMuted;
  final bool isMono;

  @override
  Widget build(BuildContext context) {
    final Color valueColor = isMuted
        ? AppColors.textMuted
        : isMono
        ? AppColors.textSecondary
        : AppColors.textPrimary;
    return Padding(
      padding: const EdgeInsets.only(bottom: 11),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            label.toUpperCase(),
            style: AppTypography.overline.copyWith(
              fontSize: 9.5,
              letterSpacing: 1,
              color: AppColors.textFaint,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            value,
            style: AppTypography.body.copyWith(
              fontSize: isMono ? 11 : 12.5,
              height: 1.35,
              fontWeight: isMuted || isMono ? FontWeight.w500 : FontWeight.w600,
              fontFamily: isMono ? 'monospace' : null,
              color: valueColor,
            ),
          ),
        ],
      ),
    );
  }
}

class _ColumnsSkeleton extends StatelessWidget {
  const _ColumnsSkeleton();

  @override
  Widget build(BuildContext context) {
    Widget card() => Expanded(
      child: Container(
        height: 320,
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: AppColors.cardBorder),
        ),
      ),
    );
    return Row(
      children: <Widget>[
        card(),
        const SizedBox(width: _columnGap),
        card(),
      ],
    );
  }
}

class _Banner extends StatelessWidget {
  const _Banner({required this.text, this.isWarning = false});

  final String text;

  /// `merge.busy` es un aviso, no un fallo (06b): ámbar en vez de rojo.
  final bool isWarning;

  @override
  Widget build(BuildContext context) {
    final Color color = isWarning ? AppColors.warning : AppColors.error;
    return Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
        decoration: BoxDecoration(
          color: AppColors.tint(color, 0.1),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: AppColors.tint(color, 0.28)),
        ),
        child: Text(
          text,
          style: AppTypography.body.copyWith(
            fontSize: 12.5,
            height: 1.5,
            fontWeight: FontWeight.w700,
            color: isWarning ? AppColors.warningLight : AppColors.failedLight,
          ),
        ),
      ),
    );
  }
}

/// Botón de ancho completo (`.btn`, `.btn.sec`); deshabilitado se ve
/// atenuado y no responde, pero sigue en pantalla (`.btn.dis`).
class _FullButton extends StatelessWidget {
  const _FullButton({
    required this.label,
    required this.isEnabled,
    required this.onTap,
    this.isPrimary = false,
    this.isBusy = false,
  });

  final String label;
  final bool isEnabled;
  final VoidCallback onTap;
  final bool isPrimary;

  /// Enseña el giro junto a [label] («Merging…», 04d).
  final bool isBusy;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      enabled: isEnabled,
      label: label,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: isEnabled ? onTap : null,
        child: Opacity(
          opacity: isBusy ? 0.75 : (isEnabled ? 1 : 0.4),
          child: Container(
            height: 50,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              gradient: isPrimary ? AppGradients.cta : null,
              color: isPrimary ? null : AppColors.ghostFillStrong,
              borderRadius: BorderRadius.circular(15),
            ),
            child: ExcludeSemantics(
              child: Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: <Widget>[
                  if (isBusy) ...<Widget>[
                    SizedBox(
                      width: 11,
                      height: 11,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: AppColors.blueLight,
                      ),
                    ),
                    const SizedBox(width: 9),
                  ],
                  Text(
                    label,
                    style: AppTypography.button.copyWith(
                      fontSize: 14,
                      color: isPrimary ? Colors.white : AppColors.textSecondary,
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

/// La hoja de confirmación (04c). Hace ella la llamada porque «Merging…» y los
/// avisos de 06 viven dentro de la hoja. Se cierra con el [MergeResult] si
/// salió bien, dio `merge.stale` (hay que volver a la lista) o dio
/// `merge.mbid_conflict` (la pantalla pasa a bloqueada); con el resto de
/// fallos se queda abierta, con el aviso y «Merge» disponible otra vez.
class _ArtistMergeConfirmSheet extends ConsumerStatefulWidget {
  const _ArtistMergeConfirmSheet({
    required this.absorbed,
    required this.survivor,
  });

  final MergeArtistDetail absorbed;
  final MergeArtistDetail survivor;

  @override
  ConsumerState<_ArtistMergeConfirmSheet> createState() =>
      _ArtistMergeConfirmSheetState();
}

class _ArtistMergeConfirmSheetState
    extends ConsumerState<_ArtistMergeConfirmSheet> {
  final TextEditingController _reason = TextEditingController();
  bool _isMerging = false;

  /// Persiste hasta el siguiente intento: un toast se perdería (R3).
  MergeFailure? _failure;

  @override
  void initState() {
    super.initState();
    _reason.addListener(() => setState(() {}));
  }

  @override
  void dispose() {
    _reason.dispose();
    super.dispose();
  }

  bool get _isReasonTooLong => _reason.text.length > mergeReasonMaxLength;

  Future<void> _merge() async {
    if (_isMerging || _isReasonTooLong) {
      return;
    }
    setState(() {
      _isMerging = true;
      _failure = null;
    });
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final String reason = _reason.text.trim();
    final MergeResult result = baseUrl == null
        ? const MergeFailed(MergeFailure.other)
        : await ref
              .read(adminDuplicatesRepositoryProvider)
              .mergeArtists(
                baseUrl: baseUrl,
                absorbedId: widget.absorbed.id,
                survivorId: widget.survivor.id,
                reason: reason.isEmpty ? null : reason,
              );
    if (!mounted) {
      return;
    }
    final bool closesSheet =
        result is MergeDone ||
        (result is MergeFailed &&
            (result.failure == MergeFailure.stale ||
                result.failure == MergeFailure.mbidConflict));
    if (closesSheet) {
      Navigator.of(context).pop(result);
      return;
    }
    setState(() {
      _isMerging = false;
      _failure = (result as MergeFailed).failure;
    });
  }

  static String _sideSummary(MergeArtistDetail detail) =>
      AppStrings.mergeArtistSideSummary(
        hasMusicBrainz: detail.mbid != null,
        hasYoutube: detail.youtubeChannelId != null,
        tracks: detail.trackCount,
      );

  TextStyle get _bodyStyle => AppTypography.body.copyWith(
    fontSize: 13,
    height: 1.5,
    color: AppColors.textSecondary,
  );

  TextSpan _bold(String text) => TextSpan(
    text: text,
    style: TextStyle(
      fontWeight: FontWeight.w700,
      color: AppColors.textPrimary,
    ),
  );

  Widget _check(String mark, Widget content) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Container(
          width: 20,
          height: 20,
          margin: const EdgeInsets.only(top: 1),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: AppColors.tint(AppColors.blue, 0.16),
          ),
          child: ExcludeSemantics(
            child: Text(
              mark,
              style: AppTypography.chip.copyWith(
                fontSize: 11,
                color: AppColors.blueLight,
              ),
            ),
          ),
        ),
        const SizedBox(width: 10),
        Expanded(child: content),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final bool isBusyFailure = _failure == MergeFailure.busy;
    final bool isTooLong = _isReasonTooLong;

    return PopScope(
      canPop: !_isMerging,
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(26)),
          border: Border(
            top: BorderSide(color: AppColors.interactiveFillHighlight),
          ),
        ),
        child: SafeArea(
          top: false,
          child: SingleChildScrollView(
            padding: EdgeInsets.fromLTRB(
              20,
              14,
              20,
              28 + MediaQuery.viewInsetsOf(context).bottom,
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                Center(
                  child: Container(
                    width: 42,
                    height: 4,
                    margin: const EdgeInsets.only(bottom: 6),
                    decoration: BoxDecoration(
                      color: AppColors.toggleOff,
                      borderRadius: BorderRadius.circular(3),
                    ),
                  ),
                ),
                Text(
                  AppStrings.mergeArtistSheetTitle,
                  style: AppTypography.sheetTitle,
                ),
                const SizedBox(height: 12),
                if (_failure != null)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 12),
                    child: _Banner(
                      text: isBusyFailure
                          ? AppStrings.mergeArtistBusyTitle +
                                AppStrings.mergeBusyBody
                          : AppStrings.mergeFailedTitle +
                                AppStrings.mergeFailedBody,
                      isWarning: isBusyFailure,
                    ),
                  ),
                _check(
                  '1',
                  Text.rich(
                    TextSpan(
                      children: <InlineSpan>[
                        _bold(widget.absorbed.name),
                        TextSpan(text: ' (${_sideSummary(widget.absorbed)}) '),
                        const TextSpan(text: 'will be merged into '),
                        _bold(widget.survivor.name),
                        TextSpan(
                          text:
                              ' (${_sideSummary(widget.survivor)}).'
                              '${AppStrings.mergeArtistSheetBodyTail}',
                        ),
                      ],
                    ),
                    style: _bodyStyle,
                  ),
                ),
                const SizedBox(height: 12),
                _check('2', Text(AppStrings.mergeUndoNote, style: _bodyStyle)),
                const SizedBox(height: 12),
                Text(
                  AppStrings.mergeReasonLabel.toUpperCase(),
                  style: AppTypography.overline.copyWith(
                    fontSize: 11.5,
                    letterSpacing: 1.2,
                    color: AppColors.textFaint,
                  ),
                ),
                const SizedBox(height: 9),
                Opacity(
                  opacity: _isMerging ? 0.5 : 1,
                  child: Container(
                    constraints: const BoxConstraints(minHeight: 52),
                    padding: const EdgeInsets.symmetric(horizontal: 15),
                    decoration: BoxDecoration(
                      color: AppColors.ghostFill,
                      borderRadius: BorderRadius.circular(14),
                      border: Border.all(
                        color: isTooLong
                            ? AppColors.failedLight
                            : AppColors.ghostBorder,
                      ),
                    ),
                    child: Row(
                      children: <Widget>[
                        Expanded(
                          child: TextField(
                            controller: _reason,
                            enabled: !_isMerging,
                            minLines: 1,
                            maxLines: 3,
                            style: AppTypography.body.copyWith(
                              fontSize: 14,
                              fontWeight: FontWeight.w600,
                              color: AppColors.textPrimary,
                            ),
                            decoration: InputDecoration(
                              border: InputBorder.none,
                              hintText: AppStrings.mergeReasonHint,
                              hintStyle: AppTypography.body.copyWith(
                                fontSize: 14,
                                color: AppColors.textMuted,
                              ),
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Text(
                          AppStrings.mergeReasonCount(_reason.text.length),
                          style: AppTypography.caption.copyWith(
                            fontSize: 11,
                            color: isTooLong
                                ? AppColors.failedLight
                                : AppColors.textMuted,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 9),
                Semantics(
                  liveRegion: isTooLong,
                  child: Text(
                    isTooLong
                        ? AppStrings.mergeReasonTooLong
                        : AppStrings.mergeReasonPrivacy,
                    style: AppTypography.caption.copyWith(
                      fontSize: 12,
                      height: 1.45,
                      fontWeight: isTooLong ? FontWeight.w600 : null,
                      color: isTooLong
                          ? AppColors.failedLight
                          : AppColors.textMuted,
                    ),
                  ),
                ),
                const SizedBox(height: 12),
                _FullButton(
                  label: _isMerging
                      ? AppStrings.mergeMerging
                      : AppStrings.mergeAction,
                  isPrimary: true,
                  isBusy: _isMerging,
                  isEnabled: !_isMerging && !isTooLong,
                  onTap: _merge,
                ),
                const SizedBox(height: 12),
                _FullButton(
                  label: AppStrings.mergeCancel,
                  isEnabled: !_isMerging,
                  onTap: () => Navigator.of(context).pop(),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
