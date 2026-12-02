import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import '../domain/artwork.dart';
import '../domain/track.dart';
import '../domain/track_list.dart';
import '../state/library_saves_controller.dart';
import 'artwork_image.dart';
import 'download_bar.dart';
import 'strings/app_strings.dart';

/// Acción protagonista de una fila, según la disponibilidad de la pista.
///
/// Es una elección de presentación (cuál de las acciones ya calculadas por
/// `trackActionsFor` se enseña como botón principal), no una nueva derivación
/// de estado: `failed` y `needsPick` nunca se mezclan porque cada
/// disponibilidad solo tiene una entrada aquí.
const Map<Availability, TrackAction> _primaryActionByAvailability =
    <Availability, TrackAction>{
      Availability.available: TrackAction.play,
      Availability.downloading: TrackAction.cancelDownload,
      Availability.queued: TrackAction.cancelDownload,
      Availability.matching: TrackAction.cancelDownload,
      Availability.needsPick: TrackAction.choosePick,
      Availability.failed: TrackAction.retryDownload,
      Availability.notAvailable: TrackAction.download,
    };

/// Getter y no `const`: la etiqueta depende del idioma activo en cada lectura.
Map<TrackAction, String> get _primaryActionLabels => <TrackAction, String>{
  TrackAction.play: AppStrings.actionPlay,
  TrackAction.retryDownload: AppStrings.actionRetryDownload,
  TrackAction.choosePick: AppStrings.actionChoosePick,
  TrackAction.cancelDownload: AppStrings.actionCancelDownload,
  TrackAction.download: AppStrings.actionDownload,
};

/// Acción principal a mostrar como botón de [item]. La comparten [TrackRow] y
/// `TrackTableRow`, para que las dos presentaciones nunca diverjan. Si la
/// acción no está entre las calculadas por `trackActionsFor` —por ejemplo,
/// porque al usuario le falta el permiso de descargar—, no hay botón.
TrackAction? primaryTrackActionFor(TrackListItem item) {
  final TrackAction? candidate =
      _primaryActionByAvailability[item.availability];
  if (candidate == null || !item.availableActions.contains(candidate)) {
    return null;
  }
  return candidate;
}

/// Texto visible de una acción devuelta por [primaryTrackActionFor].
String trackActionLabel(TrackAction action) =>
    _primaryActionLabels[action] ?? '';

/// M6 §6.3 (andamiaje del cliente, corrección 2026-09-28, retirado en M13):
/// si una fila puede dibujar el control Download **apagado** en vez de
/// ocultarlo. El contrato de M6 no distingue "no tienes permiso" (se oculta,
/// [primaryTrackActionFor] ya lo hace bien) de "este servidor no sirve la
/// acción todavía" (el owner quiere verla apagada) -- así que quien
/// construye la fila tiene que decírselo explícitamente. Solo aplica cuando
/// no hay ya una píldora real que mostrar: una fila `notAvailable` con
/// `download` en `available_actions[]` sigue dibujando el botón que
/// funciona.
bool shouldShowDisabledDownloadScaffold(TrackListItem item) =>
    !item.isUpstreamUnavailable &&
    item.availability == Availability.notAvailable &&
    !item.availableActions.contains(TrackAction.download);

/// Acciones que el prototipo enseña como **píldora** dentro de la fila.
///
/// El prototipo solo pone botón en dos casos: "Download" en una pista que no
/// está en el servidor y "Try again" en una fallida. Se añade "Choose" para
/// `needsPick`, que el prototipo no modela y `D-82` exige. Las demás acciones
/// —cancelar, repriorizar, añadir a la cola…— están en el menú de la fila.
const Set<TrackAction> _pillActions = <TrackAction>{
  TrackAction.download,
  TrackAction.retryDownload,
  TrackAction.choosePick,
};

/// Fila de pista: la presentación móvil, copiada de `TrackRow.dc.html`.
///
/// Anatomía, de izquierda a derecha:
/// - portada de 48 px, apagada si la pista no está disponible o ha fallado, y
///   con el ecualizador encima si es la que suena;
/// - título (azul si suena, más apagado si no está en el servidor) con un
///   punto rosa si le gusta al usuario;
/// - artista y, salvo que la pista esté disponible, su estado con un punto
///   del color del estado;
/// - si se está descargando, barra de progreso y sus datos;
/// - a la derecha, la duración, el porcentaje o la posición en cola, y la
///   píldora de acción cuando corresponde.
///
/// `D-11`: el menú de acciones se abre con pulsación larga y con `⋯`. Por eso
/// [onMore] pinta un `⋯` discreto al final cuando quien construye la fila lo
/// pasa; es la única licencia respecto al prototipo, que es anterior a esa
/// decisión.
class TrackRow extends StatelessWidget {
  const TrackRow({
    required this.item,
    required this.isNowPlaying,
    this.isPlaying = false,
    this.onTap,
    this.onAction,
    this.onLongPress,
    this.onMore,
    this.subtitle,
    this.queuePosition,
    this.showDisabledDownloadScaffold = false,
    super.key,
  });

  final TrackListItem item;
  final bool isNowPlaying;

  /// Con [isNowPlaying], si el reproductor local suena de verdad (no en
  /// pausa). Quien construye la fila lo saca de `PlaybackSessionState`
  /// (`playback.isPlayingTrackId`), nunca de `item.playbackState`: ese campo
  /// es la foto que trae el servidor y D-122 es justo el defecto de haberlo
  /// usado aquí.
  final bool isPlaying;
  final VoidCallback? onTap;
  final ValueChanged<TrackAction>? onAction;
  final VoidCallback? onLongPress;
  final VoidCallback? onMore;

  /// Segunda línea en lugar del artista. El prototipo enseña "artista · álbum"
  /// en historial, favoritos y búsqueda.
  final String? subtitle;

  /// Posición en la cola de descargas, para enseñar "#2" en una pista en cola.
  final int? queuePosition;

  /// M6 §6.3: opción aditiva, apagada por defecto -- el camino simulado no
  /// cambia de aspecto. Solo la activan las pantallas del catálogo real
  /// (`features/catalog/`); ver [shouldShowDisabledDownloadScaffold].
  final bool showDisabledDownloadScaffold;

  @override
  Widget build(BuildContext context) {
    final Availability availability = item.availability;
    final TrackAction? primary = primaryTrackActionFor(item);
    final TrackAction? pill = primary != null && _pillActions.contains(primary)
        ? primary
        : null;
    final bool disabledDownload =
        pill == null &&
        showDisabledDownloadScaffold &&
        shouldShowDisabledDownloadScaffold(item);

    return Material(
      type: MaterialType.transparency,
      child: InkWell(
        onTap: onTap,
        onLongPress: onLongPress,
        borderRadius: BorderRadius.circular(14),
        hoverColor: AppColors.veil(0x0B),
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 62),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 9),
            child: Row(
              children: <Widget>[
                _cover(availability),
                const SizedBox(width: 13),
                Expanded(child: _texts()),
                const SizedBox(width: 10),
                ..._trailing(pill, disabledDownload),
              ],
            ),
          ),
        ),
      ),
    );
  }

  /// Filas del servidor (`item.artwork == null`): portada por `artworkId`.
  /// Las de la maqueta siguen con su `Artwork` hasta C9.
  Widget _cover(Availability availability) {
    final bool isDimmed =
        item.isUpstreamUnavailable ||
        availability == Availability.notAvailable ||
        availability == Availability.failed;
    final Artwork? mockArtwork = item.artwork;
    if (mockArtwork == null) {
      return ArtworkImage.server(
        artworkId: item.track.artworkId,
        fallbackText: item.track.artworkFallbackText,
        size: 48,
        radius: BorderRadius.circular(11),
        initialsFontSize: 15,
        gloss: CoverGloss.row,
        dimmed: isDimmed,
        nowPlaying: isNowPlaying,
        isPlaying: isPlaying,
      );
    }
    return ArtworkImage(
      artwork: mockArtwork,
      fallbackText: item.track.artworkFallbackText,
      size: 48,
      radius: BorderRadius.circular(11),
      initialsFontSize: 15,
      gloss: CoverGloss.row,
      dimmed: isDimmed,
      nowPlaying: isNowPlaying,
      isPlaying: isPlaying,
    );
  }

  Widget _texts() {
    final Availability availability = item.availability;
    final Color titleColor = isNowPlaying
        ? AppColors.blueLight
        : item.isUpstreamUnavailable || availability == Availability.notAvailable
        ? AppColors.textSecondary
        : AppColors.textPrimary;
    final Color stateColor = item.isUpstreamUnavailable
        ? AppColors.textMuted
        : AppColors.colorForAvailability(availability);
    final bool showsStateLabel =
        item.isUpstreamUnavailable || availability != Availability.available;
    final String stateLabel = item.isUpstreamUnavailable
        ? AppStrings.trackNoLongerAvailable
        : AppStrings.availabilityLabel(availability, MeloraShell.mobile);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Row(
          children: <Widget>[
            Flexible(
              child: Text(
                item.track.title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.rowTitle.copyWith(color: titleColor),
              ),
            ),
            _LikedDot(item: item),
          ],
        ),
        const SizedBox(height: 4),
        Row(
          children: <Widget>[
            Flexible(
              child: Text(
                subtitle ?? item.track.artistName,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.rowSubtitle,
              ),
            ),
            // Una pista disponible no lleva etiqueta: en el prototipo, estar
            // en el servidor es lo normal y solo se señala lo demás.
            if (showsStateLabel) ...<Widget>[
              const SizedBox(width: 7),
              Container(
                width: 5,
                height: 5,
                decoration: BoxDecoration(
                  color: stateColor,
                  shape: BoxShape.circle,
                ),
              ),
              const SizedBox(width: 5),
              Flexible(
                child: Text(
                  stateLabel,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: AppTypography.statusLabel.copyWith(color: stateColor),
                ),
              ),
            ],
          ],
        ),
        if (availability == Availability.downloading &&
            item.downloadProgress != null) ...<Widget>[
          const SizedBox(height: 6),
          DownloadBar(progress: item.downloadProgress),
        ],
      ],
    );
  }

  List<Widget> _trailing(TrackAction? pill, bool disabledDownload) {
    final String? value = _trailingValue();
    return <Widget>[
      if (value != null) Text(value, style: AppTypography.rowTrailing),
      if (value != null && (pill != null || disabledDownload))
        const SizedBox(width: 10),
      if (pill != null)
        _ActionPill(
          action: pill,
          onPressed: onAction == null ? null : () => onAction!(pill),
        )
      else if (disabledDownload)
        const _DisabledDownloadPill(),
      if (onMore != null)
        IconButton(
          onPressed: onMore,
          icon: Icon(Icons.more_horiz, color: AppColors.textDisabled),
          visualDensity: VisualDensity.compact,
          tooltip: AppStrings.trackActionsSheetTitle,
        ),
    ];
  }

  /// Duración si está disponible, porcentaje si se descarga, posición si está
  /// en cola (M:L1136). En los demás estados, nada.
  String? _trailingValue() {
    switch (item.availability) {
      case Availability.available:
        final Duration? duration = item.duration;
        return duration == null
            ? null
            : AppStrings.trackDurationLabel(duration);
      case Availability.downloading:
        final double? percent = item.downloadProgress?.determinateFraction;
        return percent == null ? null : '${(percent * 100).round()}%';
      case Availability.queued:
        return queuePosition == null ? null : '#$queuePosition';
      case Availability.matching:
      case Availability.needsPick:
      case Availability.failed:
      case Availability.notAvailable:
        return null;
    }
  }
}

/// Punto rosa de «en Liked». Lo que el usuario acaba de hacer
/// (`likedOverrides`) manda sobre el `user_state` con el que llegó la fila.
class _LikedDot extends ConsumerWidget {
  const _LikedDot({required this.item});

  final TrackListItem item;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool isLiked = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) => saves.isTrackLiked(
          item.track.id,
          rowSaysLiked: item.userState.isLiked,
        ),
      ),
    );
    if (!isLiked) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: const EdgeInsets.only(left: 7),
      child: Container(
        width: 11,
        height: 11,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          gradient: AppGradients.likedDot,
        ),
      ),
    );
  }
}

/// Píldora "Download" apagada (M6 §6.3): mismas medidas que [_ActionPill],
/// sin `onTap` y con los colores neutros de un control deshabilitado. Nunca
/// se confunde visualmente con la píldora que sí funciona.
class _DisabledDownloadPill extends StatelessWidget {
  const _DisabledDownloadPill();

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      enabled: false,
      label: trackActionLabel(TrackAction.download),
      child: Container(
        constraints: const BoxConstraints(minHeight: 34),
        padding: const EdgeInsets.symmetric(horizontal: 15),
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: AppColors.ghostFillStrong,
          borderRadius: BorderRadius.circular(99),
          border: Border.all(color: AppColors.ghostBorder),
        ),
        child: Text(
          trackActionLabel(TrackAction.download),
          style: AppTypography.buttonSmall.copyWith(
            color: AppColors.textDisabled,
          ),
        ),
      ),
    );
  }
}

/// Píldora de acción de una fila (`TrackRow.dc.html` L55): 34 px de alto,
/// texto de 12,5 px y fondo según la acción.
class _ActionPill extends StatelessWidget {
  const _ActionPill({required this.action, required this.onPressed});

  final TrackAction action;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    final Decoration decoration = switch (action) {
      TrackAction.retryDownload => BoxDecoration(
        color: AppColors.retryFill,
        borderRadius: BorderRadius.circular(99),
      ),
      TrackAction.choosePick => BoxDecoration(
        color: AppColors.tint(AppColors.violet, 0.9),
        borderRadius: BorderRadius.circular(99),
      ),
      _ => BoxDecoration(
        gradient: AppGradients.action,
        borderRadius: BorderRadius.circular(99),
      ),
    };
    final String label = switch (action) {
      TrackAction.choosePick => AppStrings.rowActionChoose,
      _ => trackActionLabel(action),
    };

    return Semantics(
      button: true,
      label: label,
      child: GestureDetector(
        onTap: onPressed,
        child: Container(
          constraints: const BoxConstraints(minHeight: 34),
          padding: const EdgeInsets.symmetric(horizontal: 15),
          alignment: Alignment.center,
          decoration: decoration,
          child: Text(label, style: AppTypography.buttonSmall),
        ),
      ),
    );
  }
}
