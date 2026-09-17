/// Pantalla Home del móvil (`m0-client-architecture.md` §9.1 #4, bloque B6b).
///
/// Es la pantalla con más riesgo de "rellenar por rellenar", así que las reglas
/// de personalización son explícitas y tienen test propio:
///
/// - **Sin Last.fm vinculado** (`D-14`): no hay mixes ni recomendaciones. En su
///   lugar se explica qué funciones se habilitan al vincular y se ofrece el
///   botón que lleva a Ajustes → Linked accounts → Last.fm. **Melora no genera
///   recomendaciones solo con señales locales.**
/// - **Personalization warming up** (`D-49`): la cuenta está vinculada pero las
///   señales son insuficientes. Se dice claramente, y se muestra contenido que
///   **no se presenta como personalizado**: reproducido recientemente y
///   biblioteca. **Prohibido fabricar un `Daily Mix` de relleno.**
/// - **Vinculado y listo**: mixes y recomendaciones reales, con la atribución
///   de Last.fm donde se muestran (`D-50`).
///
/// Los mixes y las recomendaciones salen de `personalizedMixesProvider` y
/// `recommendationsProvider`, que ya devuelven vacío en los dos primeros casos.
/// Esta pantalla **no vuelve a decidir** si hay personalización disponible.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/lastfm.dart';
import '../../domain/library.dart';
import '../../domain/mix.dart';
import '../../domain/playlist.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/catalog_controller.dart';
import '../../state/lastfm_controller.dart';
import '../../state/library_controller.dart';
import '../../state/session_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/loading_state.dart';
import '../../ui/mix_card.dart';
import '../../ui/playlist_card.dart';
import '../../ui/primary_button.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';

class HomeScreen extends ConsumerWidget {
  const HomeScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SectionLoadState loadState = ref
        .watch(uiFlagsControllerProvider)
        .homeState;

    return Scaffold(
      body: SafeArea(
        child: switch (loadState) {
          SectionLoadState.loading => const Padding(
            padding: EdgeInsets.all(AppSpacing.lg),
            child: LoadingState(lineCount: 8),
          ),
          SectionLoadState.error => Center(
            child: ErrorState(
              icon: Icons.cloud_off,
              title: AppStrings.homeLoadError,
              shell: MeloraShell.mobile,
              onRetry: () {},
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
    final List<Mix> mixes = ref.watch(personalizedMixesProvider);
    final List<String> recommendations = ref.watch(recommendationsProvider);
    final LibraryState library = ref.watch(libraryControllerProvider);

    return ListView(
      padding: const EdgeInsets.fromLTRB(
        AppSpacing.lg,
        AppSpacing.lg,
        AppSpacing.lg,
        AppSpacing.xxxl,
      ),
      children: <Widget>[
        const _HomeGreeting(),
        const SizedBox(height: AppSpacing.xl),

        // El aviso de personalización solo aparece cuando hace falta, y su
        // texto distingue "no vinculado" de "vinculado pero sin datos
        // suficientes": son situaciones distintas y la acción también lo es.
        if (lastFm.linkState != LastFmLinkState.linked)
          const _PersonalizationNotice(
            message: AppStrings.homeLinkLastFmPrompt,
            showLinkButton: true,
          )
        else if (lastFm.readiness != PersonalizationReadiness.ready)
          const _PersonalizationNotice(
            message: AppStrings.homeLastFmWarmingUp,
            showLinkButton: false,
          ),

        _RecentlyPlayedSection(library: library),

        // `mixes` y `recommendations` ya vienen vacíos si no hay
        // personalización disponible, así que estas secciones simplemente no
        // se pintan. No hay ninguna rama que fabrique contenido de relleno.
        if (mixes.isNotEmpty)
          _MadeForYouSection(mixes: mixes, attribution: lastFm.attributionText),
        if (recommendations.isNotEmpty)
          _QuickPicksSection(trackIds: recommendations),

        if (mixes.isEmpty && recommendations.isEmpty)
          _FromYourLibrarySection(library: library),

        _YourPlaylistsSection(playlists: library.playlists),
      ],
    );
  }
}

class _HomeGreeting extends ConsumerWidget {
  const _HomeGreeting();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final String displayName = session.user?.displayName ?? '';

    return Row(
      children: <Widget>[
        Expanded(
          child: Text(
            displayName.isEmpty
                ? AppStrings.homeGreetingMorning
                : '${AppStrings.homeGreetingMorning}, $displayName',
            style: AppTypography.screenTitle(MeloraShell.mobile),
          ),
        ),
        GestureDetector(
          onTap: () => context.go(Routes.profile),
          child: ArtworkImage(
            artworkId: session.user?.avatarArtworkId,
            fallbackSeed: session.user?.id ?? 'user',
            fallbackText: displayName.isEmpty ? 'M' : displayName,
            size: AppSpacing.xxxl,
            radius: BorderRadius.circular(AppSpacing.radiusPill),
          ),
        ),
      ],
    );
  }
}

/// Aviso de personalización. Sirve para los dos casos en que Melora **no**
/// tiene recomendaciones que dar, con la diferencia de que solo el primero
/// ofrece una acción: si la cuenta ya está vinculada, no hay nada que pulsar,
/// solo que esperar.
class _PersonalizationNotice extends StatelessWidget {
  const _PersonalizationNotice({
    required this.message,
    required this.showLinkButton,
  });

  final String message;
  final bool showLinkButton;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: AppSpacing.xl),
      padding: const EdgeInsets.all(AppSpacing.lg),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(AppSpacing.radiusCardMobileSmall),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(message, style: AppTypography.body),
          if (showLinkButton) ...<Widget>[
            const SizedBox(height: AppSpacing.lg),
            PrimaryButton(
              label: AppStrings.homeLinkLastFmButton,
              shell: MeloraShell.mobile,
              onPressed: () =>
                  context.go(Routes.settingsLinkedAccountsLastFm),
            ),
          ],
        ],
      ),
    );
  }
}

class _RecentlyPlayedSection extends ConsumerWidget {
  const _RecentlyPlayedSection({required this.library});

  final LibraryState library;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final List<String> albumIds = <String>[];
    for (final HistoryEntry entry in library.history) {
      final String? albumId = catalog.trackById(entry.trackId)?.albumId;
      if (albumId != null && !albumIds.contains(albumId)) {
        albumIds.add(albumId);
      }
    }
    if (albumIds.isEmpty) {
      return const SizedBox.shrink();
    }

    return _HorizontalSection(
      title: AppStrings.homeRecentlyPlayed,
      height: AppSpacing.albumCardSizeMobileDefault + AppSpacing.xxl,
      itemCount: albumIds.length,
      itemBuilder: (BuildContext context, int index) {
        final Album? album = catalog.albumById(albumIds[index]);
        if (album == null) {
          return const SizedBox.shrink();
        }
        return AlbumCard(
          title: album.title,
          artistName: album.artistName,
          artworkId: album.artworkId,
          onTap: () => context.go(Routes.album(album.id)),
        );
      },
    );
  }
}

class _MadeForYouSection extends StatelessWidget {
  const _MadeForYouSection({required this.mixes, required this.attribution});

  final List<Mix> mixes;
  final String? attribution;

  @override
  Widget build(BuildContext context) {
    return _HorizontalSection(
      title: AppStrings.homeMadeForYou,
      isPrivateToUser: true,
      height: AppSpacing.mixCardHeightMobile + AppSpacing.xl,
      itemCount: mixes.length,
      itemBuilder: (BuildContext context, int index) {
        final Mix mix = mixes[index];
        return MixCard(
          title: mix.name,
          coverArtworkIds: _coverIdsFor(mix.trackIds),
          attribution: attribution,
          onTap: () => context.go(Routes.mix(mix.id)),
        );
      },
    );
  }
}

class _QuickPicksSection extends ConsumerWidget {
  const _QuickPicksSection({required this.trackIds});

  final List<String> trackIds;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final List<String> albumIds = <String>[];
    for (final String trackId in trackIds) {
      final String? albumId = catalog.trackById(trackId)?.albumId;
      if (albumId != null && !albumIds.contains(albumId)) {
        albumIds.add(albumId);
      }
    }
    if (albumIds.isEmpty) {
      return const SizedBox.shrink();
    }

    return _HorizontalSection(
      title: AppStrings.homeQuickPicks,
      isPrivateToUser: true,
      height: AppSpacing.albumCardSizeMobileDefault + AppSpacing.xxl,
      itemCount: albumIds.length,
      itemBuilder: (BuildContext context, int index) {
        final Album? album = catalog.albumById(albumIds[index]);
        if (album == null) {
          return const SizedBox.shrink();
        }
        return AlbumCard(
          title: album.title,
          artistName: album.artistName,
          artworkId: album.artworkId,
          onTap: () => context.go(Routes.album(album.id)),
        );
      },
    );
  }
}

/// Contenido para cuando **no** hay personalización disponible.
///
/// `D-49` permite enseñar biblioteca reciente y álbumes guardados mientras la
/// personalización calienta, con una condición: **no presentarlo como
/// personalizado**. Por eso el encabezado dice "From your library" y no lleva
/// la etiqueta "Only yours" de las secciones generadas.
class _FromYourLibrarySection extends ConsumerWidget {
  const _FromYourLibrarySection({required this.library});

  final LibraryState library;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final List<String> albumIds = library.savedAlbumIds.toList();
    if (albumIds.isEmpty) {
      return const SizedBox.shrink();
    }

    return _HorizontalSection(
      title: AppStrings.homeFromYourLibrary,
      height: AppSpacing.albumCardSizeMobileDefault + AppSpacing.xxl,
      itemCount: albumIds.length,
      itemBuilder: (BuildContext context, int index) {
        final Album? album = catalog.albumById(albumIds[index]);
        if (album == null) {
          return const SizedBox.shrink();
        }
        return AlbumCard(
          title: album.title,
          artistName: album.artistName,
          artworkId: album.artworkId,
          onTap: () => context.go(Routes.album(album.id)),
        );
      },
    );
  }
}

class _YourPlaylistsSection extends StatelessWidget {
  const _YourPlaylistsSection({required this.playlists});

  final List<Playlist> playlists;

  @override
  Widget build(BuildContext context) {
    if (playlists.isEmpty) {
      return const SizedBox.shrink();
    }
    return _HorizontalSection(
      title: AppStrings.homeYourPlaylists,
      isPrivateToUser: true,
      height: AppSpacing.albumCardSizeMobileDefault + AppSpacing.xxl,
      itemCount: playlists.length,
      itemBuilder: (BuildContext context, int index) {
        final Playlist playlist = playlists[index];
        return PlaylistCard(
          title: playlist.name,
          subtitle: AppStrings.playlistTrackCountLabel(playlist.trackIds.length),
          coverArtworkIds: _coverIdsFor(playlist.trackIds),
          onTap: () => context.go(Routes.playlist(playlist.id)),
        );
      },
    );
  }
}

/// Carrusel horizontal con encabezado. Todas las secciones de Home comparten
/// esta estructura; cambia solo lo que se pinta dentro.
class _HorizontalSection extends StatelessWidget {
  const _HorizontalSection({
    required this.title,
    required this.height,
    required this.itemCount,
    required this.itemBuilder,
    this.isPrivateToUser = false,
  });

  final String title;
  final double height;
  final int itemCount;
  final IndexedWidgetBuilder itemBuilder;
  final bool isPrivateToUser;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        SectionHeader(title: title, isPrivateToUser: isPrivateToUser),
        const SizedBox(height: AppSpacing.md),
        SizedBox(
          height: height,
          child: ListView.separated(
            scrollDirection: Axis.horizontal,
            itemCount: itemCount,
            separatorBuilder: (_, _) => const SizedBox(width: AppSpacing.md),
            itemBuilder: itemBuilder,
          ),
        ),
        const SizedBox(height: AppSpacing.xl),
      ],
    );
  }
}

/// Las cuatro primeras carátulas distintas de una lista de pistas, que es lo
/// que necesita el mosaico de portada de playlists y mixes (`D-41`).
List<String> _coverIdsFor(List<String> trackIds) {
  final List<String> covers = <String>[];
  for (final String trackId in trackIds) {
    if (covers.length == 4) {
      break;
    }
    final String? artworkId = mock_catalog.artworkIdOfTrack(trackId);
    if (artworkId != null && !covers.contains(artworkId)) {
      covers.add(artworkId);
    }
  }
  return covers;
}
