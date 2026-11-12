/// Ajustes de escritorio, copiados del prototipo (D:L613-660): tarjeta de
/// perfil con las cifras del servidor, grupos de filas y "Sign out".
///
/// En escritorio **no hay pantalla de perfil** (`D-20`): el avatar de la barra
/// de título trae aquí. Por eso esta pantalla reúne lo que en móvil está
/// repartido entre Perfil y Ajustes: la cuenta y sus subvistas, Last.fm, el
/// servidor, la administración (solo con permisos, `D-05`) y las
/// preferencias. Las subvistas son las mismas del móvil.
///
/// Lo que no existe tampoco aquí (§9.4): FLAC, copias offline, perfil público,
/// "Share what I play", avisos de lanzamientos. Cada ajuste vive en un solo
/// sitio (el idioma, en Appearance).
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
import '../../domain/admin.dart';
import '../../domain/lastfm.dart';
import '../../domain/user.dart';
import '../../state/admin_controller.dart';
import '../../state/lastfm_controller.dart';
import '../../state/library_saves_controller.dart';
import '../../state/preferences_controller.dart';
import '../../state/server_stats_provider.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/hoverable.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../common/desktop_page.dart';
import '../common/unsent_listens_warning.dart';
import '../profile/profile_screen.dart'
    show
        canAdministerInstance,
        queueEntrySubtitle,
        serverHost,
        serverSettingsEntrySubtitle,
        serverSettingsNeedsAttention,
        storageEntrySubtitle,
        usersAccessSubtitle;
import '../profile/server_figures.dart';

class DesktopSettingsScreen extends ConsumerWidget {
  const DesktopSettingsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final Map<Preference, bool> prefs = ref.watch(
      preferencesControllerProvider,
    );
    final PreferencesController preferences = ref.read(
      preferencesControllerProvider.notifier,
    );
    final LastFmLinkState lastFmLinkState = ref.watch(
      lastFmControllerProvider.select((LastFmStatus s) => s.linkState),
    );
    // `unknown` es «aún no leído», no «no vinculado»: sin texto hasta saberlo.
    final String? lastFmValue = switch (lastFmLinkState) {
      LastFmLinkState.unknown => null,
      LastFmLinkState.linked => AppStrings.profileLastFmConnected,
      _ => AppStrings.profileLastFmNotConnected,
    };

    return DesktopColumnPage(
      padding: const EdgeInsets.fromLTRB(30, 26, 30, 40),
      children: <Widget>[
        Text(
          AppStrings.navSettings,
          style: AppTypography.desktopPageTitle.copyWith(
            fontSize: 28,
            letterSpacing: -1,
          ),
        ),
        const SizedBox(height: 24),
        const _ProfileCard(),
        const SizedBox(height: 24),
        SettingsGroup(
          shell: MeloraShell.desktop,
          title: AppStrings.desktopSettingsAccount,
          rows: <SettingsRow>[
            SettingsRow.navigable(
              label: AppStrings.profileEditProfile,
              subtitle: AppStrings.editProfileLead,
              onTap: () => context.go(Routes.settingsSection('profile')),
            ),
            SettingsRow.navigable(
              label: AppStrings.profileAccount,
              subtitle: AppStrings.accountLead,
              onTap: () => context.go(Routes.settingsSection('account')),
            ),
            SettingsRow.navigable(
              label: AppStrings.profileAppearance,
              subtitle: AppStrings.appearanceLead,
              value: AppStrings.appearanceThemeDark,
              onTap: () => context.go(Routes.settingsSection('appearance')),
            ),
            SettingsRow.navigable(
              label: AppStrings.profileNotifications,
              subtitle: AppStrings.notificationsLead,
              onTap: () => context.go(Routes.settingsSection('notifications')),
            ),
            SettingsRow.navigable(
              label: AppStrings.profilePrivacy,
              subtitle: AppStrings.privacyLead,
              onTap: () => context.go(Routes.settingsSection('privacy')),
            ),
            SettingsRow.navigable(
              label: AppStrings.lastFmTitle,
              value: lastFmValue,
              onTap: () => context.go(Routes.settingsLinkedAccountsLastFm),
            ),
            SettingsRow.navigable(
              label: AppStrings.profileHelp,
              subtitle: AppStrings.helpLead,
              onTap: () => context.go(Routes.settingsSection('help')),
            ),
          ],
        ),
        if (canAdministerInstance(session.permissions)) ...<Widget>[
          const SizedBox(height: 24),
          const _AdminGroup(),
        ],
        const SizedBox(height: 24),
        SettingsGroup(
          shell: MeloraShell.desktop,
          title: AppStrings.settingsPlayback,
          rows: <SettingsRow>[
            SettingsRow.toggle(
              label: AppStrings.settingsGaplessPlayback,
              toggleValue: prefs[Preference.gaplessPlayback]!,
              onToggleChanged: (_) =>
                  preferences.toggle(Preference.gaplessPlayback),
            ),
            const SettingsRow.value(
              label: AppStrings.settingsStreamingQuality,
              value: AppStrings.settingsStreamingQualityAuto,
            ),
          ],
        ),
        const SizedBox(height: 24),
        SettingsGroup(
          shell: MeloraShell.desktop,
          title: AppStrings.settingsGeneral,
          rows: <SettingsRow>[
            SettingsRow.navigable(
              label: AppStrings.navDownloads,
              subtitle: AppStrings.savedToServerNotYourDevice(
                MeloraShell.desktop,
              ),
              onTap: () => context.go(Routes.downloads),
            ),
            SettingsRow.navigable(
              label: AppStrings.settingsDemoStates,
              subtitle: AppStrings.settingsDemoStatesHint,
              onTap: () => context.go(Routes.settingsSection('demo-states')),
            ),
          ],
        ),
        const SizedBox(height: 24),
        Align(
          alignment: Alignment.centerLeft,
          child: _SignOutButton(
            onTap: () => runAfterUnsentListensWarning(
              context: context,
              ref: ref,
              title: AppStrings.unsentListensSignOutTitle,
              confirmLabel: AppStrings.unsentListensSignOutAnyway,
              action: () async {
                ref
                    .read(toastControllerProvider.notifier)
                    .show(AppStrings.settingsSigningOut);
                try {
                  await ref.read(sessionControllerProvider.notifier).signOut();
                } finally {
                  if (context.mounted) {
                    context.go(Routes.login);
                  }
                }
              },
            ),
          ),
        ),
      ],
    );
  }
}

/// Tarjeta de perfil (D:L617-630): avatar de 62 px, nombre, línea de
/// antigüedad y las cifras del servidor.
class _ProfileCard extends ConsumerStatefulWidget {
  const _ProfileCard();

  @override
  ConsumerState<_ProfileCard> createState() => _ProfileCardState();
}

class _ProfileCardState extends ConsumerState<_ProfileCard> {
  @override
  void initState() {
    super.initState();
    // La cifra de Liked sale del resumen: se relee al abrir (D-195), por si
    // cambió desde otro dispositivo.
    Future<void>.microtask(() {
      if (mounted) {
        unawaited(
          ref.read(librarySavesControllerProvider.notifier).reloadSummary(),
        );
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final User? user = session.user;
    final String name = user?.displayName ?? '';
    // La cifra del resumen del servidor, no la del set local; null hasta que
    // llega.
    final int? liked = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) => saves.summary?.likedTracks,
      ),
    );
    final ServerCardView? view = session.server == null
        ? null
        : buildServerCardView(ref.watch(serverStatsProvider), isDesktop: true);
    final bool hasFailed = view?.phase == ServerCardPhase.failed;

    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Wrap(
        spacing: 18,
        runSpacing: 16,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: <Widget>[
          Container(
            width: 62,
            height: 62,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              gradient: AppGradients.avatarProfile,
            ),
            child: Text(
              name.isEmpty ? '' : name[0].toUpperCase(),
              style: AppTypography.coverInitials.copyWith(fontSize: 23),
            ),
          ),
          ConstrainedBox(
            constraints: const BoxConstraints(minWidth: 200, maxWidth: 360),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                Text(
                  name,
                  style: AppTypography.subTitle.copyWith(
                    fontSize: 20,
                    letterSpacing: -0.6,
                  ),
                ),
                const SizedBox(height: 5),
                if (user != null)
                  Text(
                    AppStrings.profileMeta(user.memberSince.year, liked),
                    style: AppTypography.caption,
                  ),
                if (session.server != null) ...<Widget>[
                  const SizedBox(height: 3),
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: <Widget>[
                      Text(
                        serverHost(session.server!.url),
                        style: AppTypography.caption.copyWith(
                          color: AppColors.success,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      if (view?.versionLabel != null) ...<Widget>[
                        const SizedBox(width: 8),
                        Text(
                          view!.versionLabel!,
                          style: AppTypography.caption.copyWith(fontSize: 11),
                        ),
                      ],
                    ],
                  ),
                ],
                if (hasFailed) ...<Widget>[
                  const SizedBox(height: 5),
                  Semantics(
                    liveRegion: true,
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        const Icon(
                          Icons.warning_amber_rounded,
                          size: 14,
                          color: AppColors.error,
                        ),
                        const SizedBox(width: 5),
                        Flexible(
                          child: Text(
                            AppStrings.serverCardFailedDesktop,
                            style: AppTypography.caption.copyWith(
                              color: AppColors.error,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ],
            ),
          ),
          if (view != null)
            Row(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.center,
              children: <Widget>[
                ServerFiguresRow(view: view, labelFontSize: 11),
                if (hasFailed) ...<Widget>[
                  const SizedBox(width: 22),
                  Hoverable(
                    onTap: () => ref.invalidate(serverStatsProvider),
                    builder: (bool hovered) => Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 14,
                        vertical: 7,
                      ),
                      decoration: BoxDecoration(
                        color: AppColors.tint(
                          AppColors.blueLight,
                          hovered ? 0.2 : 0.12,
                        ),
                        borderRadius: BorderRadius.circular(99),
                      ),
                      child: Text(
                        AppStrings.serverCardRetryDesktop,
                        style: AppTypography.chip.copyWith(
                          color: AppColors.blueLight,
                        ),
                      ),
                    ),
                  ),
                ],
              ],
            ),
        ],
      ),
    );
  }
}

/// Administración del servidor, con los mismos datos que el bloque ámbar del
/// perfil móvil.
class _AdminGroup extends ConsumerWidget {
  const _AdminGroup();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminState admin = ref.watch(adminControllerProvider);
    final int configured = admin.providers
        .where((ProviderStatus p) => p.state == ProviderConfigState.configured)
        .length;

    return SettingsGroup(
      shell: MeloraShell.desktop,
      title: AppStrings.profileAdminTitle,
      rows: <SettingsRow>[
        SettingsRow.navigable(
          label: AppStrings.adminUsersTitle,
          subtitle: usersAccessSubtitle(ref),
          onTap: () => context.go(Routes.adminSection('users')),
        ),
        SettingsRow.navigable(
          label: AppStrings.adminQueueTitle,
          subtitle: queueEntrySubtitle(ref),
          onTap: () => context.go(Routes.adminSection('queue')),
        ),
        SettingsRow.navigable(
          label: AppStrings.adminStorageTitle,
          subtitle: storageEntrySubtitle(ref),
          onTap: () => context.go(Routes.adminSection('storage')),
        ),
        if (ref
            .watch(sessionControllerProvider)
            .permissions
            .contains(Permission.serverSettingsRead))
          SettingsRow.navigable(
            label: AppStrings.settingsTitle,
            subtitle: serverSettingsEntrySubtitle(ref),
            warning: serverSettingsNeedsAttention(ref)
                ? AppStrings.settingsEntryAttention
                : null,
            onTap: () => context.go(Routes.adminSection('settings')),
          ),
        SettingsRow.navigable(
          label: AppStrings.adminSourcesTitle,
          subtitle: AppStrings.adminSourcesSub(
            configured,
            admin.providers.length,
          ),
          onTap: () => context.go(Routes.adminSection('providers')),
        ),
        if (ref
            .watch(sessionControllerProvider)
            .permissions
            .contains(Permission.auditRead))
          SettingsRow.navigable(
            label: AppStrings.auditTitle,
            subtitle: AppStrings.auditSub,
            onTap: () => context.go(Routes.adminSection('audit')),
          ),
      ],
    );
  }
}

/// "Sign out" (D:L658): rojo suave, alineado a la izquierda.
class _SignOutButton extends StatelessWidget {
  const _SignOutButton({required this.onTap});

  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Container(
        height: 46,
        padding: const EdgeInsets.symmetric(horizontal: 22),
        decoration: BoxDecoration(
          color: AppColors.tint(AppColors.error, hovered ? 0.16 : 0.1),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AppColors.destructiveBorder),
        ),
        child: Center(
          widthFactor: 1,
          child: Text(
            AppStrings.settingsSignOut,
            style: AppTypography.button.copyWith(
              fontSize: 13.5,
              color: AppColors.errorLight,
            ),
          ),
        ),
      ),
    );
  }
}
