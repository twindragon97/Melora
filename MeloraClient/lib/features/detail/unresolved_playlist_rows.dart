/// Filas de una playlist importada que todavía no tienen pista (m20 §4.4).
///
/// El servidor las manda aparte, en `unresolved_items` ([DM-1]), con su
/// `position` real (1-based). Aquí se fusionan con las filas con pista **por
/// posición** y se pintan atenuadas, sin carátula y sin reproducirse: no hay
/// audio detrás. No usan `TrackRow` porque éste exige una `Track`; copian su
/// medida y sus textos para que la fila no cambie de altura al resolverse.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/playlists_repository.dart';
import '../../domain/track.dart';
import '../../state/toast_controller.dart';
import '../../ui/strings/app_strings.dart';

/// Una fila sin pista y el número de filas con pista que van antes que ella.
class UnresolvedRowSlot {
  const UnresolvedRowSlot({required this.before, required this.item});

  final int before;
  final UnresolvedPlaylistItem item;
}

/// Dónde va cada fila sin pista entre [shown] (las filas con pista, en el
/// orden que se pinta).
///
/// Sólo en el orden guardado ([isSavedOrder]) tienen sitio por posición: con
/// otro orden de vista (D-176) `position` ya no corresponde a lo que se ve y
/// van al final, en su orden de servidor.
List<UnresolvedRowSlot> unresolvedSlotsFor({
  required List<PlaylistEntry> shown,
  required List<UnresolvedPlaylistItem> unresolved,
  required bool isSavedOrder,
}) {
  final List<UnresolvedPlaylistItem> sorted = <UnresolvedPlaylistItem>[
    ...unresolved,
  ]..sort((a, b) => a.position.compareTo(b.position));
  return <UnresolvedRowSlot>[
    for (final UnresolvedPlaylistItem item in sorted)
      UnresolvedRowSlot(
        before: isSavedOrder
            ? shown
                  .where((PlaylistEntry e) => e.row.position < item.position)
                  .length
            : shown.length,
        item: item,
      ),
  ];
}

/// Una fila de la lista fusionada: o una con pista (`trackIndex` en la lista
/// de pistas) o una sin ella.
class MergedRow {
  const MergedRow.track(int this.trackIndex) : unresolved = null;
  const MergedRow.unresolved(UnresolvedPlaylistItem this.unresolved)
    : trackIndex = null;

  final int? trackIndex;
  final UnresolvedPlaylistItem? unresolved;
}

/// Filas con pista y sin ella en el orden en que se pintan.
List<MergedRow> mergeRows(int trackCount, List<UnresolvedRowSlot> slots) {
  final List<MergedRow> merged = <MergedRow>[];
  int nextSlot = 0;
  for (int i = 0; i <= trackCount; i++) {
    while (nextSlot < slots.length && slots[nextSlot].before <= i) {
      merged.add(MergedRow.unresolved(slots[nextSlot].item));
      nextSlot++;
    }
    if (i < trackCount) {
      merged.add(MergedRow.track(i));
    }
  }
  return merged;
}

/// Enlace de origen regenerado desde el id y nunca copiado tal cual
/// (m20 §4.4). `null` si no es una playlist de Spotify.
String? spotifyPlaylistLink(PlaylistOrigin? origin) {
  if (origin == null || origin.provider != 'spotify') {
    return null;
  }
  final Match? match = RegExp(
    r'^https://open\.spotify\.com/playlist/([A-Za-z0-9]+)(?:[/?#]|$)',
  ).firstMatch(origin.url);
  return match == null
      ? null
      : 'https://open.spotify.com/playlist/${match.group(1)}';
}

Availability _availabilityOf(UnresolvedStatus status) => switch (status) {
  UnresolvedStatus.pending => Availability.matching,
  UnresolvedStatus.needsPick => Availability.needsPick,
  UnresolvedStatus.notFound => Availability.notAvailable,
};

String _labelOf(UnresolvedStatus status) => switch (status) {
  UnresolvedStatus.pending => AppStrings.unresolvedLookingForIt,
  UnresolvedStatus.needsPick => AppStrings.unresolvedNeedsPick,
  UnresolvedStatus.notFound => AppStrings.unresolvedNotFound,
};

bool _reducedMotion(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context) ||
    View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

class UnresolvedPlaylistRow extends StatelessWidget {
  const UnresolvedPlaylistRow({
    required this.item,
    required this.shell,
    this.index,
    this.onPick,
    this.onRemove,
    super.key,
  });

  final UnresolvedPlaylistItem item;
  final MeloraShell shell;

  /// Número de la columna `#` (sólo escritorio).
  final int? index;

  /// Sólo se usa con «Needs your pick».
  final VoidCallback? onPick;

  /// Sólo se usa con «Not found».
  final VoidCallback? onRemove;

  @override
  Widget build(BuildContext context) {
    final bool isDesktop = shell == MeloraShell.desktop;
    final bool canPick = item.status == UnresolvedStatus.needsPick;
    final int? durationMs = item.durationMs;
    final String subtitle = <String>[
      if (item.artists.isNotEmpty) item.artists.join(', '),
      if (durationMs != null)
        AppStrings.trackDurationLabel(Duration(milliseconds: durationMs)),
    ].join(' · ');
    final double coverSize = isDesktop ? 40 : 48;

    return Semantics(
      container: true,
      label: '${item.title}, ${_labelOf(item.status)}',
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          onTap: canPick ? onPick : null,
          borderRadius: BorderRadius.circular(isDesktop ? 11 : 14),
          child: ConstrainedBox(
            constraints: BoxConstraints(minHeight: isDesktop ? 58 : 62),
            child: Padding(
              padding: EdgeInsets.symmetric(
                horizontal: isDesktop ? 12 : 4,
                vertical: 9,
              ),
              child: Row(
                children: <Widget>[
                  if (isDesktop && index != null) ...<Widget>[
                    SizedBox(
                      width: 34,
                      child: Text(
                        '$index',
                        textAlign: TextAlign.right,
                        style: AppTypography.rowTrailing.copyWith(
                          fontSize: 11,
                          color: AppColors.textDisabled,
                        ),
                      ),
                    ),
                    const SizedBox(width: 14),
                  ],
                  Container(
                    width: coverSize,
                    height: coverSize,
                    decoration: BoxDecoration(
                      color: AppColors.ghostFillStrong,
                      borderRadius: BorderRadius.circular(11),
                    ),
                    child: const Icon(
                      Icons.music_note_outlined,
                      size: 20,
                      color: AppColors.textDisabled,
                    ),
                  ),
                  const SizedBox(width: 13),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          item.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppTypography.rowTitle.copyWith(
                            color: AppColors.textMuted,
                          ),
                        ),
                        if (subtitle.isNotEmpty)
                          Text(
                            subtitle,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: AppTypography.rowSubtitle.copyWith(
                              color: AppColors.textFaint,
                            ),
                          ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 10),
                  _StatusLabel(status: item.status),
                  if (onRemove != null &&
                      item.status == UnresolvedStatus.notFound)
                    PopupMenuButton<void>(
                      tooltip: AppStrings.unresolvedMenuTooltip,
                      icon: const Icon(
                        Icons.more_horiz_rounded,
                        color: AppColors.textMuted,
                      ),
                      itemBuilder: (BuildContext context) =>
                          <PopupMenuEntry<void>>[
                            PopupMenuItem<void>(
                              onTap: onRemove,
                              child: const Text(
                                AppStrings.unresolvedRemoveFromPlaylist,
                              ),
                            ),
                          ],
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

/// Texto e icono (nunca sólo color) del estado, con fundido de 200 ms al
/// cambiar de estado en su sitio y sin él con las animaciones apagadas.
class _StatusLabel extends StatelessWidget {
  const _StatusLabel({required this.status});

  final UnresolvedStatus status;

  @override
  Widget build(BuildContext context) {
    final Color color = AppColors.colorForAvailability(_availabilityOf(status));
    final bool reduced = _reducedMotion(context);
    final Widget leading = switch (status) {
      // Una espera nunca se parece a una pausa: un indicador que gira, o un
      // reloj de arena quieto con el movimiento reducido.
      UnresolvedStatus.pending =>
        reduced
            ? Icon(Icons.hourglass_empty_rounded, size: 14, color: color)
            : SizedBox(
                width: 12,
                height: 12,
                child: CircularProgressIndicator(strokeWidth: 2, color: color),
              ),
      UnresolvedStatus.needsPick => Icon(
        Icons.help_outline_rounded,
        size: 14,
        color: color,
      ),
      UnresolvedStatus.notFound => Icon(
        Icons.search_off_rounded,
        size: 14,
        color: color,
      ),
    };
    return AnimatedSwitcher(
      duration: reduced ? Duration.zero : const Duration(milliseconds: 200),
      child: Row(
        key: ValueKey<UnresolvedStatus>(status),
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          leading,
          const SizedBox(width: 6),
          Text(
            _labelOf(status),
            style: AppTypography.statusLabel.copyWith(color: color),
          ),
        ],
      ),
    );
  }
}

/// «Imported from Spotify» bajo el título (m20 §4.4).
///
/// El cliente no tiene paquete para abrir el navegador del sistema y añadir
/// uno es una decisión fuera de esta pieza, así que pulsar **copia** el enlace
/// regenerado [link] y avisa; abrirlo en el navegador queda anotado.
class ImportedFromSpotifyMark extends ConsumerWidget {
  const ImportedFromSpotifyMark({required this.link, super.key});

  final String link;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Semantics(
      button: true,
      label: AppStrings.playlistImportedFromSpotify,
      child: InkWell(
        borderRadius: BorderRadius.circular(8),
        onTap: () async {
          final ToastController toast = ref.read(
            toastControllerProvider.notifier,
          );
          await Clipboard.setData(ClipboardData(text: link));
          toast.show(AppStrings.playlistOriginLinkCopied);
        },
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 4),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              const Icon(
                Icons.link_rounded,
                size: 14,
                color: AppColors.textSecondary,
              ),
              const SizedBox(width: 6),
              Flexible(
                child: Text(
                  AppStrings.playlistImportedFromSpotify,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: AppTypography.caption.copyWith(
                    color: AppColors.textSecondary,
                    decoration: TextDecoration.underline,
                    decorationColor: AppColors.textSecondary,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
