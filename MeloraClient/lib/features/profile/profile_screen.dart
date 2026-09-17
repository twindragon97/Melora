/// Perfil del móvil (`m0-client-architecture.md` §9.1 #21 y #22, bloque B7c).
///
/// `D-05` y `D-20`: la sección de **Administración** solo se muestra si el
/// usuario tiene permisos administrativos. Y conviene tenerlo claro: eso es
/// **una decisión de UX, no una medida de seguridad**. MeloraServer valida el
/// permiso en cada petición administrativa por su cuenta; esconder la entrada
/// aquí no protege nada, solo evita enseñar una puerta que no se puede abrir.
///
/// `D-46`: en v1 **no hay nada social**. Por eso Privacy no tiene "Visible to
/// other accounts" ni "Share what I play": serían ajustes sin función real.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/session.dart';
import '../../domain/user.dart';
import '../../state/library_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';

class ProfileScreen extends ConsumerWidget {
  const ProfileScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final LibraryController library = ref.watch(
      libraryControllerProvider.notifier,
    );
    ref.watch(libraryControllerProvider);

    final User? user = session.user;
    final bool canAdminister =
        session.permissions.contains(Permission.usersRead) ||
        session.permissions.contains(Permission.serverSettingsRead);

    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(
            AppSpacing.lg,
            AppSpacing.lg,
            AppSpacing.lg,
            AppSpacing.xxxl,
          ),
          children: <Widget>[
            _ProfileHeader(user: user),
            const SizedBox(height: AppSpacing.xl),
            // Contadores del **usuario** (`D-03`), no de la instancia.
            _UserStats(
              likedCount: library.likedTrackCount,
              playlistCount: library.playlistCount,
              albumCount: library.savedAlbumCount,
              artistCount: library.followedArtistCount,
            ),
            const SizedBox(height: AppSpacing.xl),
            SettingsGroup(
              shell: MeloraShell.mobile,
              title: AppStrings.profileTitle,
              rows: <SettingsRow>[
                SettingsRow.navigable(
                  label: AppStrings.profileEditProfile,
                  onTap: () => context.go(Routes.settingsSection('profile')),
                ),
                SettingsRow.navigable(
                  label: AppStrings.profileAccount,
                  onTap: () => context.go(Routes.settingsSection('account')),
                ),
                SettingsRow.navigable(
                  label: AppStrings.profileAppearance,
                  onTap: () => context.go(Routes.settingsSection('appearance')),
                ),
                SettingsRow.navigable(
                  label: AppStrings.profileNotifications,
                  onTap: () =>
                      context.go(Routes.settingsSection('notifications')),
                ),
                SettingsRow.navigable(
                  label: AppStrings.profilePrivacy,
                  subtitle: AppStrings.profilePrivacyAttributionNotice,
                  onTap: () => context.go(Routes.settingsSection('privacy')),
                ),
                SettingsRow.navigable(
                  label: AppStrings.profileDevices,
                  onTap: () => context.go(Routes.settingsSection('devices')),
                ),
                SettingsRow.navigable(
                  label: AppStrings.lastFmTitle,
                  onTap: () =>
                      context.go(Routes.settingsLinkedAccountsLastFm),
                ),
                SettingsRow.navigable(
                  label: AppStrings.navSettings,
                  onTap: () => context.go(Routes.settings),
                ),
                SettingsRow.navigable(
                  label: AppStrings.profileHelp,
                  onTap: () => context.go(Routes.settingsSection('help')),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.lg),
            if (canAdminister)
              SettingsGroup(
                shell: MeloraShell.mobile,
                title: AppStrings.navAdmin,
                rows: <SettingsRow>[
                  SettingsRow.navigable(
                    label: AppStrings.adminUsers,
                    onTap: () => context.go(Routes.adminSection('users')),
                  ),
                  SettingsRow.navigable(
                    label: AppStrings.adminInvitations,
                    onTap: () => context.go(Routes.adminSection('invitations')),
                  ),
                  SettingsRow.navigable(
                    label: AppStrings.adminDownloadQueueGlobal,
                    onTap: () => context.go(Routes.adminSection('queue')),
                  ),
                  SettingsRow.navigable(
                    label: AppStrings.adminStorage,
                    onTap: () => context.go(Routes.adminSection('storage')),
                  ),
                  SettingsRow.navigable(
                    label: AppStrings.adminProviders,
                    onTap: () => context.go(Routes.adminSection('providers')),
                  ),
                ],
              ),
            const SizedBox(height: AppSpacing.lg),
            _ServerCard(server: session.server),
          ],
        ),
      ),
    );
  }
}

class _ProfileHeader extends StatelessWidget {
  const _ProfileHeader({required this.user});

  final User? user;

  @override
  Widget build(BuildContext context) {
    final User? value = user;
    return Row(
      children: <Widget>[
        ArtworkImage(
          artworkId: value?.avatarArtworkId,
          fallbackSeed: value?.id ?? 'user',
          fallbackText: value?.displayName ?? 'M',
          size: AppSpacing.profileAvatarSize,
          radius: BorderRadius.circular(AppSpacing.radiusPill),
        ),
        const SizedBox(width: AppSpacing.lg),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                value?.displayName ?? '',
                style: AppTypography.screenTitle(MeloraShell.mobile),
              ),
              const SizedBox(height: AppSpacing.xs),
              Text(
                value == null
                    ? ''
                    : AppStrings.profileMemberSince(value.memberSince.year),
                style: AppTypography.rowSubtitle,
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _UserStats extends StatelessWidget {
  const _UserStats({
    required this.likedCount,
    required this.playlistCount,
    required this.albumCount,
    required this.artistCount,
  });

  final int likedCount;
  final int playlistCount;
  final int albumCount;
  final int artistCount;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: <Widget>[
        _Stat(value: likedCount, label: AppStrings.libraryLikedSongs),
        _Stat(value: playlistCount, label: AppStrings.libraryPlaylists),
        _Stat(value: albumCount, label: AppStrings.libraryAlbums),
        _Stat(value: artistCount, label: AppStrings.libraryArtists),
      ],
    );
  }
}

class _Stat extends StatelessWidget {
  const _Stat({required this.value, required this.label});

  final int value;
  final String label;

  @override
  Widget build(BuildContext context) {
    return Column(
      children: <Widget>[
        Text('$value', style: AppTypography.sectionTitle),
        Text(label, style: AppTypography.caption),
      ],
    );
  }
}

/// Tarjeta del servidor conectado.
///
/// `D-23`: sin sesión, el servidor solo expone lo mínimo para comprobar que es
/// compatible. La versión de producto que se ve aquí ya es información
/// autenticada.
class _ServerCard extends StatelessWidget {
  const _ServerCard({required this.server});

  final ServerInfo? server;

  @override
  Widget build(BuildContext context) {
    final ServerInfo? value = server;
    if (value == null) {
      return const SizedBox.shrink();
    }
    return Container(
      padding: const EdgeInsets.all(AppSpacing.lg),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(AppSpacing.radiusCardMobileSmall),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Text(AppStrings.profileServerCardTitle,
              style: AppTypography.sectionTitle),
          const SizedBox(height: AppSpacing.xs),
          Text(value.url, style: AppTypography.rowSubtitle),
          if (value.serverVersion != null)
            Text(
              AppStrings.profileServerVersion(value.serverVersion!),
              style: AppTypography.caption,
            ),
        ],
      ),
    );
  }
}
