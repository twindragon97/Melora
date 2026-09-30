/// Catálogo → lista de artistas (M6 §6.1, §7 paso 7): la primera pantalla
/// que pinta datos reales del servidor
/// (`docs/specifications/m6-catalog.md`).
///
/// Entrada **temporal y autorizada** en Biblioteca (D-100, D-03): M7 la
/// sustituye por la búsqueda real y esta pantalla desaparece con ella.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/catalog_result.dart';
import '../../domain/artist.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/artist_card.dart';
import '../../ui/button_size.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/ghost_button.dart';
import '../../ui/loading_state.dart';
import '../../ui/strings/app_strings.dart';
import '../common/desktop_page.dart';
import '../common/desktop_tiles.dart';
import '../common/page_layout.dart';
import '../detail/detail_scaffold.dart' show RoundBackButton;

class CatalogArtistListScreen extends ConsumerStatefulWidget {
  const CatalogArtistListScreen({super.key});

  @override
  ConsumerState<CatalogArtistListScreen> createState() =>
      _CatalogArtistListScreenState();
}

class _CatalogArtistListScreenState
    extends ConsumerState<CatalogArtistListScreen> {
  @override
  void initState() {
    super.initState();
    // Se pide tras el primer frame, no en `build()`: disparar una carga
    // desde dentro de `build` reentraría en el árbol de widgets a medio
    // construir la primera vez que Riverpod notifica el resultado.
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  /// Pide el catálogo **cada vez que se entra**, no solo la primera.
  ///
  /// Antes solo cargaba si el estado era `idle`, y el estado vive en un
  /// provider global que sobrevive a salir de la pantalla: el catálogo se
  /// pedía **una sola vez por arranque de la app**. El owner lo encontró
  /// probando M6-E (2026-09-30): retiró la semilla del servidor, volvió a
  /// entrar y seguía viendo los cuatro artistas; hacía falta cerrar y abrir la
  /// app para ver el estado vacío. No había ninguna forma de ver un catálogo
  /// que había cambiado.
  ///
  /// `loadArtists` no vacía la lista mientras refresca (ver su comentario), así
  /// que entrar y salir no parpadea.
  void _load() =>
      ref.read(serverCatalogControllerProvider.notifier).loadArtists();

  @override
  Widget build(BuildContext context) {
    final ServerCatalogState state = ref.watch(serverCatalogControllerProvider);
    final bool isDesktop = ref.watch(meloraShellProvider) == MeloraShell.desktop;
    final MeloraShell shell = isDesktop ? MeloraShell.desktop : MeloraShell.mobile;

    final Widget body = switch (state.artistListStatus) {
      CatalogListStatus.idle ||
      CatalogListStatus.loading => const _Loading(),
      CatalogListStatus.error => ErrorState(
        icon: Icons.cloud_off,
        title: state.artistListError == CatalogErrorCode.unavailable
            ? AppStrings.catalogServerUnavailable
            : AppStrings.catalogLoadError,
        shell: shell,
        onRetry: () =>
            ref.read(serverCatalogControllerProvider.notifier).loadArtists(),
      ),
      CatalogListStatus.empty => EmptyState(
        icon: Icons.groups_outlined,
        title: AppStrings.catalogArtistsEmptyTitle,
        message: AppStrings.catalogArtistsEmptySub,
        shell: shell,
      ),
      CatalogListStatus.loaded => _ArtistGrid(
        artists: state.artists,
        isDesktop: isDesktop,
        cursor: state.artistListCursor,
        isLoadingMore: state.isLoadingMoreArtists,
      ),
    };

    if (isDesktop) {
      return DesktopPage(
        children: <Widget>[
          // Con `trailing`, el hueco que la propia cabecera de escritorio ya
          // tiene para esto. Envolverla en otro `Row` rompía el layout: su
          // primer hijo es un `Expanded`, que no puede vivir dentro de un
          // ancho sin acotar.
          DesktopPageTitle(
            title: AppStrings.catalogTitle,
            trailing: state.isRefreshingArtists ? const _RefreshingHint() : null,
          ),
          body,
        ],
      );
    }
    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(
            pageSideGap,
            pageTopGap,
            pageSideGap,
            pageBottomGap,
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                children: <Widget>[
                  const RoundBackButton(),
                  const SizedBox(width: 12),
                  Text(
                    AppStrings.catalogTitle,
                    style: AppTypography.screenTitle(MeloraShell.mobile),
                  ),
                  if (state.isRefreshingArtists) ...<Widget>[
                    const SizedBox(width: 12),
                    const _RefreshingHint(),
                  ],
                ],
              ),
              const SizedBox(height: 22),
              Expanded(child: body),
            ],
          ),
        ),
      ),
    );
  }
}

class _Loading extends StatelessWidget {
  const _Loading();

  @override
  Widget build(BuildContext context) =>
      const Padding(padding: EdgeInsets.all(4), child: LoadingState(lineCount: 6));
}

class _ArtistGrid extends StatelessWidget {
  const _ArtistGrid({
    required this.artists,
    required this.isDesktop,
    required this.cursor,
    required this.isLoadingMore,
  });

  final List<Artist> artists;
  final bool isDesktop;
  final String? cursor;
  final bool isLoadingMore;

  @override
  Widget build(BuildContext context) {
    final Widget grid = isDesktop
        ? DesktopGrid(
            minTileWidth: 108,
            gap: 18,
            children: <Widget>[
              for (final Artist artist in artists)
                DesktopArtistTile(
                  name: artist.name,
                  artworkId: artist.artworkId,
                  onTap: () => context.go(Routes.catalogArtist(artist.id)),
                ),
            ],
          )
        : GridView.count(
            crossAxisCount: 3,
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            mainAxisSpacing: 16,
            crossAxisSpacing: 14,
            childAspectRatio: 0.74,
            children: <Widget>[
              for (final Artist artist in artists)
                ArtistCard(
                  name: artist.name,
                  diameter: null,
                  onTap: () => context.push(Routes.catalogArtist(artist.id)),
                ),
            ],
          );

    if (cursor == null) {
      return grid;
    }
    return Consumer(
      builder: (BuildContext context, WidgetRef ref, _) {
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            grid,
            const SizedBox(height: 16),
            Center(
              child: GhostButton(
                label: AppStrings.catalogLoadMore,
                size: ButtonSize.medium,
                shell: isDesktop ? MeloraShell.desktop : MeloraShell.mobile,
                onPressed: isLoadingMore
                    ? null
                    : () => ref
                        .read(serverCatalogControllerProvider.notifier)
                        .loadMoreArtists(),
              ),
            ),
          ],
        );
      },
    );
  }
}


/// "Comprobando..." mientras se refresca con artistas ya en pantalla.
///
/// Mantener el contenido anterior evita el parpadeo, pero sin este aviso lo
/// presenta como confirmado: con la API parada, el owner vio los cuatro
/// artistas un par de segundos y luego el error (2026-09-30), y preguntó -- con
/// razón -- si eso debía funcionar así. Con el aviso, lo que se ve es "esto es
/// lo que tenía, lo estoy comprobando", que es la verdad.
class _RefreshingHint extends StatelessWidget {
  const _RefreshingHint();

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        const SizedBox(
          width: 13,
          height: 13,
          child: CircularProgressIndicator(
            strokeWidth: 2,
            color: AppColors.textSecondary,
          ),
        ),
        const SizedBox(width: 8),
        Text(
          AppStrings.catalogRefreshing,
          style: AppTypography.chip.copyWith(
            fontSize: 12,
            color: AppColors.textSecondary,
          ),
        ),
      ],
    );
  }
}
