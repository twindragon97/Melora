/// «Compare» de artistas en móvil (M24d C7-4a, maqueta 03c/03d de
/// `docs/design/m24d-mobile.html`).
///
/// Solo pinta, preselecciona y bloquea. Quién se queda lo propone el servidor
/// (`suggested_survivor_id`) y si hay conflicto de MusicBrainz lo dice
/// `blocked`: el cliente no re-deriva ninguna de las dos cosas. El botón
/// «Merge» todavía no fusiona (C7-4b).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_duplicates_repository.dart';
import '../../state/admin_duplicate_artists.dart';
import '../../state/session_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';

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

  @override
  Widget build(BuildContext context) {
    final ArtistMergePreview? preview = _preview;
    final List<Widget> blocks = <Widget>[
      PageHeader(
        title: AppStrings.mergeCompareTitle,
        small: true,
        onBack: () => Navigator.of(context).pop(),
      ),
      if (preview != null) ...<Widget>[
        if (preview.blocked)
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
        _columns(preview),
        // C7-4b: aquí se abrirá la confirmación. Hoy, habilitado y sin acción.
        _FullButton(
          label: AppStrings.mergeAction,
          isPrimary: true,
          isEnabled: !preview.blocked,
          onTap: () {},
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

  Widget _columns(ArtistMergePreview preview) {
    final Map<String, MergeArtistDetail> byId = <String, MergeArtistDetail>{
      preview.absorbed.id: preview.absorbed,
      preview.survivor.id: preview.survivor,
    };
    Widget column(String id) => Expanded(
      child: _ArtistColumn(
        detail: byId[id]!,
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
  final VoidCallback onPick;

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
                            color: isKept ? AppColors.success : Colors.white24,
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
  const _Banner({required this.text});

  final String text;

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
        child: Text(
          text,
          style: AppTypography.body.copyWith(
            fontSize: 12.5,
            height: 1.5,
            fontWeight: FontWeight.w700,
            color: AppColors.failedLight,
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
  });

  final String label;
  final bool isEnabled;
  final VoidCallback onTap;
  final bool isPrimary;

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
          opacity: isEnabled ? 1 : 0.4,
          child: Container(
            height: 50,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              gradient: isPrimary ? AppGradients.cta : null,
              color: isPrimary ? null : AppColors.ghostFillStrong,
              borderRadius: BorderRadius.circular(15),
            ),
            child: ExcludeSemantics(
              child: Text(
                label,
                style: AppTypography.button.copyWith(
                  fontSize: 14,
                  color: isPrimary ? Colors.white : AppColors.textSecondary,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
