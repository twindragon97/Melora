/// «Compare» de artistas (D03c, D03d), «Merge these artists?» (D04b) y los
/// errores del merge (D06) en escritorio (M24d C8-2, maqueta
/// `docs/design/m24d-desktop.html`).
///
/// Es la versión de escritorio de `admin_merge_compare_artists_view.dart` y
/// manda la maqueta de escritorio donde difiere de la móvil: otros rótulos
/// («MusicBrainz ID», «In the catalogue»), «Added» con la fecha dentro del
/// valor, «✓ Keeps», el resumen «(3 tracks, no links)» y, si está bloqueado, la
/// columna sin insignia, sin «Keep this one» y sin «Added» (D03d). Quién se
/// queda lo propone el servidor (`suggested_survivor_id`) y el bloqueo lo dice
/// `blocked` o `merge.mbid_conflict`: el cliente no re-deriva ninguno.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_duplicates_repository.dart';
import '../../state/admin_duplicate_artists.dart';
import '../../state/admin_merge_history.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/hoverable.dart';
import '../../ui/strings/app_strings.dart';
import 'admin_merge_compare_desktop.dart'
    show DesktopColumnsSkeleton, DesktopMergeButton, DesktopMergePersist;
import 'admin_merge_compare_view.dart' show mergeReasonMaxLength;

enum _Load { loading, loaded, failed }

/// D03c / D03d: las dos columnas y «Merge» / «Not a duplicate», en el panel
/// derecho de la lista de pares. [onClose] lo cierra.
class DesktopArtistComparePanel extends ConsumerStatefulWidget {
  const DesktopArtistComparePanel({
    required this.pair,
    required this.onClose,
    super.key,
  });

  final DuplicateArtistPair pair;
  final VoidCallback onClose;

  @override
  ConsumerState<DesktopArtistComparePanel> createState() =>
      _DesktopArtistComparePanelState();
}

class _DesktopArtistComparePanelState
    extends ConsumerState<DesktopArtistComparePanel> {
  ArtistMergePreview? _preview;
  _Load _load = _Load.loading;

  /// Quién se queda. Empieza en lo que propone el servidor.
  String? _survivorId;

  /// El servidor dijo `merge.mbid_conflict` al fusionar: es el mismo estado
  /// que `blocked` (D06c), así que se pinta igual y «Merge» queda apagado.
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
        // Otro admin ya la fusionó o la borró: la lista marca el par y
        // sustituye este panel por el de «par cambiado».
        controller.markChanged(widget.pair.pairKey);
      case ArtistMergePreviewFailure():
        setState(() => _load = _Load.failed);
    }
  }

  void _notDuplicate() {
    ref.read(adminDuplicateArtistsProvider.notifier).dismiss(widget.pair);
    widget.onClose();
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
    final ProviderContainer container = ProviderScope.containerOf(context);
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    final MergeResult? result = await showDialog<MergeResult>(
      context: context,
      useRootNavigator: true,
      barrierDismissible: false,
      barrierColor: AppColors.sheetScrim,
      builder: (BuildContext _) =>
          ArtistMergeConfirmDialog(absorbed: absorbed, survivor: survivor),
    );
    switch (result) {
      case MergeDone(:final String mergeId):
        // El aviso sobrevive a este panel, así que su «Undo» no puede usar el
        // `ref` de él.
        final String survivorName = survivor.name;
        toast.showWithActions(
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
        widget.onClose();
      case MergeFailed(failure: MergeFailure.stale):
        controller.refreshAfterStale();
        widget.onClose();
      case MergeFailed(failure: MergeFailure.mbidConflict):
        if (mounted) {
          setState(() => _hasMbidConflict = true);
        }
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
      if (preview != null) ...<Widget>[
        if (isBlocked)
          const DesktopMergePersist(AppStrings.mergeDesktopArtistBlockedBanner),
        _columns(preview, isBlocked),
        Row(
          children: <Widget>[
            DesktopMergeButton(
              label: AppStrings.mergeAction,
              isPrimary: true,
              onTap: isBlocked || survivorId == null
                  ? null
                  : () => _openConfirm(preview, survivorId),
            ),
            const SizedBox(width: 10),
            DesktopMergeButton(
              label: AppStrings.duplicatesNotDuplicate,
              onTap: _notDuplicate,
            ),
          ],
        ),
      ] else if (_load == _Load.failed) ...<Widget>[
        const DesktopMergePersist(
          '${AppStrings.mergeLoadFailedTitle}${AppStrings.mergeLoadFailedBody}',
        ),
        Align(
          alignment: Alignment.centerLeft,
          child: DesktopMergeButton(
            label: AppStrings.duplicatesTryAgain,
            onTap: _start,
          ),
        ),
      ] else
        Semantics(
          label: AppStrings.mergeLoading,
          child: const ExcludeSemantics(child: DesktopColumnsSkeleton()),
        ),
    ];

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        for (int i = 0; i < blocks.length; i++) ...<Widget>[
          if (i != 0) const SizedBox(height: 14),
          blocks[i],
        ],
      ],
    );
  }

  Widget _columns(ArtistMergePreview preview, bool isBlocked) {
    final Map<String, MergeArtistDetail> byId = _detailsById(preview);
    Widget column(String id) => Expanded(
      child: _ArtistColumn(
        detail: byId[id]!,
        isBlocked: isBlocked,
        isKept: id == _survivorId,
        onPick: () {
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
          const SizedBox(width: 14),
          column(widget.pair.b.id),
        ],
      ),
    );
  }
}

/// Una columna. Bloqueada (D03d) no hay nada que elegir: sin insignia, sin
/// «Keep this one» y sin «Added».
class _ArtistColumn extends StatelessWidget {
  const _ArtistColumn({
    required this.detail,
    required this.isBlocked,
    required this.isKept,
    required this.onPick,
  });

  final MergeArtistDetail detail;
  final bool isBlocked;
  final bool isKept;
  final VoidCallback onPick;

  @override
  Widget build(BuildContext context) {
    final String? youtube = detail.youtubeChannelId;
    final String? mbid = detail.mbid;
    final bool highlightsKept = isKept && !isBlocked;
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: highlightsKept ? AppColors.blue : AppColors.cardBorder,
        ),
        boxShadow: highlightsKept
            ? const <BoxShadow>[
                BoxShadow(color: AppColors.blue, spreadRadius: 1),
              ]
            : null,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          if (!isBlocked) ...<Widget>[
            _StatusChip(isKept: isKept),
            const SizedBox(height: 11),
          ],
          Row(
            children: <Widget>[
              ArtworkImage.server(
                artworkId: detail.artwork?.artworkId,
                fallbackText: detail.name,
                size: 56,
                circle: true,
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Text(
                  detail.name,
                  style: AppTypography.body.copyWith(
                    fontSize: 16,
                    fontWeight: FontWeight.w800,
                    color: AppColors.textPrimary,
                  ),
                ),
              ),
            ],
          ),
          _Field(
            AppStrings.mergeDesktopArtistMusicBrainz,
            mbid ?? AppStrings.mergeArtistNoMusicBrainz,
            isMuted: mbid == null,
          ),
          _Field(
            AppStrings.mergeArtistYoutube,
            youtube ?? AppStrings.mergeArtistNoYoutube,
            isMuted: youtube == null,
          ),
          _Field(
            AppStrings.mergeDesktopArtistInCatalogue,
            AppStrings.mergeArtistCounts(detail.trackCount, detail.albumCount),
          ),
          if (!isBlocked) ...<Widget>[
            _Field(
              AppStrings.mergeAdded,
              AppStrings.mergeAddedOn(
                AppStrings.mergeShortDate(detail.createdAt),
              ),
            ),
            const Spacer(),
            const SizedBox(height: 11),
            _Radio(isKept: isKept, onPick: onPick),
          ],
        ],
      ),
    );
  }
}

/// «✓ Keeps» (verde) / «Will be merged» (neutro): símbolo y palabras.
class _StatusChip extends StatelessWidget {
  const _StatusChip({required this.isKept});

  final bool isKept;

  @override
  Widget build(BuildContext context) {
    final Color color = isKept ? AppColors.keepGreen : AppColors.textSecondary;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: isKept ? AppColors.tint(color, 0.13) : AppColors.ghostFill,
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(
        isKept ? AppStrings.mergeKeepsChip : AppStrings.mergeWillBeMerged,
        style: AppTypography.chip.copyWith(fontSize: 10.5, color: color),
      ),
    );
  }
}

class _Field extends StatelessWidget {
  const _Field(this.label, this.value, {this.isMuted = false});

  final String label;
  final String value;
  final bool isMuted;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(top: 11),
      padding: const EdgeInsets.only(top: 9),
      decoration: const BoxDecoration(
        border: Border(top: BorderSide(color: AppColors.rowDivider)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            label.toUpperCase(),
            style: AppTypography.overline.copyWith(
              fontSize: 10,
              letterSpacing: 1.1,
              color: AppColors.textFaint,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            value,
            style: AppTypography.body.copyWith(
              fontSize: 13,
              fontWeight: isMuted ? FontWeight.w500 : FontWeight.w600,
              color: isMuted ? AppColors.textMuted : AppColors.textPrimary,
            ),
          ),
        ],
      ),
    );
  }
}

class _Radio extends StatelessWidget {
  const _Radio({required this.isKept, required this.onPick});

  final bool isKept;
  final VoidCallback onPick;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      inMutuallyExclusiveGroup: true,
      checked: isKept,
      label: AppStrings.mergeKeepThisOne,
      child: Hoverable(
        onTap: onPick,
        builder: (bool hovered) => ExcludeSemantics(
          child: Row(
            children: <Widget>[
              Container(
                width: 16,
                height: 16,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  border: Border.all(
                    color: isKept ? AppColors.blue : AppColors.textFaint,
                    width: 2,
                  ),
                ),
                child: isKept
                    ? Center(
                        child: Container(
                          width: 8,
                          height: 8,
                          decoration: const BoxDecoration(
                            shape: BoxShape.circle,
                            color: AppColors.blue,
                          ),
                        ),
                      )
                    : null,
              ),
              const SizedBox(width: 9),
              Text(
                AppStrings.mergeKeepThisOne,
                style: AppTypography.chip.copyWith(
                  fontSize: 12.5,
                  color: isKept || hovered
                      ? AppColors.textPrimary
                      : AppColors.textSecondary,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// El diálogo de confirmación (D04b). Hace él la llamada porque «Merging…» y
/// los avisos de D06 viven dentro del diálogo. Se cierra con el [MergeResult]
/// si salió bien o dio `merge.mbid_conflict` (la pantalla pasa a bloqueada);
/// con `merge.stale` cambia a «Couldn't merge» con «Refresh the list» (D06a) y
/// se cierra con ese resultado al pulsarlo; con el resto de fallos se queda
/// abierto, con el aviso y «Merge» disponible otra vez.
class ArtistMergeConfirmDialog extends ConsumerStatefulWidget {
  const ArtistMergeConfirmDialog({
    required this.absorbed,
    required this.survivor,
    super.key,
  });

  final MergeArtistDetail absorbed;
  final MergeArtistDetail survivor;

  @override
  ConsumerState<ArtistMergeConfirmDialog> createState() =>
      _ArtistMergeConfirmDialogState();
}

class _ArtistMergeConfirmDialogState
    extends ConsumerState<ArtistMergeConfirmDialog> {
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
    final bool closesDialog =
        result is MergeDone ||
        (result is MergeFailed && result.failure == MergeFailure.mbidConflict);
    if (closesDialog) {
      Navigator.of(context).pop(result);
      return;
    }
    setState(() {
      _isMerging = false;
      _failure = (result as MergeFailed).failure;
    });
  }

  String _side(MergeArtistDetail detail) {
    final String summary = AppStrings.mergeDesktopArtistSideSummary(
      hasMusicBrainz: detail.mbid != null,
      hasYoutube: detail.youtubeChannelId != null,
      tracks: detail.trackCount,
    );
    return '«${detail.name}» ($summary)';
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: !_isMerging,
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 560),
          child: Material(
            type: MaterialType.transparency,
            child: Container(
              padding: const EdgeInsets.all(24),
              decoration: BoxDecoration(
                color: AppColors.surface,
                borderRadius: BorderRadius.circular(20),
                border: Border.all(color: AppColors.modalBorder),
                boxShadow: const <BoxShadow>[
                  BoxShadow(
                    color: AppColors.modalShadow,
                    offset: Offset(0, 40),
                    blurRadius: 80,
                    spreadRadius: -30,
                  ),
                ],
              ),
              child: SingleChildScrollView(
                child: _failure == MergeFailure.stale
                    ? _staleBody()
                    : _confirmBody(),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _title(String text) => Text(
    text,
    style: AppTypography.sheetTitle.copyWith(
      fontSize: 20,
      fontWeight: FontWeight.w800,
    ),
  );

  /// D06a: el diálogo no se puede reintentar; lo único que cabe es refrescar.
  Widget _staleBody() {
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        _title(AppStrings.mergeCouldntMerge),
        const SizedBox(height: 16),
        const DesktopMergePersist(AppStrings.mergeStaleBanner),
        const SizedBox(height: 16),
        Align(
          alignment: Alignment.centerRight,
          child: DesktopMergeButton(
            label: AppStrings.duplicatesRefreshTheList,
            isPrimary: true,
            onTap: () => Navigator.of(
              context,
            ).pop(const MergeFailed(MergeFailure.stale)),
          ),
        ),
      ],
    );
  }

  Widget _confirmBody() {
    final bool isTooLong = _isReasonTooLong;
    final TextStyle hintStyle = AppTypography.caption.copyWith(
      fontSize: 12,
      height: 1.45,
      fontWeight: isTooLong ? FontWeight.w600 : null,
      color: isTooLong ? AppColors.failedLight : AppColors.textMuted,
    );
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        _title(AppStrings.mergeArtistSheetTitle),
        const SizedBox(height: 16),
        Text(
          '${_side(widget.absorbed)}${AppStrings.mergeDialogWillBeMergedInto}'
          '${_side(widget.survivor)}.${AppStrings.mergeArtistSheetBodyTail}',
          style: AppTypography.body.copyWith(
            fontSize: 13.5,
            height: 1.55,
            color: AppColors.textSecondary,
          ),
        ),
        const SizedBox(height: 16),
        Text(
          AppStrings.mergeUndoNote,
          style: AppTypography.caption.copyWith(
            fontSize: 12,
            height: 1.45,
            color: AppColors.textMuted,
          ),
        ),
        const SizedBox(height: 16),
        Text(
          AppStrings.mergeReasonLabel,
          style: AppTypography.chip.copyWith(
            fontSize: 12,
            color: AppColors.textSecondary,
          ),
        ),
        const SizedBox(height: 7),
        Opacity(
          opacity: _isMerging ? 0.5 : 1,
          child: Container(
            constraints: const BoxConstraints(minHeight: 44),
            padding: const EdgeInsets.symmetric(horizontal: 14),
            decoration: BoxDecoration(
              color: AppColors.app,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(
                color: isTooLong ? AppColors.error : AppColors.ghostBorder,
              ),
            ),
            child: TextField(
              controller: _reason,
              enabled: !_isMerging,
              minLines: 1,
              maxLines: 3,
              style: AppTypography.body.copyWith(
                fontSize: 14,
                color: AppColors.textPrimary,
              ),
              decoration: InputDecoration(
                border: InputBorder.none,
                hintText: AppStrings.mergeDesktopReasonHint,
                hintStyle: AppTypography.body.copyWith(
                  fontSize: 14,
                  color: AppColors.textMuted,
                ),
              ),
            ),
          ),
        ),
        const SizedBox(height: 7),
        Semantics(
          liveRegion: isTooLong,
          child: Text(
            isTooLong
                ? AppStrings.mergeReasonTooLong
                : AppStrings.mergeDesktopReasonPrivacy,
            style: hintStyle,
          ),
        ),
        if (_failure != null) ...<Widget>[
          const SizedBox(height: 16),
          DesktopMergePersist(
            _failure == MergeFailure.busy
                ? '${AppStrings.mergeArtistBusyTitle}${AppStrings.mergeBusyBody}'
                : '${AppStrings.mergeFailedTitle}${AppStrings.mergeFailedBody}',
          ),
        ],
        const SizedBox(height: 16),
        Row(
          mainAxisAlignment: MainAxisAlignment.end,
          children: <Widget>[
            DesktopMergeButton(
              label: AppStrings.mergeCancel,
              onTap: _isMerging ? null : () => Navigator.of(context).pop(),
            ),
            const SizedBox(width: 10),
            DesktopMergeButton(
              label: _isMerging
                  ? AppStrings.mergeMerging
                  : AppStrings.mergeAction,
              isPrimary: true,
              isBusy: _isMerging,
              onTap: _isMerging || isTooLong ? null : _merge,
            ),
          ],
        ),
      ],
    );
  }
}
