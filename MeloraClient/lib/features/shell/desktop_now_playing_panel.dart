/// Contenido de la pestaña "Now playing" del panel derecho de escritorio
/// (D:L676-698): portada, título, corazón y ficha técnica del asset.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../domain/artwork.dart';
import '../../domain/track.dart';
import '../../state/catalog_controller.dart';
import '../../state/playback_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/hoverable.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/strings/number_format.dart';
import 'desktop_playback_bar.dart' show DesktopLikeButton;

class DesktopNowPlayingPanel extends ConsumerWidget {
  const DesktopNowPlayingPanel({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    ref.watch(catalogControllerProvider);
    // Mismo criterio que el mini-player móvil y la barra de reproducción:
    // la pista que ya trae el estado de reproducción gana sobre el catálogo
    // simulado, donde una pista del servidor nunca está.
    final Track? track =
        playback.track ??
        (playback.currentTrackId == null
            ? null
            : catalog.trackById(playback.currentTrackId!));

    if (track == null) {
      return _PanelEmpty(message: AppStrings.playerNothingPlaying);
    }
    final Artwork? artwork = catalog.artworkOf(track.artworkId);
    final AudioFormatInfo? format = track.format;

    return ListView(
      padding: const EdgeInsets.fromLTRB(14, 16, 14, 20),
      children: <Widget>[
        LayoutBuilder(
          builder: (BuildContext context, BoxConstraints constraints) {
            return DecoratedBox(
              decoration: BoxDecoration(
                boxShadow: <BoxShadow>[
                  BoxShadow(
                    color: AppColors.elevationShadow,
                    blurRadius: 50,
                    offset: const Offset(0, 26),
                    spreadRadius: -26,
                  ),
                ],
              ),
              child: artwork == null
                  ? ArtworkImage.server(
                      artworkId: track.artworkId,
                      fallbackText: track.artworkFallbackText,
                      size: constraints.maxWidth,
                      radius: BorderRadius.circular(16),
                      initialsFontSize: 54,
                    )
                  : ArtworkImage(
                      artwork: artwork,
                      fallbackText: track.artworkFallbackText,
                      size: constraints.maxWidth,
                      radius: BorderRadius.circular(16),
                      initialsFontSize: 54,
                    ),
            );
          },
        ),
        const SizedBox(height: 16),
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    track.title,
                    style: AppTypography.sheetTitle.copyWith(
                      fontSize: 18,
                      height: 1.2,
                    ),
                  ),
                  const SizedBox(height: 5),
                  Text(
                    track.artistName,
                    style: AppTypography.rowSubtitle.copyWith(fontSize: 13),
                  ),
                ],
              ),
            ),
            DesktopLikeButton(track: track, size: 36, leadingGap: 12),
          ],
        ),
        const SizedBox(height: 16),
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
          decoration: BoxDecoration(
            color: AppColors.factCardFill,
            borderRadius: BorderRadius.circular(13),
          ),
          child: Column(
            children: <Widget>[
              if (track.albumName case final String albumName)
                _Fact(label: AppStrings.desktopFactAlbum, value: albumName),
              _Fact(
                label: AppStrings.desktopFactLength,
                value: AppStrings.trackDurationLabel(track.duration),
              ),
              if (format != null) ...<Widget>[
                _Fact(
                  label: AppStrings.desktopFactFormat,
                  // El contenedor solo se añade si no es el propio códec
                  // ("MP3 · MP3").
                  value:
                      format.codec.toLowerCase() ==
                          format.container.toLowerCase()
                      ? format.codec.toUpperCase()
                      : '${format.codec.toUpperCase()} · '
                            '${format.container.toUpperCase()}',
                ),
                _Fact(
                  label: AppStrings.desktopFactQuality,
                  value:
                      '${format.bitrateKbps} kbps · '
                      '${formatDecimal(format.sampleRateHz / 1000)} kHz',
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 16),
        Hoverable(
          onTap: () => context.go(catalog.artistRoute(track.artistId)),
          builder: (bool hovered) => Container(
            height: 40,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: hovered
                  ? AppColors.interactiveFillHover
                  : AppColors.ghostFill,
              borderRadius: BorderRadius.circular(11),
              border: Border.all(color: AppColors.ghostBorder),
            ),
            child: Text(
              AppStrings.nowPlayingGoToArtist,
              style: AppTypography.buttonSmall.copyWith(
                fontSize: 12.5,
                color: AppColors.textStrong,
              ),
            ),
          ),
        ),
      ],
    );
  }
}

class _Fact extends StatelessWidget {
  const _Fact({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4.5),
      child: Row(
        children: <Widget>[
          Text(
            label,
            style: AppTypography.caption.copyWith(
              fontSize: 11.5,
              color: AppColors.textFaint,
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Text(
              value,
              textAlign: TextAlign.right,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: AppTypography.chip.copyWith(
                fontSize: 11.5,
                fontWeight: FontWeight.w700,
                color: AppColors.textSecondary,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _PanelEmpty extends StatelessWidget {
  const _PanelEmpty({required this.message});

  final String message;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Text(
          message,
          textAlign: TextAlign.center,
          style: AppTypography.caption,
        ),
      ),
    );
  }
}
