/// Home del móvil, copiada del prototipo (M:L129-218).
///
/// Anatomía: saludo en dos líneas con el avatar; "Recently played" en carrusel
/// de 132 px; "Made for you" con tarjetas de mix; "Quick picks" como lista de
/// filas; "Because you played…" con su insignia "New"; y "Your playlists".
///
/// Reglas de personalización, que mandan sobre el prototipo (el prototipo
/// enseña mixes aunque Last.fm no esté conectado):
/// - **Sin Last.fm** (`D-14`): no hay mixes, ni Quick picks, ni "Because you
///   played". Una tarjeta explica qué se habilita y ofrece conectar Last.fm.
/// - **Calentando** (`D-49`): vinculado pero sin datos suficientes. Se dice, y
///   **no se fabrica ningún mix de relleno**.
/// - **Listo**: la Home completa del diseño.
///
/// Mixes y recomendaciones salen de `personalizedMixesProvider` y
/// `recommendationsProvider`, que ya vienen vacíos en los dos primeros casos.
/// Esta pantalla no vuelve a decidir si hay personalización.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/lastfm.dart';
import '../../domain/library.dart';
import '../../domain/mix.dart';
import '../../domain/playlist.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../mock/mock_clock.dart';
import '../../state/catalog_controller.dart';
import '../../state/lastfm_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/session_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/button_size.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/loading_state.dart';
import '../../ui/mix_card.dart';
import '../../ui/playlist_card.dart';
import '../../ui/primary_button.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../common/page_layout.dart';
import '../detail/detail_scaffold.dart';

class HomeScreen extends ConsumerWidget {
  const HomeScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SectionLoadState loadState = ref
        .watch(uiFlagsControllerProvider)
        .homeState;

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: switch (loadState) {
          SectionLoadState.loading => const Padding(
            padding: EdgeInsets.all(pageSideGap),
            child: LoadingState(lineCount: 8),
          ),
          SectionLoadState.error => Center(
            child: ErrorState(
              icon: Icons.cloud_off,
              title: AppStrings.homeLoadError,
              shell: MeloraShell.mobile,
              onRetry: () => ref
                  .read(uiFlagsControllerProvider.notifier)
                  .setHomeState(SectionLoadState.normal),
            ),
          ),
          SectionLoadState.empty => Center(
            child: EmptyState(
              icon: Icons.library_music_outlined,
              title: AppStrings.homeEmpty,
              shell: MeloraShell.mobile,
              actionLabel: AppStrings.navSearch,
              onActionTap: () => context.go(Routes.search),
            ),
          ),
          SectionLoadState.normal => const _HomeContent(),
        },
      ),
    );
  }
}

class _HomeContent extends ConsumerWidget {
  const _HomeContent();

  /// Orden de los mixes: el prototipo pone primero el Daily Mix y después la
  /// radio de Melora.
  static const List<MixStrategy> _mixOrder = <MixStrategy>[
    MixStrategy.daily,
    MixStrategy.radio,
    MixStrategy.discovery,
    MixStrategy.deepCuts,
    MixStrategy.artist,
    MixStrategy.genre,
  ];

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LastFmStatus lastFm = ref.watch(lastFmControllerProvider);
    final List<Mix> mixes = List<Mix>.of(ref.watch(personalizedMixesProvider))
      ..sort(
        (Mix a, Mix b) => _mixOrder
            .indexOf(a.strategy)
            .compareTo(_mixOrder.indexOf(b.strategy)),
      );
    final List<String> recommendations = ref.watch(recommendationsProvider);
    final LibraryState library = ref.watch(libraryControllerProvider);
    final bool personalized = mixes.isNotEmpty || recommendations.isNotEmpty;

    final List<Widget> sections = <Widget>[
      const _Greeting(),
      if (lastFm.linkState != LastFmLinkState.linked)
        const _PersonalizationCard(
          title: AppStrings.homePersonalizeTitle,
          message: AppStrings.homeLinkLastFmPrompt,
          showConnect: true,
        )
      else if (!personalized)
        const _PersonalizationCard(
          title: AppStrings.homeWarmingTitle,
          message: AppStrings.homeLastFmWarmingUp,
          showConnect: false,
        ),
      _RecentlyPlayed(history: library.history),
      if (mixes.isNotEmpty)
        _MadeForYou(mixes: mixes, attribution: lastFm.attributionText),
      if (recommendations.isNotEmpty)
        _QuickPicks(trackIds: recommendations.take(4).toList()),
      if (personalized) _BecauseYouPlayed(history: library.history),
      _YourPlaylists(playlists: library.playlists),
    ];

    return ListView(
      padding: const EdgeInsets.only(top: pageTopGap, bottom: pageBottomGap),
      children: <Widget>[
        for (int i = 0; i < sections.length; i++) ...<Widget>[
          if (i > 0) const SizedBox(height: 28),
          sections[i],
        ],
      ],
    );
  }
}

/// Saludo (M:L131-137): una línea pequeña según la hora y el título grande,
/// con el avatar redondo a la derecha.
class _Greeting extends ConsumerWidget {
  const _Greeting();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final User? user = ref.watch(sessionControllerProvider).user;
    final String name = user?.displayName ?? '';

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  _kicker(MockClock.now),
                  style: AppTypography.caption.copyWith(
                    fontWeight: FontWeight.w600,
                    letterSpacing: 0.3,
                    height: 1.2,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  AppStrings.homeGreetingTitle(name),
                  style: AppTypography.screenTitle(MeloraShell.mobile),
                ),
              ],
            ),
          ),
          const SizedBox(width: 12),
          GestureDetector(
            onTap: () => context.go(Routes.profile),
            child: Container(
              width: 42,
              height: 42,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                gradient: AppGradients.avatarHome,
              ),
              child: Text(
                name.isEmpty ? '' : name.substring(0, 1).toUpperCase(),
                style: AppTypography.button.copyWith(
                  fontSize: 15,
                  fontWeight: FontWeight.w800,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  /// Saludo según la hora. Se calcula contra el reloj del mock para que la
  /// pantalla sea determinista: a las 9:41 del mock, siempre "Good morning".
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

/// Tarjeta de personalización. Toma el aspecto de la tarjeta de Last.fm del
/// prototipo (M:L661), porque es de eso de lo que habla.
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
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
      child: Container(
        padding: const EdgeInsets.all(20),
        decoration: BoxDecoration(
          gradient: AppGradients.lastFmCard,
          borderRadius: BorderRadius.circular(22),
          border: Border.all(color: const Color(0x14FFFFFF)),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            Text(
              title,
              style: AppTypography.sheetTitle.copyWith(
                fontSize: 20,
                height: 1.25,
                letterSpacing: -0.6,
              ),
            ),
            const SizedBox(height: 13),
            Text(
              message,
              style: AppTypography.body.copyWith(
                color: AppColors.textSecondary,
              ),
            ),
            if (showConnect) ...<Widget>[
              const SizedBox(height: 17),
              PrimaryButton(
                label: AppStrings.homeLinkLastFmButton,
                size: ButtonSize.medium,
                cyan: true,
                shell: MeloraShell.mobile,
                onPressed: () =>
                    context.go(Routes.settingsLinkedAccountsLastFm),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Bloque con título y carril horizontal.
class _RailSection extends StatelessWidget {
  const _RailSection({
    required this.header,
    required this.children,
    this.gap = 12,
  });

  final Widget header;
  final List<Widget> children;
  final double gap;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
          child: header,
        ),
        const SizedBox(height: 13),
        Rail(gap: gap, children: children),
      ],
    );
  }
}

/// "Recently played" (M:L139-155): un álbum por cada pista escuchada hace
/// poco, sin repetir.
class _RecentlyPlayed extends ConsumerWidget {
  const _RecentlyPlayed({required this.history});

  final List<HistoryEntry> history;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final List<Album> albums = <Album>[];
    for (final HistoryEntry entry in history) {
      final String? albumId = catalog.trackById(entry.trackId)?.albumId;
      final Album? album = albumId == null ? null : catalog.albumById(albumId);
      if (album != null && !albums.contains(album)) {
        albums.add(album);
      }
    }
    if (albums.isEmpty) {
      return const SizedBox.shrink();
    }

    return _RailSection(
      header: const SectionHeader(title: AppStrings.homeRecentlyPlayed),
      children: <Widget>[
        for (final Album album in albums)
          AlbumCard(
            title: album.title,
            subtitle: album.artistName,
            artwork: catalog.artworkOf(album.artworkId),
            size: 132,
            initialsFontSize: 30,
            onTap: () => context.go(Routes.album(album.id)),
          ),
      ],
    );
  }
}

/// "Made for you" (M:L157-172).
class _MadeForYou extends StatelessWidget {
  const _MadeForYou({required this.mixes, required this.attribution});

  final List<Mix> mixes;
  final String? attribution;

  @override
  Widget build(BuildContext context) {
    return _RailSection(
      header: const SectionHeader(
        title: AppStrings.homeMadeForYou,
        isPrivateToUser: true,
      ),
      gap: 13,
      children: <Widget>[
        for (final Mix mix in mixes)
          MixCard(
            badge: AppStrings.mixBadge(mix.strategy.name),
            title: mix.name,
            subtitle: mix.description,
            gradientKey: mock_catalog.coverGradientForList(mix.id),
            attribution: attribution,
            onTap: () => context.go(Routes.mix(mix.id)),
          ),
      ],
    );
  }
}

/// "Quick picks" (M:L174-179): una lista vertical de filas de pista, no un
/// carrusel.
class _QuickPicks extends ConsumerWidget {
  const _QuickPicks({required this.trackIds});

  final List<String> trackIds;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final List<TrackListItem> items = _buildItems(ref, trackIds);
    if (items.isEmpty) {
      return const SizedBox.shrink();
    }
    final String? nowPlaying = ref
        .watch(playbackControllerProvider)
        .currentTrackId;

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const SectionHeader(
            title: AppStrings.homeQuickPicks,
            isPrivateToUser: true,
          ),
          const SizedBox(height: 10),
          for (final TrackListItem item in items)
            TrackRow(
              item: item,
              isNowPlaying: item.track.id == nowPlaying,
              onTap: () =>
                  handleTrackAction(context, ref, item, TrackAction.play),
              onAction: (TrackAction action) =>
                  handleTrackAction(context, ref, item, action),
              onLongPress: () => showTrackActionSheet(context, ref, item),
            ),
        ],
      ),
    );
  }
}

/// "Because you played…" (M:L181-201): álbumes de artistas parecidos al que
/// más suena, con el aro rosa y la insignia "New". Solo aparece con la
/// personalización lista.
class _BecauseYouPlayed extends ConsumerWidget {
  const _BecauseYouPlayed({required this.history});

  final List<HistoryEntry> history;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    if (history.isEmpty) {
      return const SizedBox.shrink();
    }
    // El id del álbum puede no estar en el catálogo (un artista similar del
    // mock que apunta a algo que no existe), así que se resuelve el objeto y
    // se descarta si falta, en vez de forzarlo con `!` dentro del `build`.
    Album? firstAlbumOf(String artistId) {
      final List<String> albumIds =
          catalog.artistById(artistId)?.albumIds ?? const <String>[];
      return albumIds.isEmpty ? null : catalog.albumById(albumIds.first);
    }

    final Track? seed = catalog.trackById(history.first.trackId);
    final Artist? artist = seed == null
        ? null
        : catalog.artistById(seed.artistId);
    if (artist == null) {
      return const SizedBox.shrink();
    }
    final List<Album> albums = <Album>[
      for (final String similarId in artist.similarArtistIds)
        ?firstAlbumOf(similarId),
    ].take(3).toList();
    if (albums.isEmpty) {
      return const SizedBox.shrink();
    }

    return _RailSection(
      header: Row(
        children: <Widget>[
          Flexible(
            child: Text(
              AppStrings.homeBecauseYouPlayed(artist.name),
              style: AppTypography.sectionTitle,
            ),
          ),
          const SizedBox(width: 9),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
            decoration: BoxDecoration(
              gradient: AppGradients.newBadge,
              borderRadius: BorderRadius.circular(99),
            ),
            child: Text(
              AppStrings.homeNewBadge.toUpperCase(),
              style: AppTypography.badge.copyWith(fontSize: 9.5),
            ),
          ),
        ],
      ),
      children: <Widget>[
        for (final Album album in albums)
          AlbumCard(
            title: album.title,
            subtitle: album.artistName,
            artwork: catalog.artworkOf(album.artworkId),
            size: 126,
            initialsFontSize: 28,
            ring: true,
            onTap: () => context.go(Routes.album(album.id)),
          ),
      ],
    );
  }
}

/// "Your playlists" (M:L203-216): tarjetas de 150 px con el nombre dentro.
class _YourPlaylists extends StatelessWidget {
  const _YourPlaylists({required this.playlists});

  final List<Playlist> playlists;

  @override
  Widget build(BuildContext context) {
    if (playlists.isEmpty) {
      return const SizedBox.shrink();
    }
    return _RailSection(
      header: const SectionHeader(title: AppStrings.homeYourPlaylists),
      children: <Widget>[
        for (final Playlist playlist in playlists)
          PlaylistCard(
            title: playlist.name,
            subtitle: AppStrings.playlistTrackCountLabel(
              playlist.trackIds.length,
            ),
            gradientKey: mock_catalog.coverGradientForList(playlist.id),
            onTap: () => context.go(Routes.playlist(playlist.id)),
          ),
      ],
    );
  }
}

/// Filas de pista con el contexto del usuario ya aplicado.
List<TrackListItem> _buildItems(WidgetRef ref, List<String> trackIds) {
  final SessionState session = ref.watch(sessionControllerProvider);
  final LibraryState library = ref.watch(libraryControllerProvider);
  final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
  ref.watch(catalogControllerProvider);
  return ref
      .read(catalogControllerProvider.notifier)
      .buildTrackListItems(
        trackIds: trackIds,
        viewerUserId: session.user?.id ?? '',
        viewerPermissions: session.permissions.isEmpty
            ? rolePermissions[Role.listener]!
            : session.permissions,
        likedTrackIds: library.likedTrackIds,
        nowPlayingTrackId: playback.currentTrackId,
        nowPlayingState: playback.playbackState,
      );
}
