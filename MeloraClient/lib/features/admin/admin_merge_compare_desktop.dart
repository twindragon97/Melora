/// «Compare» (D03), «Merge these tracks?» (D04) y los errores del merge (D06)
/// en escritorio (M24d C5, maqueta `docs/design/m24d-desktop.html`).
///
/// El panel va a la derecha de la lista de pares, sin cambiar de pantalla; la
/// confirmación es un diálogo. Es una disposición distinta de la móvil
/// (`admin_merge_compare_view.dart`) con las mismas reglas: lo que pasa con el
/// audio y con la descarga lo calcula el servidor (`merge-preview`) y aquí se
/// enseña, no se deriva; y como depende de qué lado se queda, cambiar la
/// preselección vuelve a pedir la vista previa en la dirección contraria.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_duplicates_repository.dart';
import '../../state/admin_duplicates.dart';
import '../../state/admin_merge_history.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/hoverable.dart';
import '../../ui/strings/app_strings.dart';
import 'admin_merge_compare_view.dart' show mergeReasonMaxLength;

enum _Load { loading, loaded, failed }

String _duration(int milliseconds) {
  final int seconds = (milliseconds / 1000).round();
  return '${seconds ~/ 60}:${(seconds % 60).toString().padLeft(2, '0')}';
}

String _audioText(MergeAudioState state) => switch (state) {
  MergeAudioState.available => AppStrings.mergeAudioAvailable,
  MergeAudioState.downloading => AppStrings.mergeAudioDownloading,
  MergeAudioState.none => AppStrings.mergeAudioNone,
};

/// Botón de la maqueta (`.btn`, `.btn.sec`). Sin [onTap] se ve atenuado y no
/// responde; con [isBusy] enseña el giro junto a [label].
class DesktopMergeButton extends StatelessWidget {
  const DesktopMergeButton({
    required this.label,
    required this.onTap,
    this.isPrimary = false,
    this.isBusy = false,
    super.key,
  });

  final String label;
  final VoidCallback? onTap;
  final bool isPrimary;
  final bool isBusy;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      enabled: onTap != null,
      label: label,
      child: Hoverable(
        onTap: onTap,
        builder: (bool hovered) => Opacity(
          opacity: isBusy ? 0.75 : (onTap == null ? 0.45 : 1),
          child: Container(
            height: 44,
            padding: const EdgeInsets.symmetric(horizontal: 22),
            alignment: Alignment.center,
            decoration: BoxDecoration(
              gradient: isPrimary ? AppGradients.cta : null,
              color: !isPrimary && hovered ? AppColors.ghostFill : null,
              borderRadius: BorderRadius.circular(12),
              border: isPrimary
                  ? null
                  : Border.all(color: AppColors.ghostBorder),
            ),
            child: ExcludeSemantics(
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  if (isBusy) ...<Widget>[
                    const SizedBox(
                      width: 15,
                      height: 15,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: Colors.white,
                      ),
                    ),
                    const SizedBox(width: 9),
                  ],
                  Text(
                    label,
                    style: AppTypography.button.copyWith(
                      fontSize: 13.5,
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

/// `.note` / `.note.info` de la maqueta: ámbar por defecto, azul con [isInfo].
class _Note extends StatelessWidget {
  const _Note({required this.children, this.isInfo = false});

  final List<InlineSpan> children;
  final bool isInfo;

  @override
  Widget build(BuildContext context) {
    final Color base = isInfo ? AppColors.blue : AppColors.warning;
    return Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
        decoration: BoxDecoration(
          color: AppColors.tint(base, 0.1),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AppColors.tint(base, isInfo ? 0.3 : 0.25)),
        ),
        child: Text.rich(
          TextSpan(children: children),
          style: AppTypography.body.copyWith(
            fontSize: 12.5,
            height: 1.5,
            color: isInfo ? AppColors.blueNote : AppColors.warningLight,
          ),
        ),
      ),
    );
  }
}

TextSpan _bold(String text) => TextSpan(
  text: text,
  style: const TextStyle(fontWeight: FontWeight.w700),
);

/// `.persist`: el error que se queda hasta el siguiente intento (guía R3).
class DesktopMergePersist extends StatelessWidget {
  const DesktopMergePersist(this.text, {super.key});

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

/// D03: las dos columnas, los avisos y «Merge» / «Not a duplicate», en el
/// panel derecho de la lista de pares. [onClose] lo cierra.
class DesktopComparePanel extends ConsumerStatefulWidget {
  const DesktopComparePanel({
    required this.pair,
    required this.onClose,
    super.key,
  });

  final DuplicatePair pair;
  final VoidCallback onClose;

  @override
  ConsumerState<DesktopComparePanel> createState() =>
      _DesktopComparePanelState();
}

class _DesktopComparePanelState extends ConsumerState<DesktopComparePanel> {
  /// Vistas previas ya pedidas, por id de la pista que se queda.
  final Map<String, MergePreview> _previews = <String, MergePreview>{};
  _Load _load = _Load.loading;

  /// Quién se queda. `null` hasta que el servidor propone.
  String? _survivorId;

  @override
  void initState() {
    super.initState();
    _start();
  }

  String _otherThan(String id) =>
      id == widget.pair.a.id ? widget.pair.b.id : widget.pair.a.id;

  /// La primera vista previa sirve para saber qué propone el servidor; si
  /// propone el otro lado, se pide también en esa dirección.
  Future<void> _start() async {
    final MergePreview? first = await _fetch(widget.pair.b.id);
    if (first == null || !mounted) {
      return;
    }
    final String suggested = first.suggestedSurvivorId;
    setState(() => _survivorId = suggested);
    if (suggested != widget.pair.b.id) {
      await _fetch(suggested);
    }
  }

  Future<MergePreview?> _fetch(String survivorId) async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final AdminDuplicatesController controller = ref.read(
      adminDuplicatesProvider.notifier,
    );
    setState(() => _load = _Load.loading);
    final MergePreviewResult result = baseUrl == null
        ? const MergePreviewFailure()
        : await ref
              .read(adminDuplicatesRepositoryProvider)
              .fetchTrackMergePreview(
                baseUrl: baseUrl,
                absorbedId: _otherThan(survivorId),
                survivorId: survivorId,
              );
    if (!mounted) {
      return null;
    }
    switch (result) {
      case MergePreviewLoaded(:final MergePreview preview):
        setState(() {
          _previews[survivorId] = preview;
          _load = _Load.loaded;
        });
        return preview;
      case MergePreviewGone():
        // Otro admin ya la fusionó o la borró: la lista marca el par y
        // sustituye este panel por el de «par cambiado».
        controller.markChanged(widget.pair.pairKey);
        return null;
      case MergePreviewFailure():
        setState(() => _load = _Load.failed);
        return null;
    }
  }

  /// La marca cambia en el acto; si esa dirección no está pedida, se pide.
  void _select(String id) {
    if (id == _survivorId) {
      return;
    }
    // La vista previa dice qué audio se conserva y si se cancela una descarga:
    // no se reutiliza una pedida antes, se vuelve a pedir en cada cambio.
    _previews.remove(id);
    setState(() => _survivorId = id);
    _fetch(id);
  }

  Future<void> _openConfirm(MergePreview preview) async {
    final AdminDuplicatesController controller = ref.read(
      adminDuplicatesProvider.notifier,
    );
    final ProviderContainer container = ProviderScope.containerOf(context);
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    final MergeResult? result = await showDialog<MergeResult>(
      context: context,
      useRootNavigator: true,
      barrierDismissible: false,
      barrierColor: AppColors.sheetScrim,
      builder: (BuildContext _) => MergeConfirmDialog(preview: preview),
    );
    switch (result) {
      case MergeDone(:final String mergeId):
        // El aviso sobrevive a este panel, así que su «Undo» no puede usar el
        // `ref` de él.
        final String survivorTitle = preview.survivor.title;
        toast.showWithActions(
          AppStrings.mergeDoneToast(survivorTitle),
          <ToastAction>[
            ToastAction(
              label: AppStrings.mergeToastUndo,
              onPressed: () => undoMergeFromToast(
                container,
                mergeId: mergeId,
                survivorTitle: survivorTitle,
                kind: DuplicateKind.track,
              ),
            ),
          ],
        );
        controller.leaveAfterMerge(widget.pair);
        widget.onClose();
      case MergeFailed(failure: MergeFailure.stale):
        controller.refreshAfterStale();
        widget.onClose();
      case MergeFailed():
      case null:
        break;
    }
  }

  void _notDuplicate() {
    ref.read(adminDuplicatesProvider.notifier).dismiss(widget.pair);
    widget.onClose();
  }

  @override
  Widget build(BuildContext context) {
    final String? survivorId = _survivorId;
    final MergePreview? current = survivorId == null
        ? null
        : _previews[survivorId];
    // Los datos de las columnas son los mismos en cualquier dirección: solo
    // cambian los avisos de «Keeps» y el resultado del audio.
    final MergePreview? anyPreview =
        current ?? (_previews.isEmpty ? null : _previews.values.first);
    final bool isFetching = _load == _Load.loading;

    final List<Widget> blocks = <Widget>[
      if (anyPreview != null) ...<Widget>[
        if (anyPreview.warnings.isNotEmpty) _warningNote(anyPreview),
        _columns(anyPreview, survivorId),
        Row(
          children: <Widget>[
            DesktopMergeButton(
              label: AppStrings.mergeAction,
              isPrimary: true,
              onTap: current == null || isFetching
                  ? null
                  : () => _openConfirm(current),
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

  /// Los avisos son del servidor (`warnings`); la diferencia solo se formatea.
  Widget _warningNote(MergePreview preview) {
    final bool hasDuration = preview.warnings.contains(
      MergeWarning.durationOver3s,
    );
    final bool hasVariant = preview.warnings.contains(
      MergeWarning.variantDiffers,
    );
    final String delta = _duration(
      (preview.absorbed.durationMs - preview.survivor.durationMs).abs(),
    );
    return _Note(
      children: <InlineSpan>[
        if (hasDuration) _bold(AppStrings.mergeDesktopDurationDiffers(delta)),
        if (hasDuration && hasVariant) const TextSpan(text: ' · '),
        if (hasVariant) _bold(AppStrings.mergeDesktopVariantDiffers),
        if (hasVariant)
          const TextSpan(text: AppStrings.mergeDesktopCheckRecording),
      ],
    );
  }

  Widget _columns(MergePreview preview, String? survivorId) {
    final Map<String, MergeTrackDetail> byId = <String, MergeTrackDetail>{
      preview.absorbed.id: preview.absorbed,
      preview.survivor.id: preview.survivor,
    };
    Widget column(String id) => Expanded(
      child: _CompareColumn(
        detail: byId[id]!,
        isKept: id == survivorId,
        onPick: () => _select(id),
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

class _CompareColumn extends StatelessWidget {
  const _CompareColumn({
    required this.detail,
    required this.isKept,
    required this.onPick,
  });

  final MergeTrackDetail detail;
  final bool isKept;
  final VoidCallback onPick;

  String _version() {
    final String type = detail.versionType.isEmpty
        ? ''
        : detail.versionType[0].toUpperCase() + detail.versionType.substring(1);
    if (detail.versionLabel.isEmpty) {
      return type;
    }
    return type.isEmpty
        ? detail.versionLabel
        : '$type · ${detail.versionLabel}';
  }

  @override
  Widget build(BuildContext context) {
    final String? explicitText = switch (detail.explicitness) {
      'explicit' => AppStrings.mergeExplicit,
      'clean' => AppStrings.mergeClean,
      _ => null,
    };
    final String version = _version();
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: isKept ? AppColors.blue : AppColors.cardBorder,
        ),
        boxShadow: isKept
            ? const <BoxShadow>[
                BoxShadow(color: AppColors.blue, spreadRadius: 1),
              ]
            : null,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          _StatusChip(isKept: isKept),
          const SizedBox(height: 11),
          Row(
            children: <Widget>[
              ArtworkImage.server(
                artworkId: detail.artwork?.artworkId,
                fallbackText: detail.title,
                size: 56,
                radius: BorderRadius.circular(9),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      detail.title,
                      style: AppTypography.body.copyWith(
                        fontSize: 16,
                        fontWeight: FontWeight.w800,
                        color: AppColors.textPrimary,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      AppStrings.mergeFeat(detail.artistName, detail.featured),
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
          _Field(AppStrings.mergeDuration, _duration(detail.durationMs)),
          if (version.isNotEmpty) _Field(AppStrings.mergeVersion, version),
          if (explicitText != null)
            _Field(AppStrings.mergeExplicitness, explicitText),
          _Field(
            AppStrings.mergeAlbum,
            detail.albums.isEmpty ? '—' : detail.albums.join(', '),
            isMuted: detail.albums.isEmpty,
          ),
          _Field(
            AppStrings.mergeAudio,
            _audioText(detail.audioState),
            isMuted: detail.audioState != MergeAudioState.available,
          ),
          _Field(
            AppStrings.mergeVideo,
            detail.videoId == null
                ? AppStrings.mergeNoRecording
                : AppStrings.mergeVideoValue(detail.videoId!),
            isMuted: detail.videoId == null,
          ),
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

class DesktopColumnsSkeleton extends StatelessWidget {
  const DesktopColumnsSkeleton({super.key});

  @override
  Widget build(BuildContext context) {
    Widget card() => Expanded(
      child: Container(
        height: 360,
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(16),
          border: Border.all(color: AppColors.cardBorder),
        ),
      ),
    );
    return Row(children: <Widget>[card(), const SizedBox(width: 14), card()]);
  }
}

/// El diálogo de confirmación (D04). Hace él la llamada porque «Merging…» y
/// los avisos de D06 viven dentro del diálogo. Se cierra con el [MergeResult]
/// si salió bien; con `merge.stale` cambia a «Couldn't merge» con «Refresh the
/// list» (D06a) y se cierra con ese resultado al pulsarlo; con el resto de
/// fallos se queda abierto, con el aviso y «Merge» disponible otra vez.
class MergeConfirmDialog extends ConsumerStatefulWidget {
  const MergeConfirmDialog({required this.preview, super.key});

  final MergePreview preview;

  @override
  ConsumerState<MergeConfirmDialog> createState() => _MergeConfirmDialogState();
}

class _MergeConfirmDialogState extends ConsumerState<MergeConfirmDialog> {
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
              .mergeTracks(
                baseUrl: baseUrl,
                absorbedId: widget.preview.absorbed.id,
                survivorId: widget.preview.survivor.id,
                reason: reason.isEmpty ? null : reason,
              );
    if (!mounted) {
      return;
    }
    if (result is MergeDone) {
      Navigator.of(context).pop(result);
      return;
    }
    setState(() {
      _isMerging = false;
      _failure = (result as MergeFailed).failure;
    });
  }

  String _side(MergeTrackDetail detail) => AppStrings.mergeDialogSide(
    detail.title,
    AppStrings.mergeShortDate(detail.createdAt),
    _audioText(detail.audioState),
  );

  @override
  Widget build(BuildContext context) {
    final MergePreview preview = widget.preview;
    final bool isStale = _failure == MergeFailure.stale;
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
                child: isStale ? _staleBody() : _confirmBody(preview),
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

  Widget _confirmBody(MergePreview preview) {
    final String audioSentence = switch (preview.audioOutcome) {
      MergeAudioOutcome.keepSurvivor => AppStrings.mergeKeepsAudio,
      MergeAudioOutcome.takeAbsorbed => AppStrings.mergeTakesAudio,
      MergeAudioOutcome.none => AppStrings.mergeNeitherAudio,
    };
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
        _title(AppStrings.mergeSheetTitle),
        const SizedBox(height: 16),
        Text(
          '${_side(preview.absorbed)}${AppStrings.mergeDialogWillBeMergedInto}'
          '${_side(preview.survivor)}.${AppStrings.mergeSheetBodyTail}',
          style: AppTypography.body.copyWith(
            fontSize: 13.5,
            height: 1.55,
            color: AppColors.textSecondary,
          ),
        ),
        const SizedBox(height: 16),
        _Note(
          isInfo: true,
          children: <InlineSpan>[TextSpan(text: audioSentence)],
        ),
        if (preview.cancelsDownload) ...<Widget>[
          const SizedBox(height: 16),
          const _Note(
            children: <InlineSpan>[
              TextSpan(text: AppStrings.mergeDesktopDownloadCancelled),
            ],
          ),
        ],
        const SizedBox(height: 16),
        Text(
          preview.cancelsDownload
              ? AppStrings.mergeUndoNoteCancelled
              : AppStrings.mergeUndoNote,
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
                ? '${AppStrings.mergeBusyTitle}${AppStrings.mergeBusyBody}'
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
