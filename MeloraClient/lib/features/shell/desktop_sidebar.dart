/// Sidebar del shell de escritorio (D:L62-108): navegación principal,
/// playlists del usuario y tarjeta de estado del servidor.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/playlists_repository.dart' show PlaylistSummary;
import '../../domain/user.dart' show Permission;
import '../../state/playlists_controller.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/session_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/hoverable.dart';
import '../../ui/playlist_cover.dart';
import '../../ui/accessible_label.dart';
import '../../ui/nav_icon.dart';
import '../../ui/strings/app_strings.dart';
import '../onboarding/onboarding_widgets.dart' show meloraLogoAsset;
import '../profile/profile_screen.dart' show serverHost;
import 'desktop_shell.dart' show activeDesktopDownloadsCount;

/// Entradas del sidebar y la ruta raíz que las marca como activas.
/// Getter y no `const`: la etiqueta depende del idioma activo en cada lectura.
List<(NavGlyph, String, String)> get _sidebarEntries =>
    <(NavGlyph, String, String)>[
      (NavGlyph.home, AppStrings.navHome, Routes.home),
      (NavGlyph.search, AppStrings.navSearch, Routes.search),
      (NavGlyph.downloads, AppStrings.navDownloads, Routes.downloads),
      (NavGlyph.library, AppStrings.navLibrary, Routes.library),
      (NavGlyph.settings, AppStrings.navSettings, Routes.settings),
    ];

/// Entrada de la sección «Administration»: se muestra solo con su permiso.
class _AdminEntry {
  const _AdminEntry(this.permissions, this.label, this.route, this.roots);

  /// Basta con uno de ellos.
  final Set<Permission> permissions;
  final String label;
  final String route;

  /// Rutas raíz que la marcan como activa.
  final List<String> roots;
}

/// Orden de la maqueta (m24c-desktop, m24b-desktop D02): usuarios, cola,
/// auditoría, servidor. Getter y no variable global: una global congelaría los
/// rótulos en el idioma de la primera lectura.
List<_AdminEntry> get _adminEntries => <_AdminEntry>[
  _AdminEntry(
    <Permission>{Permission.usersRead},
    AppStrings.adminUsersTitle,
    Routes.adminSection('users'),
    <String>[Routes.adminSection('users'), Routes.adminInvitations],
  ),
  _AdminEntry(
    <Permission>{Permission.downloadsQueueRead},
    AppStrings.desktopSidebarDownloadQueue,
    Routes.adminSection('queue'),
    <String>[Routes.adminSection('queue')],
  ),
  _AdminEntry(
    <Permission>{Permission.auditRead},
    AppStrings.auditTitle,
    Routes.adminSection('audit'),
    <String>[Routes.adminSection('audit')],
  ),
  // El hub y sus páginas hijas (Storage, Providers, Server settings) lo
  // dejan activo.
  _AdminEntry(
    <Permission>{Permission.serverStatusRead, Permission.serverSettingsRead},
    AppStrings.adminServerTitle,
    Routes.adminSection('server'),
    <String>[
      Routes.adminSection('server'),
      Routes.adminSection('storage'),
      Routes.adminSection('providers'),
      Routes.adminSection('settings'),
    ],
  ),
];

class DesktopSidebar extends ConsumerWidget {
  const DesktopSidebar({
    required this.location,
    required this.compact,
    super.key,
  });

  final String location;
  final bool compact;

  bool _isActive(String root) =>
      location == root || location.startsWith('$root/');

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final List<PlaylistSummary> playlists = ref
        .watch(playlistsControllerProvider)
        .playlists;
    final int downloads = activeDesktopDownloadsCount(ref);
    final List<_AdminEntry> adminEntries = <_AdminEntry>[
      for (final _AdminEntry entry in _adminEntries)
        if (entry.permissions.any(session.permissions.contains)) entry,
    ];
    final List<Widget> adminSection = <Widget>[
      if (adminEntries.isNotEmpty) ...<Widget>[
        const SizedBox(height: 9),
        Divider(
          height: 1,
          thickness: 1,
          color: AppColors.sidebarSectionDivider,
        ),
        const SizedBox(height: 10),
        if (!compact)
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 0, 12, 6),
            child: Text(
              AppStrings.desktopSidebarAdministration.toUpperCase(),
              style: AppTypography.fieldLabel.copyWith(
                fontSize: 10.5,
                letterSpacing: 1.3,
                color: AppColors.textFaint,
              ),
            ),
          ),
        for (final _AdminEntry entry in adminEntries)
          Padding(
            padding: const EdgeInsets.only(bottom: 3),
            child: _SidebarEntry(
              label: entry.label,
              active: entry.roots.any(_isActive),
              compact: compact,
              count: 0,
              onTap: () => context.go(entry.route),
            ),
          ),
      ],
    ];

    return Container(
      width: compact ? AppSpacing.sidebarCompactWidth : AppSpacing.sidebarWidth,
      padding: EdgeInsets.symmetric(
        vertical: 18,
        horizontal: compact ? 10 : 14,
      ),
      decoration: BoxDecoration(
        color: AppColors.desktopChrome,
        border: Border(right: BorderSide(color: AppColors.chromeDivider)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Padding(
            padding: EdgeInsets.symmetric(horizontal: compact ? 8 : 6),
            child: Row(
              children: <Widget>[
                Image.asset(meloraLogoAsset, width: 34, height: 34),
                if (!compact) ...<Widget>[
                  const SizedBox(width: 10),
                  Text(
                    AppStrings.appName,
                    style: AppTypography.sheetTitle.copyWith(
                      letterSpacing: -0.6,
                    ),
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 18),
          for (final (NavGlyph glyph, String label, String route)
              in _sidebarEntries)
            Padding(
              padding: const EdgeInsets.only(bottom: 3),
              child: _SidebarEntry(
                glyph: glyph,
                label: label,
                active: _isActive(route),
                compact: compact,
                count: route == Routes.downloads ? downloads : 0,
                onTap: () => context.go(route),
              ),
            ),
          if (compact)
            ...adminSection
          else
            // La sección «Administration» comparte el espacio desplazable con
            // las playlists: con ventanas bajas, fija desbordaba la columna.
            Expanded(
              child: ListView(
                padding: EdgeInsets.zero,
                children: <Widget>[
                  ...adminSection,
                  const SizedBox(height: 15),
                  Divider(
                    height: 1,
                    thickness: 1,
                    color: AppColors.sidebarSectionDivider,
                  ),
                  const SizedBox(height: 18),
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 6),
                    child: Row(
                      children: <Widget>[
                        Expanded(
                          child: Text(
                            AppStrings.desktopYourPlaylists.toUpperCase(),
                            style: AppTypography.fieldLabel.copyWith(
                              fontSize: 10.5,
                              letterSpacing: 1.3,
                              color: AppColors.textFaint,
                            ),
                          ),
                        ),
                        AccessibleLabel(
                          label: AppStrings.createPlaylist,
                          child: Hoverable(
                            onTap: () => context.go(Routes.playlistNew),
                            builder: (bool hovered) => Container(
                              width: 22,
                              height: 22,
                              decoration: BoxDecoration(
                                color: hovered
                                    ? AppColors.interactiveFillHover
                                    : AppColors.ghostFill,
                                borderRadius: BorderRadius.circular(7),
                              ),
                              child: Icon(
                                Icons.add_rounded,
                                size: 15,
                                color: AppColors.textSecondary,
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 9),
                  for (final PlaylistSummary playlist in playlists)
                    _SidebarPlaylist(
                      playlist: playlist,
                      active: location == Routes.playlist(playlist.id),
                    ),
                ],
              ),
            ),
          if (!compact) ...<Widget>[
            const SizedBox(height: 12),
            if (session.server != null)
              _ServerCard(host: serverHost(session.server!.url)),
          ] else
            const Spacer(),
        ],
      ),
    );
  }
}

class _SidebarEntry extends StatelessWidget {
  const _SidebarEntry({
    this.glyph,
    required this.label,
    required this.active,
    required this.compact,
    required this.count,
    required this.onTap,
  });

  /// Sin glifo, la entrada lleva el cuadrado redondeado de las entradas de
  /// administración de la maqueta (`i.sq`).
  final NavGlyph? glyph;
  final String label;
  final bool active;
  final bool compact;
  final int count;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final Widget badge = Container(
      constraints: const BoxConstraints(minWidth: 19),
      height: 19,
      padding: const EdgeInsets.symmetric(horizontal: 5),
      alignment: Alignment.center,
      decoration: BoxDecoration(
        gradient: AppGradients.navCount,
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(
        '$count',
        style: AppTypography.badge.copyWith(
          fontSize: 10,
          letterSpacing: 0,
          color: AppColors.onAccent,
        ),
      ),
    );

    final NavGlyph? navGlyph = glyph;
    final Widget icon = navGlyph == null
        ? _AdminSquare(active: active)
        : NavIcon(glyph: navGlyph, selected: active, size: 18);

    return AccessibleLabel(
      label: compact ? label : '',
      child: Hoverable(
        onTap: onTap,
        builder: (bool hovered) => Container(
          constraints: const BoxConstraints(minHeight: 40),
          padding: EdgeInsets.symmetric(horizontal: compact ? 0 : 12),
          decoration: BoxDecoration(
            color: active
                ? AppColors.ghostFillStrong
                : hovered
                ? AppColors.ghostFill
                : null,
            borderRadius: BorderRadius.circular(10),
          ),
          child: compact
              ? Stack(
                  clipBehavior: Clip.none,
                  alignment: Alignment.center,
                  children: <Widget>[
                    icon,
                    if (count > 0) Positioned(top: 2, right: 6, child: badge),
                  ],
                )
              : Row(
                  children: <Widget>[
                    icon,
                    const SizedBox(width: 11),
                    Expanded(
                      child: Text(
                        label,
                        style: AppTypography.listTitle.copyWith(
                          fontSize: 13.5,
                          color: active
                              ? AppColors.textPrimary
                              : AppColors.textMuted,
                        ),
                      ),
                    ),
                    if (count > 0) badge,
                  ],
                ),
        ),
      ),
    );
  }
}

/// `i.sq` de la maqueta: 16 px, borde de 2 px, radio 5; activo, relleno con el
/// degradado de la navegación y sin borde.
class _AdminSquare extends StatelessWidget {
  const _AdminSquare({required this.active});

  final bool active;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 16,
      height: 16,
      decoration: BoxDecoration(
        gradient: active ? AppGradients.navActive : null,
        borderRadius: BorderRadius.circular(5),
        border: active
            ? null
            : Border.all(color: AppColors.textMuted, width: 2),
      ),
    );
  }
}

class _SidebarPlaylist extends StatelessWidget {
  const _SidebarPlaylist({required this.playlist, required this.active});

  final PlaylistSummary playlist;
  final bool active;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: () => context.go(Routes.playlist(playlist.id)),
      builder: (bool hovered) => Container(
        constraints: const BoxConstraints(minHeight: 42),
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
        margin: const EdgeInsets.only(bottom: 2),
        decoration: BoxDecoration(
          color: active || hovered ? AppColors.interactiveFillFaint : null,
          borderRadius: BorderRadius.circular(10),
        ),
        child: Row(
          children: <Widget>[
            PlaylistCover(
              fallbackLabel: playlist.name,
              gradientKey: mock_catalog.coverGradientForList(playlist.id),
              tiles: <String>[
                for (final tile in playlist.artworkTiles) tile.artworkId,
              ],
              size: 30,
              radius: BorderRadius.circular(8),
              initialsFontSize: 10.5,
              decorative: true,
              gloss: CoverGloss.none,
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  Text(
                    playlist.name,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.listTitle.copyWith(
                      fontSize: 12.5,
                      color: AppColors.textStrong,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    AppStrings.playlistTrackCountLabel(playlist.trackCount),
                    style: AppTypography.caption.copyWith(
                      fontSize: 11,
                      color: AppColors.textFaint,
                    ),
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

/// Tarjeta verde del servidor al pie del sidebar (D:L101-107).
class _ServerCard extends StatelessWidget {
  const _ServerCard({required this.host});

  final String host;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.tint(AppColors.success, 0.07),
        borderRadius: BorderRadius.circular(13),
        border: Border.all(color: AppColors.tint(AppColors.success, 0.18)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Container(
                width: 7,
                height: 7,
                decoration: BoxDecoration(
                  color: AppColors.success,
                  shape: BoxShape.circle,
                  boxShadow: <BoxShadow>[
                    BoxShadow(color: AppColors.success, blurRadius: 9),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  host,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: AppTypography.chip.copyWith(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    color: AppColors.success,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 7),
          Text(
            AppStrings.desktopServerSideline,
            style: AppTypography.caption.copyWith(fontSize: 11, height: 1.45),
          ),
        ],
      ),
    );
  }
}
