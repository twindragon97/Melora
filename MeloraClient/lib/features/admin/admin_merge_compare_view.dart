/// «Compare» (03), «Merge these tracks?» (04) y los errores del merge (06) en
/// móvil (M24d C2, maqueta `docs/design/m24d-mobile.html`).
///
/// Dos columnas con **solo datos de catálogo**. Lo que va a pasar con el audio
/// y con la descarga lo calcula el servidor (`merge-preview`): aquí se enseña,
/// no se deriva. Como el resultado depende de qué lado se queda, cambiar la
/// preselección vuelve a pedir la vista previa en la dirección contraria y el
/// botón «Merge» espera a tenerla.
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
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';

/// `REASON_MAX_LENGTH` del servidor (`audit/entry.py`); el límite es inclusivo.
const int mergeReasonMaxLength = 500;

const double _columnGap = 10;

enum _Load { loading, loaded, failed }

class AdminMergeCompareView extends ConsumerStatefulWidget {
  const AdminMergeCompareView({required this.pair, super.key});

  final DuplicatePair pair;

  @override
  ConsumerState<AdminMergeCompareView> createState() =>
      _AdminMergeCompareViewState();
}

class _AdminMergeCompareViewState extends ConsumerState<AdminMergeCompareView> {
  /// Vistas previas ya pedidas, por id de la pista que se queda.
  final Map<String, MergePreview> _previews = <String, MergePreview>{};
  _Load _load = _Load.loading;

  /// Quién se queda. `null` hasta que el servidor propone.
  String? _survivorId;

  AdminDuplicatesRepository get _repository =>
      ref.read(adminDuplicatesRepositoryProvider);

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

  /// Pide la vista previa con [survivorId] como superviviente. Devuelve `null`
  /// si no hay una (y ya dejó el estado en consecuencia).
  Future<MergePreview?> _fetch(String survivorId) async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final AdminDuplicatesController controller = ref.read(
      adminDuplicatesProvider.notifier,
    );
    final NavigatorState navigator = Navigator.of(context);
    setState(() => _load = _Load.loading);
    final MergePreviewResult result = baseUrl == null
        ? const MergePreviewFailure()
        : await _repository.fetchTrackMergePreview(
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
        // Otro admin ya la fusionó o la borró (02h): se vuelve a 02 marcada.
        controller.markChanged(widget.pair.pairKey);
        navigator.pop();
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
    final NavigatorState navigator = Navigator.of(context);
    final MergeResult? result = await showModalBottomSheet<MergeResult>(
      context: context,
      useRootNavigator: true,
      isScrollControlled: true,
      isDismissible: false,
      enableDrag: false,
      backgroundColor: Colors.transparent,
      barrierColor: AppColors.sheetScrim,
      builder: (BuildContext _) => MergeConfirmSheet(preview: preview),
    );
    if (!mounted) {
      return;
    }
    switch (result) {
      case MergeDone(:final String mergeId):
        // El aviso sobrevive a esta pantalla, así que su «Undo» no puede
        // usar el `ref` de ella.
        final ProviderContainer container = ProviderScope.containerOf(context);
        final String survivorTitle = preview.survivor.title;
        ref.read(toastControllerProvider.notifier).showWithActions(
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
        navigator.pop();
      case MergeFailed(failure: MergeFailure.stale):
        controller.refreshAfterStale();
        navigator.pop();
      case MergeFailed():
      case null:
        break;
    }
  }

  void _notDuplicate() {
    ref.read(adminDuplicatesProvider.notifier).dismiss(widget.pair);
    Navigator.of(context).pop();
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
      PageHeader(
        title: AppStrings.mergeCompareTitle,
        small: true,
        onBack: () => Navigator.of(context).pop(),
      ),
      if (anyPreview != null) ...<Widget>[
        if (anyPreview.warnings.isEmpty)
          Text(
            AppStrings.mergeCompareLead,
            style: AppTypography.body.copyWith(
              fontSize: 13.5,
              height: 1.55,
              color: AppColors.textMuted,
            ),
          )
        else
          _warningNote(anyPreview),
        _columns(anyPreview, survivorId),
        _FullButton(
          label: AppStrings.mergeAction,
          isPrimary: true,
          onTap: current == null || isFetching
              ? null
              : () => _openConfirm(current),
        ),
        _FullButton(
          label: AppStrings.duplicatesNotDuplicate,
          onTap: _notDuplicate,
        ),
      ] else if (_load == _Load.failed) ...<Widget>[
        _Note(
          title: AppStrings.mergeLoadFailedTitle,
          body: AppStrings.mergeLoadFailedBody,
          color: AppColors.error,
          textColor: AppColors.failedLight,
        ),
        _FullButton(label: AppStrings.duplicatesTryAgain, onTap: _start),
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

  /// Los avisos son del servidor (`warnings`); la diferencia solo se formatea.
  Widget _warningNote(MergePreview preview) {
    final bool hasDuration = preview.warnings.contains(
      MergeWarning.durationOver3s,
    );
    final bool hasVariant = preview.warnings.contains(
      MergeWarning.variantDiffers,
    );
    final int deltaSeconds =
        ((preview.absorbed.durationMs - preview.survivor.durationMs).abs() /
                1000)
            .round();
    final String delta =
        '${deltaSeconds ~/ 60}:${(deltaSeconds % 60).toString().padLeft(2, '0')}';
    return Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
        decoration: BoxDecoration(
          color: AppColors.tint(AppColors.warning, 0.1),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: AppColors.tint(AppColors.warning, 0.25)),
        ),
        child: Text.rich(
          TextSpan(
            children: <InlineSpan>[
              if (hasDuration) ...<InlineSpan>[
                TextSpan(
                  text: AppStrings.mergeDurationDiffers(delta),
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
                const TextSpan(text: AppStrings.mergeDurationDiffersTail),
              ],
              if (hasDuration && hasVariant) const TextSpan(text: ' '),
              if (hasVariant)
                const TextSpan(
                  text: AppStrings.mergeVariantDiffers,
                  style: TextStyle(fontWeight: FontWeight.w700),
                ),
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

  Widget _columns(MergePreview preview, String? survivorId) {
    final Map<String, MergeTrackDetail> byId = <String, MergeTrackDetail>{
      preview.absorbed.id: preview.absorbed,
      preview.survivor.id: preview.survivor,
    };
    // La portada es cuadrada y llena la columna (maqueta `.cc .art`): su lado
    // sale del ancho disponible, porque `IntrinsicHeight` no admite
    // `LayoutBuilder` dentro.
    return LayoutBuilder(
      builder: (BuildContext _, BoxConstraints box) {
        final double artworkSize = (box.maxWidth - _columnGap) / 2 - 24 - 2;
        Widget column(String id) => Expanded(
          child: _CompareColumn(
            detail: byId[id]!,
            isKept: id == survivorId,
            artworkSize: artworkSize,
            onPick: () => _select(id),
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
      },
    );
  }
}

class _CompareColumn extends StatelessWidget {
  const _CompareColumn({
    required this.detail,
    required this.isKept,
    required this.artworkSize,
    required this.onPick,
  });

  final MergeTrackDetail detail;
  final bool isKept;
  final double artworkSize;
  final VoidCallback onPick;

  static String _duration(int ms) {
    final int seconds = (ms / 1000).round();
    return '${seconds ~/ 60}:${(seconds % 60).toString().padLeft(2, '0')}';
  }

  static const List<String> _months = <String>[
    'Jan',
    'Feb',
    'Mar',
    'Apr',
    'May',
    'Jun',
    'Jul',
    'Aug',
    'Sep',
    'Oct',
    'Nov',
    'Dec',
  ];

  static String _date(DateTime at) =>
      '${at.day} ${_months[at.month - 1]} ${at.year}';

  String _version() {
    final String type = detail.versionType.isEmpty
        ? ''
        : detail.versionType[0].toUpperCase() + detail.versionType.substring(1);
    if (detail.versionLabel.isEmpty) {
      return type;
    }
    final String label = '«${detail.versionLabel}»';
    return type.isEmpty ? label : '$type · $label';
  }

  @override
  Widget build(BuildContext context) {
    final (String audioText, Color audioColor) = switch (detail.audioState) {
      MergeAudioState.available => (
        AppStrings.mergeAudioAvailable,
        AppColors.success,
      ),
      MergeAudioState.downloading => (
        AppStrings.mergeAudioDownloading,
        AppColors.blueLight,
      ),
      MergeAudioState.none => (AppStrings.mergeAudioNone, AppColors.textMuted),
    };
    final String? explicitText = switch (detail.explicitness) {
      'explicit' => AppStrings.mergeExplicit,
      'clean' => AppStrings.mergeClean,
      _ => null,
    };
    final String version = _version();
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
          ArtworkImage.server(
            artworkId: detail.artwork?.artworkId,
            fallbackText: detail.title,
            size: artworkSize,
            radius: BorderRadius.circular(12),
          ),
          const SizedBox(height: 11),
          Text(
            detail.title,
            style: AppTypography.body.copyWith(
              fontSize: 14,
              height: 1.25,
              fontWeight: FontWeight.w800,
              color: AppColors.textPrimary,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            AppStrings.mergeFeat(detail.artistName, detail.featured),
            style: AppTypography.caption.copyWith(
              fontSize: 12,
              color: AppColors.textMuted,
            ),
          ),
          const SizedBox(height: 11),
          _Fact(AppStrings.mergeLength, _duration(detail.durationMs)),
          if (version.isNotEmpty) _Fact(AppStrings.mergeVersion, version),
          if (explicitText != null)
            _Fact(AppStrings.mergeExplicitness, explicitText),
          _Fact(
            AppStrings.mergeAlbum,
            detail.albums.isEmpty
                ? AppStrings.mergeNoAlbum
                : detail.albums.join(', '),
            isMuted: detail.albums.isEmpty,
          ),
          _Fact(
            AppStrings.mergeRecording,
            detail.videoId == null
                ? AppStrings.mergeNoRecording
                : AppStrings.mergeRecordingValue(detail.videoId!),
            isMuted: detail.videoId == null,
            isMono: detail.videoId != null,
          ),
          _Fact(AppStrings.mergeAudio, audioText, color: audioColor),
          _Fact(AppStrings.mergeAdded, _date(detail.createdAt)),
          const Spacer(),
          Semantics(
            button: true,
            inMutuallyExclusiveGroup: true,
            checked: isKept,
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
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: AppColors.tint(color, 0.14),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(
        label,
        style: AppTypography.chip.copyWith(fontSize: 10.5, color: color),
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
    this.color,
  });

  final String label;
  final String value;
  final bool isMuted;
  final bool isMono;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    final Color valueColor =
        color ??
        (isMuted
            ? AppColors.textMuted
            : isMono
            ? AppColors.textSecondary
            : AppColors.textPrimary);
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
        height: 360,
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: AppColors.cardBorder),
        ),
      ),
    );
    return Row(children: <Widget>[card(), const SizedBox(width: 10), card()]);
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

/// Botón de ancho completo de la maqueta (`.btn`, `.btn.sec`). Sin [onTap] se
/// ve atenuado y no responde; con [isBusy] enseña el giro junto a [label].
class _FullButton extends StatelessWidget {
  const _FullButton({
    required this.label,
    required this.onTap,
    this.isPrimary = false,
    this.isBusy = false,
  });

  final String label;
  final VoidCallback? onTap;
  final bool isPrimary;
  final bool isBusy;

  @override
  Widget build(BuildContext context) {
    final bool isEnabled = onTap != null;
    return Semantics(
      button: true,
      enabled: isEnabled,
      label: label,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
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

/// La hoja de confirmación (04). Hace ella la llamada porque «Merging…» y los
/// avisos de 06 viven dentro de la hoja. Se cierra con el [MergeResult] si
/// salió bien o dio `merge.stale` (hay que volver a 02); con el resto de
/// fallos se queda abierta, con el aviso y «Merge» disponible otra vez.
class MergeConfirmSheet extends ConsumerStatefulWidget {
  const MergeConfirmSheet({required this.preview, super.key});

  final MergePreview preview;

  @override
  ConsumerState<MergeConfirmSheet> createState() => _MergeConfirmSheetState();
}

class _MergeConfirmSheetState extends ConsumerState<MergeConfirmSheet> {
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
    final bool isStale =
        result is MergeFailed && result.failure == MergeFailure.stale;
    if (result is MergeDone || isStale) {
      Navigator.of(context).pop(result);
      return;
    }
    setState(() {
      _isMerging = false;
      _failure = (result as MergeFailed).failure;
    });
  }

  static String _audioLabel(MergeAudioState state) => switch (state) {
    MergeAudioState.available => AppStrings.mergeWithAudio,
    MergeAudioState.downloading => AppStrings.mergeDownloadingAudio,
    MergeAudioState.none => AppStrings.mergeWithoutAudio,
  };

  Widget _check(Widget content, {bool isWarning = false, String mark = ''}) {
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
            color: AppColors.tint(
              isWarning ? AppColors.warning : AppColors.blue,
              0.16,
            ),
          ),
          child: ExcludeSemantics(
            child: Text(
              isWarning ? '!' : mark,
              style: AppTypography.chip.copyWith(
                fontSize: 11,
                color: isWarning ? AppColors.warningLight : AppColors.blueLight,
              ),
            ),
          ),
        ),
        const SizedBox(width: 10),
        Expanded(child: content),
      ],
    );
  }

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

  @override
  Widget build(BuildContext context) {
    final MergePreview preview = widget.preview;
    final String audioSentence = switch (preview.audioOutcome) {
      MergeAudioOutcome.keepSurvivor => AppStrings.mergeKeepsAudio,
      MergeAudioOutcome.takeAbsorbed => AppStrings.mergeTakesAudio,
      MergeAudioOutcome.none => AppStrings.mergeNeitherAudio,
    };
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
                  AppStrings.mergeSheetTitle,
                  style: AppTypography.sheetTitle,
                ),
                const SizedBox(height: 12),
                if (_failure != null && _failure != MergeFailure.stale)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 12),
                    child: _Note(
                      title: isBusyFailure
                          ? AppStrings.mergeBusyTitle
                          : AppStrings.mergeFailedTitle,
                      body: isBusyFailure
                          ? AppStrings.mergeBusyBody
                          : AppStrings.mergeFailedBody,
                      color: isBusyFailure
                          ? AppColors.warning
                          : AppColors.error,
                      textColor: isBusyFailure
                          ? AppColors.warningLight
                          : AppColors.failedLight,
                    ),
                  ),
                _check(
                  Text.rich(
                    TextSpan(
                      children: <InlineSpan>[
                        _bold(preview.absorbed.title),
                        TextSpan(
                          text:
                              ' (${_audioLabel(preview.absorbed.audioState)}) '
                              'will be merged into ',
                        ),
                        _bold(preview.survivor.title),
                        TextSpan(
                          text:
                              ' (${_audioLabel(preview.survivor.audioState)}).'
                              '${AppStrings.mergeSheetBodyTail}',
                        ),
                      ],
                    ),
                    style: _bodyStyle,
                  ),
                  mark: '1',
                ),
                const SizedBox(height: 12),
                _check(Text(audioSentence, style: _bodyStyle), mark: '2'),
                if (preview.cancelsDownload) ...<Widget>[
                  const SizedBox(height: 12),
                  _check(
                    Text.rich(
                      TextSpan(
                        children: <InlineSpan>[
                          const TextSpan(
                            text: AppStrings.mergeDownloadCancelledHead,
                          ),
                          _bold(preview.absorbed.title),
                          const TextSpan(
                            text: AppStrings.mergeDownloadCancelledTail,
                          ),
                        ],
                      ),
                      style: _bodyStyle,
                    ),
                    isWarning: true,
                  ),
                ],
                const SizedBox(height: 12),
                _check(
                  Text(
                    preview.cancelsDownload
                        ? AppStrings.mergeUndoNoteCancelled
                        : AppStrings.mergeUndoNote,
                    style: _bodyStyle,
                  ),
                  mark: '3',
                ),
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
                  onTap: _isMerging || isTooLong ? null : _merge,
                ),
                const SizedBox(height: 12),
                _FullButton(
                  label: AppStrings.mergeCancel,
                  onTap: _isMerging ? null : () => Navigator.of(context).pop(),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
