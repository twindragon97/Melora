/// Home del móvil, copiada del prototipo.
///
/// Anatomía: saludo en dos líneas con el avatar; "Recently played" en carrusel
/// de 132 px; "Made for you" con tarjetas de mix; "Quick picks" como lista de
/// filas; "Because you played…" con su insignia "New"; y "Your playlists".
///
/// Reglas de personalización, que mandan sobre el prototipo (el prototipo
/// enseña mixes aunque Last.fm no esté conectado):
/// - **Sin Last.fm**: no hay mixes, ni Quick picks, ni "Because you
///   played". Una tarjeta explica qué se habilita y ofrece conectar Last.fm.
/// - **Calentando**: vinculado pero sin datos suficientes. Se dice, y
///   **no se fabrica ningún mix de relleno**.
/// - **Listo**: la Home del diseño, con los mixes y las recomendaciones del
///   servidor.
///
/// Los mixes salen de `mixesProvider`, en el orden del servidor; los
/// Quick picks de `homeRecommendationsProvider`. «Calentando» es no tener
/// ningún mix publicado. Esta pantalla no vuelve a decidir si hay personalización.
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
import '../../data/api/catalog_responses.dart' show AlbumSummaryResponse;
import '../../data/api/mixes_repository.dart'
    show BecauseYouPlayed, MixSummary;
import '../../data/api/playlists_repository.dart' show PlaylistSummary;
import 'because_you_played_region.dart';
import 'made_for_you_region.dart';
import 'mix_families.dart';
import 'quick_picks_region.dart';
import '../../state/mixes_providers.dart';
import '../../state/playlists_controller.dart';
import '../../domain/recent_context.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import 'recent_context_route.dart';
import '../../mock/mock_clock.dart';
import '../../state/lastfm_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/recently_played_controller.dart';
import '../../state/recommendation_providers_provider.dart';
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
import '../../ui/user_avatar.dart';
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
    final AsyncValue<List<MixSummary>> mixesState = ref.watch(mixesProvider);
    // Una sola lista filtrada para la tarjeta y para la región: si decidieran
    // con listas distintas, solo radios on_demand dejarían Home sin nada.
    final List<MixSummary> mixes = homeMixes(
      mixesState.value ?? const <MixSummary>[],
    );
    // Mientras la primera carga no ha vuelto no se sabe si hay mixes: decir
    // «calentando» sería afirmar algo que aún no se ha medido.
    final bool isLoadingMixes = mixesState.isLoading && !mixesState.hasValue;

    final List<Widget> sections = <Widget>[
      const _Greeting(),
      // `unknown` es «aún no leído»: ni «vincular» ni «calentando».
      ...switch (lastFm.linkState) {
        LastFmLinkState.unknown => const <Widget>[],
        LastFmLinkState.linked =>
          // «Calentando» es no tener todavía ningún mix publicado.
          (mixes.isNotEmpty || isLoadingMixes)
              ? const <Widget>[]
              : <Widget>[
                  // Sin Pro en la clave del servidor y sin otro servicio
                  // trabajando no es «calentando»: no es cuestión de escuchar
                  // más.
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
      const _RecentlyPlayed(),
      _MadeForYou(mixes: mixes),
      const _QuickPicks(),
      const _BecauseYouPlayed(),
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

/// Saludo: una línea pequeña según la hora y el título grande,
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
              child: CurrentUserAvatar(
                name: name,
                size: 42,
                gradient: AppGradients.avatarHome,
                initialStyle: AppTypography.button.copyWith(
                  color: AppColors.onAccent,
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
/// prototipo, porque es de eso de lo que habla.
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
          border: Border.all(color: AppColors.veil(0x14)),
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

/// "Recently played": los álbumes y artistas escuchados hace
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
      header: SectionHeader(title: AppStrings.homeRecentlyPlayed),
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

/// Las filas de mixes ("Made for you", y las familias nuevas),
/// desde `GET /me/mixes`. Todas viven dentro de la misma [MadeForYouRegion]
/// (región anunciada, reintento, enlace), así que su aparición se anuncia igual
/// y la atribución de Last.fm sale una vez, en la primera fila que se pinte.
class _MadeForYou extends ConsumerWidget {
  const _MadeForYou({required this.mixes});

  final List<MixSummary> mixes;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool showsAttribution = ref.watch(showsLastFmMixAttributionProvider);
    return MadeForYouRegion(
      mixes: mixes,
      builder:
          (
            BuildContext context,
            List<MixSummary> mixes,
            VoidCallback openLastFm,
          ) {
            // Orden fijo y filas vacías ocultas: ni hueco ni encabezado.
            final List<Widget> rows = <Widget>[];
            for (final MixFamilyRow family in homeMixFamilyRows(mixes)) {
              if (rows.isNotEmpty) {
                rows.add(const SizedBox(height: 28));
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
            return Column(children: rows);
          },
    );
  }
}

/// Una fila de mixes (carrusel). Solo la primera lleva la atribución de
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
    return _RailSection(
      header: openLastFm == null
          ? SectionHeader(title: title, isPrivateToUser: true)
          : Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                SectionHeader(title: title, isPrivateToUser: true),
                const SizedBox(height: 4),
                LastFmAttributionLink(onTap: openLastFm),
              ],
            ),
      gap: 13,
      children: <Widget>[
        for (final MixSummary mix in mixes) _MixCardFor(mix: mix),
      ],
    );
  }
}

class _MixCardFor extends StatelessWidget {
  const _MixCardFor({required this.mix});

  final MixSummary mix;

  @override
  Widget build(BuildContext context) {
    return MixCard(
      badge: AppStrings.mixBadge(mix.kind),
      title: mixDisplayTitle(mix),
      subtitle: mix.artistNames.join(', '),
      gradientKey: mixCoverGradientKey(mix.kind),
      tiles: <String>[
        for (final ServerArtwork tile in mix.artwork) tile.artworkId,
      ],
      onTap: () => context.go(Routes.mix(mix.id)),
    );
  }
}

/// "Quick picks", desde `GET /me/recommendations/home`: una lista
/// vertical de cuatro filas de pista, no un carrusel. Son las mismas filas que
/// pintan la búsqueda y las playlists. El comportamiento común está en
/// [QuickPicksRegion].
class _QuickPicks extends ConsumerWidget {
  const _QuickPicks();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);

    return QuickPicksRegion(
      count: 4,
      builder: (BuildContext context, List<TrackListItem> items) => Padding(
        padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            SectionHeader(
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
      ),
    );
  }
}

/// "Because you played X", desde `GET /me/recommendations/home`:
/// tarjetas de 126 px con aro rosa y la animación `rise`. La insignia "New"
/// sólo sale con `is_new` (el prototipo la deja siempre). El comportamiento
/// común está en [BecauseYouPlayedRegion].
class _BecauseYouPlayed extends StatelessWidget {
  const _BecauseYouPlayed();

  @override
  Widget build(BuildContext context) {
    return BecauseYouPlayedRegion(
      builder: (BuildContext context, BecauseYouPlayed section) => RiseIn(
        child: _RailSection(
          header: Row(
            children: <Widget>[
              Flexible(
                child: Text(
                  AppStrings.homeBecauseYouPlayed(section.seedArtistName),
                  style: AppTypography.sectionTitle,
                ),
              ),
              if (section.isNew) ...<Widget>[
                const SizedBox(width: 9),
                const NewBadge(key: ValueKey<String>('newBadge')),
              ],
            ],
          ),
          children: <Widget>[
            for (final AlbumSummaryResponse album in section.albums)
              AlbumCard(
                title: album.title,
                subtitle: albumYearSubtitle(album.releaseDate),
                artworkId: album.artwork?.artworkId,
                size: 126,
                initialsFontSize: 28,
                ring: true,
                onTap: () => context.push(Routes.albumPage(album.id)),
              ),
          ],
        ),
      ),
    );
  }
}

/// "Your playlists": tarjetas de 150 px con el nombre dentro.
class _YourPlaylists extends StatelessWidget {
  const _YourPlaylists({required this.playlists});

  final List<PlaylistSummary> playlists;

  @override
  Widget build(BuildContext context) {
    if (playlists.isEmpty) {
      return const SizedBox.shrink();
    }
    return _RailSection(
      header: SectionHeader(title: AppStrings.homeYourPlaylists),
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
