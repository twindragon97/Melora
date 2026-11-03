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
/// - **Listo**: la Home del diseño, pero hoy sin mixes ni recomendaciones: el
///   servidor aún no los genera.
///
/// Los mixes salen de `mixesProvider` (M23b C2), en el orden del servidor; las
/// recomendaciones de `recommendationsProvider`, que aún viene vacío.
/// Esta pantalla no vuelve a decidir si hay personalización.
library;

import 'package:flutter/foundation.dart' show ValueListenable;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/lastfm.dart';
import '../../data/api/mixes_repository.dart' show MixSummary;
import '../../data/api/playlists_repository.dart' show PlaylistSummary;
import '../../data/system_browser.dart';
import '../../state/mixes_providers.dart';
import '../../state/playlists_controller.dart';
import '../../domain/recent_context.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import 'recent_context_route.dart';
import '../../mock/mock_clock.dart';
import '../../state/catalog_controller.dart';
import '../../state/lastfm_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/recently_played_controller.dart';
import '../../state/session_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../domain/server_artwork.dart';
import '../../ui/album_card.dart';
import '../../ui/button_size.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/loading_state.dart';
import '../../ui/mix_card.dart';
import '../../ui/playlist_card.dart';
import '../../ui/primary_button.dart';
import '../../ui/private_session_lock.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../common/page_layout.dart';
import '../detail/detail_scaffold.dart';

/// Cuántas playlists enseña el carril de Home (las más recientes primero).
const int _homePlaylistLimit = 10;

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

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LastFmStatus lastFm = ref.watch(lastFmControllerProvider);
    // Orden del servidor. Un fallo sin datos previos es «sin mixes»: Home
    // sigue con lo demás y `_MadeForYou` lo reintenta al reabrir.
    final List<MixSummary> mixes =
        ref.watch(mixesProvider).value ?? const <MixSummary>[];
    final List<String> recommendations = ref.watch(recommendationsProvider);
    final bool personalized = mixes.isNotEmpty || recommendations.isNotEmpty;

    final List<Widget> sections = <Widget>[
      const _Greeting(),
      // `unknown` es «aún no leído»: ni «vincular» ni «calentando».
      ...switch (lastFm.linkState) {
        LastFmLinkState.unknown => const <Widget>[],
        LastFmLinkState.linked =>
          personalized
              ? const <Widget>[]
              : const <Widget>[
                  _PersonalizationCard(
                    title: AppStrings.homeWarmingTitle,
                    message: AppStrings.homeLastFmWarmingUp,
                    showConnect: false,
                  ),
                ],
        _ => const <Widget>[
          _PersonalizationCard(
            title: AppStrings.homePersonalizeTitle,
            message: AppStrings.homeLinkLastFmPrompt,
            showConnect: true,
          ),
        ],
      },
      const _RecentlyPlayed(),
      _MadeForYou(mixes: mixes),
      if (recommendations.isNotEmpty)
        _QuickPicks(trackIds: recommendations.take(4).toList()),
      _YourPlaylists(
        playlists: ref
            .watch(playlistsControllerProvider)
            .playlists
            .take(_homePlaylistLimit)
            .toList(),
      ),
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
            child: PrivateSessionLock(
              size: 16,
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

/// "Recently played" (M:L139-155): los álbumes y artistas escuchados hace
/// poco, desde `GET /me/recently-played`. Sin nada que mostrar no se pinta.
/// Se pide de nuevo cada vez que Home se monta.
class _RecentlyPlayed extends ConsumerStatefulWidget {
  const _RecentlyPlayed();

  @override
  ConsumerState<_RecentlyPlayed> createState() => _RecentlyPlayedState();
}

class _RecentlyPlayedState extends ConsumerState<_RecentlyPlayed> {
  /// La rama Home sigue montada mientras se ve otra pestaña (`indexedStack`),
  /// así que `initState` no basta: lo escuchado en otro dispositivo llegaría
  /// sólo tras reiniciar. El navegador desactiva el `TickerMode` de lo que no
  /// se ve, y su paso a activo es «Home vuelve a ser visible».
  ValueListenable<TickerModeData>? _isVisible;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final ValueListenable<TickerModeData> next = TickerMode.getValuesNotifier(
      context,
    );
    if (next != _isVisible) {
      _isVisible?.removeListener(_refreshWhenVisible);
      _isVisible = next..addListener(_refreshWhenVisible);
    }
  }

  @override
  void dispose() {
    _isVisible?.removeListener(_refreshWhenVisible);
    super.dispose();
  }

  void _refreshWhenVisible() {
    if (_isVisible!.value.enabled) {
      _refresh();
    }
  }

  void _refresh() {
    Future<void>.microtask(
      () => ref.read(recentlyPlayedControllerProvider.notifier).refresh(),
    );
  }

  @override
  Widget build(BuildContext context) {
    final List<RecentContext> items = ref
        .watch(recentlyPlayedControllerProvider)
        .items;
    if (items.isEmpty) {
      return const SizedBox.shrink();
    }

    return _RailSection(
      header: const SectionHeader(title: AppStrings.homeRecentlyPlayed),
      children: <Widget>[
        for (final RecentContext item in items)
          if (item.kind == RecentContextKind.playlist)
            PlaylistCard(
              title: item.title,
              subtitle: AppStrings.detailKindPlaylist,
              gradientKey: mock_catalog.coverGradientForList(item.id),
              tiles: <String>[
                for (final ServerArtwork tile in item.artworkTiles)
                  tile.artworkId,
              ],
              size: 132,
              onTap: () => context.go(recentContextRoute(item)),
            )
          else if (item.kind == RecentContextKind.likedSongs)
            AlbumCard(
              title: recentContextTitle(item),
              subtitle: '',
              gradientKey: 'gnr',
              icon: Icons.favorite_rounded,
              size: 132,
              onTap: () => context.go(recentContextRoute(item)),
            )
          else
            AlbumCard(
              title: item.title,
              subtitle: item.kind == RecentContextKind.artist
                  ? AppStrings.detailKindArtist
                  : item.artistName ?? '',
              circle: item.kind == RecentContextKind.artist,
              artworkId: item.artwork?.artworkId,
              size: 132,
              initialsFontSize: 30,
              onTap: () => context.go(recentContextRoute(item)),
            ),
      ],
    );
  }
}

/// "Made for you" (M:L157-172), desde `GET /me/mixes`. Sin mixes no se pinta
/// (la tarjeta de espera es la de personalización de Home).
///
/// Si la primera carga falló, la reintenta cada vez que Home vuelve a ser
/// visible; el estado `error` de un `FutureProvider` no se rehace solo.
class _MadeForYou extends ConsumerStatefulWidget {
  const _MadeForYou({required this.mixes});

  final List<MixSummary> mixes;

  @override
  ConsumerState<_MadeForYou> createState() => _MadeForYouState();
}

class _MadeForYouState extends ConsumerState<_MadeForYou> {
  ValueListenable<TickerModeData>? _isVisible;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final ValueListenable<TickerModeData> next = TickerMode.getValuesNotifier(
      context,
    );
    if (next != _isVisible) {
      _isVisible?.removeListener(_retryWhenVisible);
      _isVisible = next..addListener(_retryWhenVisible);
    }
  }

  @override
  void dispose() {
    _isVisible?.removeListener(_retryWhenVisible);
    super.dispose();
  }

  void _retryWhenVisible() {
    if (!_isVisible!.value.enabled) {
      return;
    }
    // El aviso llega durante la construcción del navegador: invalidar ahí
    // marcaría para reconstruir al `ProviderScope` en plena fase de build.
    Future<void>.microtask(() {
      if (mounted && ref.read(mixesProvider).hasError) {
        ref.invalidate(mixesProvider);
      }
    });
  }

  Future<void> _openLastFm() async {
    final ScaffoldMessengerState messenger = ScaffoldMessenger.of(context);
    final bool isOpened = await ref.read(systemBrowserLauncherProvider)(
      Uri.parse(lastFmUrlPrefix),
    );
    if (!isOpened) {
      messenger
        ..hideCurrentSnackBar()
        ..showSnackBar(
          const SnackBar(content: Text(AppStrings.homeLastFmLinkNotOpened)),
        );
    }
  }

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    final List<MixSummary> mixes = widget.mixes;

    // La aparición se anuncia como cambio de región (D-303) y se desvanece,
    // salvo con «reducir movimiento».
    return Semantics(
      key: const ValueKey<String>('madeForYouRegion'),
      container: true,
      liveRegion: true,
      child: AnimatedSwitcher(
        duration: reduceMotion ? Duration.zero : _mixesAppearDuration,
        child: mixes.isEmpty
            ? const SizedBox.shrink(key: ValueKey<String>('noMixes'))
            : KeyedSubtree(
                key: const ValueKey<String>('mixes'),
                child: _RailSection(
                  header: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      const SectionHeader(
                        title: AppStrings.homeMadeForYou,
                        isPrivateToUser: true,
                      ),
                      const SizedBox(height: 4),
                      Semantics(
                        link: true,
                        child: GestureDetector(
                          onTap: _openLastFm,
                          child: Text(
                            AppStrings.lastFmPoweredBy,
                            style: AppTypography.caption.copyWith(
                              decoration: TextDecoration.underline,
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                  gap: 13,
                  children: <Widget>[
                    for (final MixSummary mix in mixes)
                      MixCard(
                        badge: AppStrings.mixBadge(mix.kind.name),
                        title: AppStrings.mixCardTitle(mix.kind.name, mix.slot),
                        subtitle: mix.artistNames.join(', '),
                        gradientKey: mixCoverGradientKey(mix.kind),
                        tiles: <String>[
                          for (final ServerArtwork tile in mix.artwork)
                            tile.artworkId,
                        ],
                        onTap: () => context.go(Routes.mix(mix.id)),
                      ),
                  ],
                ),
              ),
      ),
    );
  }
}

const Duration _mixesAppearDuration = Duration(milliseconds: 250);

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
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);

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
              isNowPlaying: item.track.id == playback.currentTrackId,
              isPlaying: playback.isPlayingTrackId(item.track.id),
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

/// "Your playlists" (M:L203-216): tarjetas de 150 px con el nombre dentro.
class _YourPlaylists extends StatelessWidget {
  const _YourPlaylists({required this.playlists});

  final List<PlaylistSummary> playlists;

  @override
  Widget build(BuildContext context) {
    if (playlists.isEmpty) {
      return const SizedBox.shrink();
    }
    return _RailSection(
      header: const SectionHeader(title: AppStrings.homeYourPlaylists),
      children: <Widget>[
        for (final PlaylistSummary playlist in playlists)
          PlaylistCard(
            title: playlist.name,
            subtitle: AppStrings.playlistTrackCountLabel(playlist.trackCount),
            gradientKey: mock_catalog.coverGradientForList(playlist.id),
            tiles: <String>[
              for (final ServerArtwork tile in playlist.artworkTiles)
                tile.artworkId,
            ],
            onTap: () => context.go(Routes.playlist(playlist.id)),
          ),
      ],
    );
  }
}

/// Filas de pista con el contexto del usuario ya aplicado.
List<TrackListItem> _buildItems(WidgetRef ref, List<String> trackIds) {
  final SessionState session = ref.watch(sessionControllerProvider);
  final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
  ref.watch(catalogControllerProvider);
  return ref
      .read(catalogControllerProvider.notifier)
      .buildTrackListItems(
        trackIds: trackIds,
        viewerUserId: session.user?.id ?? '',
        viewerPermissions: session.permissions,
        nowPlayingTrackId: playback.currentTrackId,
        nowPlayingState: playback.playbackState,
      );
}
