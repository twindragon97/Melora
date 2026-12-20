/// Home de escritorio, copiada del prototipo: saludo con
/// "Resume", accesos directos, "Made for you", "Quick picks" y "Recently
/// played" lado a lado.
///
/// Mismas reglas de personalización que el móvil: sin
/// Last.fm no hay mixes ni Quick picks, y mientras se calienta no se fabrica
/// ningún mix de relleno. En su lugar sale la tarjeta que lo explica.
///
/// Los accesos directos del prototipo son álbumes de ejemplo; aquí son lo
/// del usuario: sus canciones que le gustan, sus playlists y sus álbumes
/// guardados. Así no repiten lo que ya enseña "Recently played".
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/lastfm.dart';
import '../../data/api/catalog_responses.dart' show AlbumSummaryResponse;
import '../../data/api/mixes_repository.dart'
    show BecauseYouPlayed, MixSummary;
import '../../domain/server_artwork.dart';
import '../../state/mixes_providers.dart';
import '../../state/server_catalog_controller.dart' show albumFromSummary;
import '../common/desktop_tiles.dart' show DesktopAlbumTile;
import 'because_you_played_region.dart';
import 'made_for_you_region.dart';
import 'mix_families.dart';
import 'quick_picks_region.dart';
import '../../data/api/library_saves_repository.dart' show SavedAlbumEntry;
import '../library/library_index_screens.dart' show savedAlbumRoute;
import '../../data/api/playlists_repository.dart' show PlaylistSummary;
import '../../state/playlists_controller.dart';
import '../../domain/recent_context.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import 'recent_context_route.dart';
import '../../mock/mock_clock.dart';
import '../../state/lastfm_controller.dart';
import '../../state/library_saves_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/recently_played_controller.dart';
import '../../state/recommendation_providers_provider.dart';
import '../../state/saved_albums_controller.dart';
import '../../state/session_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/hoverable.dart';
import '../../ui/loading_state.dart';
import '../../ui/mix_card.dart';
import '../../ui/playlist_cover.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_table_row.dart';
import '../common/desktop_page.dart';
import '../detail/desktop_track_menu.dart';
import '../detail/detail_scaffold.dart' show handleTrackAction;

class DesktopHomeScreen extends ConsumerWidget {
  const DesktopHomeScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SectionLoadState loadState = ref
        .watch(uiFlagsControllerProvider)
        .homeState;

    return switch (loadState) {
      SectionLoadState.loading => const Padding(
        padding: desktopPagePadding,
        child: LoadingState(lineCount: 10),
      ),
      SectionLoadState.error => Center(
        child: ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.homeLoadError,
          shell: MeloraShell.desktop,
          onRetry: () => ref
              .read(uiFlagsControllerProvider.notifier)
              .setHomeState(SectionLoadState.normal),
        ),
      ),
      SectionLoadState.empty => Center(
        child: EmptyState(
          icon: Icons.library_music_outlined,
          title: AppStrings.homeEmpty,
          shell: MeloraShell.desktop,
          actionLabel: AppStrings.navSearch,
          onActionTap: () => context.go(Routes.search),
        ),
      ),
      SectionLoadState.normal => const _HomeContent(),
    };
  }
}

class _HomeContent extends ConsumerWidget {
  const _HomeContent();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LastFmStatus lastFm = ref.watch(lastFmControllerProvider);
    // Orden del servidor. Un fallo sin datos previos es «sin mixes»: Home
    // sigue con lo demás y `MadeForYouRegion` lo reintenta al reabrir.
    final AsyncValue<List<MixSummary>> mixesState = ref.watch(mixesProvider);
    // Una sola lista filtrada para la tarjeta y para la región: si decidieran
    // con listas distintas, solo radios on_demand dejarían Home sin nada.
    final List<MixSummary> mixes = homeMixes(
      mixesState.value ?? const <MixSummary>[],
    );
    // Mientras la primera carga no ha vuelto no se sabe si hay mixes: decir
    // «calentando» sería afirmar algo que aún no se ha medido.
    final bool isLoadingMixes = mixesState.isLoading && !mixesState.hasValue;

    return DesktopPage(
      children: <Widget>[
        const _Greeting(),
        const _Shortcuts(),
        // `unknown` es «aún no leído»: ni «vincular» ni «calentando».
        ...switch (lastFm.linkState) {
          LastFmLinkState.unknown => const <Widget>[],
          LastFmLinkState.linked =>
            // «Calentando» es no tener todavía ningún mix publicado.
            (mixes.isNotEmpty || isLoadingMixes)
                ? const <Widget>[]
                : <Widget>[
                    // Sin Pro en la clave del servidor y sin otro servicio
                    // trabajando no es «calentando»: no es cuestión de
                    // escuchar más.
                    ...switch (ref.watch(homeLinkedNoMixesNoticeProvider)) {
                      HomeLinkedNoMixesNotice.none => const <Widget>[],
                      HomeLinkedNoMixesNotice.proRequired => <Widget>[
                        _PersonalizationCard(
                          title: AppStrings.homeProRequiredTitle,
                          message: AppStrings.homeProRequiredMessage,
                          showConnect: false,
                        ),
                      ],
                      HomeLinkedNoMixesNotice.warming => <Widget>[
                        _PersonalizationCard(
                          title: AppStrings.homeWarmingTitle,
                          message: AppStrings.homeLastFmWarmingUp,
                          showConnect: false,
                        ),
                      ],
                    },
                  ],
          // Sin vínculo los mixes llegan igual: solo si no hay ninguno se
          // explica qué hace falta, y Last.fm es una opción, no un requisito.
          _ => switch (ref.watch(homeNoMixesPlanProvider)) {
            HomeNoMixesPlan(kind: HomeNoMixesKind.none) => const <Widget>[],
            // Un servidor anterior no genera mixes sin Last.fm: la tarjeta de
            // siempre, aunque la lista de mixes llegue vacía.
            final HomeNoMixesPlan plan
                when plan.kind == HomeNoMixesKind.legacyLinkLastFm =>
              <Widget>[
                _PersonalizationCard(
                  title: AppStrings.homePersonalizeTitle,
                  message: AppStrings.homeLinkLastFmPrompt,
                  showConnect: plan.showsConnect,
                ),
              ],
            final HomeNoMixesPlan plan =>
              (mixes.isNotEmpty || isLoadingMixes)
                  ? const <Widget>[]
                  : <Widget>[
                      _PersonalizationCard(
                        title: plan.kind == HomeNoMixesKind.listenToMusic
                            ? AppStrings.homeNoMixesTitle
                            : AppStrings.homeNoServiceTitle,
                        message: plan.kind == HomeNoMixesKind.listenToMusic
                            ? AppStrings.homeNoMixesMessage
                            : AppStrings.homeNoServiceMessage,
                        showConnect: plan.showsConnect,
                      ),
                    ],
          },
        },
        _MadeForYou(mixes: mixes),
        // Una sección por fila. El prototipo pone "Quick picks" y "Recently
        // played" en dos columnas de la misma fila, pero en una
        // ventana real se leen como si la pantalla estuviera partida en dos.
        // Apiladas, además, Home se lee
        // igual en móvil y en escritorio.
        const _QuickPicks(),
        const _BecauseYouPlayed(),
        const _RecentlyPlayed(columns: 6),
      ],
    );
  }
}

/// Saludo con el botón "Resume".
class _Greeting extends ConsumerWidget {
  const _Greeting();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final String name =
        ref.watch(sessionControllerProvider).user?.displayName ?? '';
    final bool hasLoadedTrack =
        ref.watch(playbackControllerProvider).currentTrackId != null;

    return DesktopPageTitle(
      kicker: _kicker(MockClock.now),
      title: AppStrings.homeGreetingTitle(name),
      trailing: !hasLoadedTrack
          ? null
          : Hoverable(
              onTap: () => _resume(ref),
              builder: (bool hovered) => Container(
                height: 44,
                padding: const EdgeInsets.symmetric(horizontal: 20),
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  gradient: AppGradients.ctaCyan,
                  borderRadius: BorderRadius.circular(12),
                  boxShadow: const <BoxShadow>[
                    BoxShadow(
                      color: Color(0xD98B3DFF),
                      blurRadius: 30,
                      offset: Offset(0, 14),
                      spreadRadius: -14,
                    ),
                  ],
                ),
                foregroundDecoration: hovered
                    ? BoxDecoration(
                        color: const Color(0x1AFFFFFF),
                        borderRadius: BorderRadius.circular(12),
                      )
                    : null,
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    const Icon(
                      Icons.play_arrow_rounded,
                      size: 18,
                      color: Colors.white,
                    ),
                    const SizedBox(width: 7),
                    Text(
                      AppStrings.homeResume,
                      style: AppTypography.button.copyWith(
                        fontSize: 13.5,
                        color: Colors.white,
                      ),
                    ),
                  ],
                ),
              ),
            ),
    );
  }

  /// "Resume": reanuda lo que hay cargado. El botón sólo se pinta si hay algo
  /// cargado; "volver a lo último escuchado" espera a tener fuente.
  void _resume(WidgetRef ref) {
    final PlaybackSessionState session = ref.read(playbackControllerProvider);
    if (session.playbackState != PlaybackState.playing) {
      ref.read(playbackControllerProvider.notifier).togglePlayPause();
    }
  }

  String _kicker(DateTime now) {
    final int hour = now.hour;
    if (hour >= 5 && hour < 12) {
      return AppStrings.homeGreetingMorning;
    }
    if (hour >= 12 && hour < 19) {
      return AppStrings.homeGreetingAfternoon;
    }
    return AppStrings.homeGreetingEvening;
  }
}

/// Accesos directos: tarjetas de 64 px en rejilla de 190 px.
class _Shortcuts extends ConsumerStatefulWidget {
  const _Shortcuts();

  @override
  ConsumerState<_Shortcuts> createState() => _ShortcutsState();
}

class _ShortcutsState extends ConsumerState<_Shortcuts> {
  @override
  void initState() {
    super.initState();
    // Relee los álbumes guardados y el resumen (contador de Liked) al abrir
    // Home.
    Future<void>.microtask(() {
      if (mounted) {
        unawaited(
          ref.read(librarySavesControllerProvider.notifier).reloadSummary(),
        );
        unawaited(ref.read(savedAlbumsControllerProvider.notifier).reload());
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final LibrarySavesState saves = ref.watch(librarySavesControllerProvider);
    final int? likedCount = saves.summary?.likedTracks;
    final SavedAlbumsState albums = ref.watch(savedAlbumsControllerProvider);
    final List<Widget> tiles = <Widget>[
      _ShortcutTile(
        cover: const _LikedCover(size: 48),
        title: AppStrings.libraryLikedSongs,
        // Hasta que llega el resumen no hay cifra: un guion, no un 0 falso.
        subtitle: likedCount == null
            ? AppStrings.libraryCountPending
            : AppStrings.playlistTrackCountLabel(likedCount),
        onTap: () => context.go(Routes.libraryLiked),
      ),
      for (final PlaylistSummary playlist
          in ref.watch(playlistsControllerProvider).playlists)
        _ShortcutTile(
          cover: PlaylistCover(
            fallbackLabel: playlist.name,
            gradientKey: mock_catalog.coverGradientForList(playlist.id),
            tiles: <String>[
              for (final tile in playlist.artworkTiles) tile.artworkId,
            ],
            size: 48,
            radius: BorderRadius.circular(9),
            initialsFontSize: 14,
            decorative: true,
            gloss: CoverGloss.none,
          ),
          title: playlist.name,
          subtitle: AppStrings.playlistTrackCountLabel(playlist.trackCount),
          onTap: () => context.go(Routes.playlist(playlist.id)),
        ),
      // Quitar «Saved» desde la página del álbum lo saca al momento: se lee
      // el override vivo, como en el índice Albums.
      for (final SavedAlbumEntry entry in albums.entries)
        if (saves.savedAlbumOverrides[entry.album.id] ?? true)
          _ShortcutTile(
            cover: ArtworkImage.server(
              artworkId: entry.album.artwork?.artworkId,
              fallbackText: entry.album.title,
              size: 48,
              radius: BorderRadius.circular(9),
              initialsFontSize: 14,
              gloss: CoverGloss.none,
            ),
            title: entry.album.title,
            subtitle: entry.album.primaryArtist.name,
            onTap: () => context.go(savedAlbumRoute(entry.album)),
          ),
    ];

    return DesktopGrid(minTileWidth: 190, children: tiles.take(6).toList());
  }
}

class _ShortcutTile extends StatelessWidget {
  const _ShortcutTile({
    required this.cover,
    required this.title,
    required this.subtitle,
    required this.onTap,
  });

  final Widget cover;
  final String title;
  final String subtitle;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Container(
        constraints: const BoxConstraints(minHeight: 64),
        padding: const EdgeInsets.fromLTRB(8, 8, 14, 8),
        decoration: BoxDecoration(
          color: hovered ? AppColors.veil(0x17) : AppColors.veil(0x0D),
          borderRadius: BorderRadius.circular(12),
        ),
        child: Row(
          children: <Widget>[
            cover,
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  Text(
                    title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.cardTitle,
                  ),
                  const SizedBox(height: 3),
                  Text(
                    subtitle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.caption.copyWith(fontSize: 11.5),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Portada de "Liked songs": degradado rosa con el corazón.
class _LikedCover extends StatelessWidget {
  const _LikedCover({required this.size});

  final double size;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        gradient: AppGradients.cover('gnr'),
        borderRadius: BorderRadius.circular(9),
      ),
      child: Icon(
        Icons.favorite_rounded,
        size: size * 0.42,
        color: Colors.white,
      ),
    );
  }
}

/// Tarjeta de personalización, en ancho de escritorio.
class _PersonalizationCard extends StatelessWidget {
  const _PersonalizationCard({
    required this.title,
    required this.message,
    required this.showConnect,
  });

  final String title;
  final String message;
  final bool showConnect;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(22),
      decoration: BoxDecoration(
        gradient: AppGradients.lastFmCard,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.veil(0x14)),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  title,
                  style: AppTypography.desktopSectionTitle.copyWith(
                    fontWeight: FontWeight.w800,
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  message,
                  style: AppTypography.body.copyWith(
                    color: AppColors.textSecondary,
                  ),
                ),
              ],
            ),
          ),
          if (showConnect) ...<Widget>[
            const SizedBox(width: 24),
            Hoverable(
              onTap: () => context.go(Routes.settingsLinkedAccountsLastFm),
              builder: (bool hovered) => Container(
                height: 44,
                padding: const EdgeInsets.symmetric(horizontal: 20),
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  gradient: AppGradients.ctaCyan,
                  borderRadius: BorderRadius.circular(12),
                ),
                foregroundDecoration: hovered
                    ? BoxDecoration(
                        color: const Color(0x1AFFFFFF),
                        borderRadius: BorderRadius.circular(12),
                      )
                    : null,
                child: Text(
                  AppStrings.homeLinkLastFmButton,
                  style: AppTypography.button.copyWith(
                    fontSize: 13.5,
                    color: Colors.white,
                  ),
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

/// Las filas de mixes ("Made for you", y las familias nuevas):
/// rejillas de 230 px, 216 de alto, en el orden del servidor. Todas viven dentro
/// de la misma [MadeForYouRegion], así que su aparición se anuncia igual y la
/// atribución de Last.fm sale una vez, en la cabecera de la primera fila que se
/// pinte.
class _MadeForYou extends ConsumerWidget {
  const _MadeForYou({required this.mixes});

  final List<MixSummary> mixes;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool showsAttribution = ref.watch(showsLastFmMixAttributionProvider);
    return MadeForYouRegion(
      mixes: mixes,
      builder: (BuildContext context, List<MixSummary> mixes, openLastFm) {
        // Orden fijo y filas vacías ocultas: ni hueco ni encabezado.
        final List<Widget> rows = <Widget>[];
        for (final MixFamilyRow family in homeMixFamilyRows(mixes)) {
          if (rows.isNotEmpty) {
            rows.add(const SizedBox(height: _mixRowsGap));
          }
          rows.add(
            _MixFamilyRow(
              title: family.title,
              mixes: family.mixes,
              onOpenLastFm: rows.isEmpty && showsAttribution
                  ? openLastFm
                  : null,
            ),
          );
        }
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: rows,
        );
      },
    );
  }
}

/// El mismo hueco que `DesktopPage` pone entre secciones.
const double _mixRowsGap = 30;

/// Una fila de mixes (rejilla). Solo la primera lleva la atribución de
/// Last.fm: [onOpenLastFm] es nulo en las demás.
class _MixFamilyRow extends StatelessWidget {
  const _MixFamilyRow({
    required this.title,
    required this.mixes,
    required this.onOpenLastFm,
  });

  final String title;
  final List<MixSummary> mixes;
  final VoidCallback? onOpenLastFm;

  @override
  Widget build(BuildContext context) {
    final VoidCallback? openLastFm = onOpenLastFm;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        DesktopSectionTitle(
          title: title,
          trailingText: AppStrings.sectionOnlyYours,
          trailing: openLastFm == null
              ? null
              : Padding(
                  padding: const EdgeInsets.only(left: 16),
                  child: LastFmAttributionLink(onTap: openLastFm),
                ),
        ),
        const SizedBox(height: 14),
        _MixGrid(mixes: mixes),
      ],
    );
  }
}

/// Rejilla de 230 px, 216 de alto, común a todas las filas de mixes.
class _MixGrid extends StatelessWidget {
  const _MixGrid({required this.mixes});

  final List<MixSummary> mixes;

  @override
  Widget build(BuildContext context) {
    return DesktopGrid(
      minTileWidth: 230,
      gap: 16,
      children: <Widget>[
        for (final MixSummary mix in mixes)
          LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) =>
                MixCard(
                  badge: AppStrings.mixBadge(mix.kind),
                  title: mixDisplayTitle(mix),
                  subtitle: mix.artistNames.join(', '),
                  gradientKey: mixCoverGradientKey(mix.kind),
                  tiles: <String>[
                    for (final ServerArtwork tile in mix.artwork)
                      tile.artworkId,
                  ],
                  radius: 16,
                  width: constraints.maxWidth,
                  height: 216,
                  onTap: () => context.go(Routes.mix(mix.id)),
                ),
          ),
      ],
    );
  }
}

/// "Quick picks", desde `GET /me/recommendations/home`: cinco filas
/// compactas de la tabla de escritorio, las mismas que pintan la búsqueda y las
/// playlists. El comportamiento común está en [QuickPicksRegion].
class _QuickPicks extends ConsumerWidget {
  const _QuickPicks();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);

    return QuickPicksRegion(
      count: 5,
      builder: (BuildContext context, List<TrackListItem> items) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          DesktopSectionTitle(title: AppStrings.homeQuickPicks),
          const SizedBox(height: 12),
          for (int i = 0; i < items.length; i++)
            Padding(
              padding: const EdgeInsets.only(bottom: 2),
              child: TrackTableRow(
                index: i + 1,
                item: items[i],
                layout: TrackTableLayout.compact,
                isNowPlaying: items[i].track.id == playback.currentTrackId,
                isPlaying: playback.isPlayingTrackId(items[i].track.id),
                onTap: () =>
                    handleTrackAction(context, ref, items[i], TrackAction.play),
                onAction: (TrackAction action) =>
                    handleTrackAction(context, ref, items[i], action),
                onContextMenu: (Offset position) =>
                    showDesktopTrackMenu(context, ref, items[i], position),
              ),
            ),
        ],
      ),
    );
  }
}

/// "Because you played X": el escritorio no tiene diseño para esta sección,
/// así que usa el estante de álbumes de la página de artista, con el
/// título de 19 px. El comportamiento común está en [BecauseYouPlayedRegion].
class _BecauseYouPlayed extends StatelessWidget {
  const _BecauseYouPlayed();

  @override
  Widget build(BuildContext context) {
    return BecauseYouPlayedRegion(
      builder: (BuildContext context, BecauseYouPlayed section) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          DesktopSectionTitle(
            title: AppStrings.homeBecauseYouPlayed(section.seedArtistName),
          ),
          const SizedBox(height: 14),
          DesktopGrid(
            minTileWidth: 160,
            gap: 16,
            children: <Widget>[
              for (final AlbumSummaryResponse album in section.albums)
                DesktopAlbumTile(
                  album: albumFromSummary(album, artistId: '', artistName: ''),
                  subtitle: albumYearSubtitle(album.releaseDate),
                  onTap: () => context.go(Routes.albumPage(album.id)),
                ),
            ],
          ),
        ],
      ),
    );
  }
}

/// "Recently played": portadas cuadradas en rejilla, los
/// artistas en círculo. Vienen de `GET /me/recently-played`; sin nada que
/// mostrar no se pinta. Se pide de nuevo cada vez que Home se monta.
class _RecentlyPlayed extends ConsumerStatefulWidget {
  const _RecentlyPlayed({required this.columns});

  final int columns;

  @override
  ConsumerState<_RecentlyPlayed> createState() => _RecentlyPlayedState();
}

class _RecentlyPlayedState extends ConsumerState<_RecentlyPlayed> {
  @override
  void initState() {
    super.initState();
    Future<void>.microtask(
      () => ref.read(recentlyPlayedControllerProvider.notifier).refresh(),
    );
  }

  @override
  Widget build(BuildContext context) {
    final List<RecentContext> items = ref
        .watch(recentlyPlayedControllerProvider)
        .items
        .take(widget.columns)
        .toList();
    if (items.isEmpty) {
      return const SizedBox.shrink();
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        DesktopSectionTitle(title: AppStrings.homeRecentlyPlayed),
        const SizedBox(height: 12),
        DesktopGrid(
          minTileWidth: 120,
          maxColumns: widget.columns,
          children: <Widget>[
            for (final RecentContext item in items)
              _RecentTile(
                title: recentContextTitle(item),
                subtitle: switch (item.kind) {
                  RecentContextKind.artist => AppStrings.detailKindArtist,
                  RecentContextKind.playlist => AppStrings.detailKindPlaylist,
                  RecentContextKind.album => item.artistName ?? '',
                  RecentContextKind.likedSongs => '',
                  RecentContextKind.externalAlbum => '',
                },
                isArtist: item.kind == RecentContextKind.artist,
                artworkId: item.artwork?.artworkId,
                gradientKey: switch (item.kind) {
                  RecentContextKind.playlist =>
                    mock_catalog.coverGradientForList(item.id),
                  RecentContextKind.likedSongs => 'gnr',
                  _ => null,
                },
                icon: item.kind == RecentContextKind.likedSongs
                    ? Icons.favorite_rounded
                    : null,
                coverTiles: item.kind == RecentContextKind.playlist
                    ? <String>[
                        for (final tile in item.artworkTiles) tile.artworkId,
                      ]
                    : null,
                onTap: () => context.go(recentContextRoute(item)),
              ),
          ],
        ),
      ],
    );
  }
}

class _RecentTile extends StatelessWidget {
  const _RecentTile({
    required this.title,
    required this.subtitle,
    required this.isArtist,
    required this.onTap,
    this.artworkId,
    this.gradientKey,
    this.icon,
    this.coverTiles,
  });

  final String title;
  final String subtitle;
  final bool isArtist;

  /// Teselas de una playlist: si no es null la portada es un mosaico
  /// (`PlaylistCover`), con el degradado de [gradientKey] si está vacío.
  final List<String>? coverTiles;

  /// Carátula del servidor; sin ella, el camino de siempre.
  final String? artworkId;

  /// Portada de playlist del prototipo; sin ella, la inicial de siempre.
  final String? gradientKey;

  /// Icono en lugar de las iniciales (Liked Songs).
  final IconData? icon;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) =>
                DecoratedBox(
                  decoration: BoxDecoration(
                    shape: isArtist ? BoxShape.circle : BoxShape.rectangle,
                    boxShadow: <BoxShadow>[
                      BoxShadow(
                        color: AppColors.heavyShadow,
                        blurRadius: 30,
                        offset: const Offset(0, 16),
                        spreadRadius: -20,
                      ),
                    ],
                  ),
                  child: Opacity(
                    opacity: hovered ? 0.88 : 1,
                    child: coverTiles != null
                        ? PlaylistCover(
                            tiles: coverTiles!,
                            fallbackLabel: title,
                            gradientKey: gradientKey,
                            size: constraints.maxWidth,
                            radius: BorderRadius.circular(13),
                            initialsFontSize: 28,
                            decorative: true,
                          )
                        : artworkId == null
                        ? ArtworkImage(
                            fallbackText: title,
                            gradientKey: gradientKey,
                            icon: icon,
                            size: constraints.maxWidth,
                            radius: BorderRadius.circular(13),
                            circle: isArtist,
                            initialsFontSize: 28,
                          )
                        : ArtworkImage.server(
                            artworkId: artworkId!,
                            fallbackText: title,
                            gradientKey: gradientKey,
                            icon: icon,
                            size: constraints.maxWidth,
                            radius: BorderRadius.circular(13),
                            circle: isArtist,
                            initialsFontSize: 28,
                          ),
                  ),
                ),
          ),
          const SizedBox(height: 9),
          Text(
            title,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: AppTypography.cardTitle.copyWith(fontSize: 13),
          ),
          const SizedBox(height: 2),
          Text(
            subtitle,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: AppTypography.caption.copyWith(fontSize: 11.5),
          ),
        ],
      ),
    );
  }
}
