/// Ajustes del móvil y sus subvistas (`m0-client-architecture.md` §9.1 #23,
/// bloque B7c).
///
/// Lo que **no** está aquí es tan importante como lo que está (§9.4):
/// - Sin "Keep offline copies" ni contador de copias: la reproducción offline
///   está fuera de v1 (`D-04`).
/// - Sin "Music folder", "Scan automatically" ni "Watch for file changes": el
///   escaneo de disco local está fuera de v1 (`D-16`).
/// - Sin "Visible to other accounts" ni "Share what I play": no hay funciones
///   sociales, y un ajuste sin función real es peor que no tenerlo (`D-46`).
/// - Sin opciones de FLAC, lossless ni 24/96: la fuente de v1 no puede
///   entregarlo y Melora no promete lo que no puede dar (`D-37`).
///
/// Ninguno de esos controles aparece tampoco deshabilitado: **no existen**.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/lastfm.dart';
import '../../domain/session.dart';
import '../../domain/user.dart';
import '../../state/lastfm_controller.dart';
import '../../state/session_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/destructive_button.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';

class SettingsScreen extends ConsumerWidget {
  const SettingsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Scaffold(
      appBar: AppBar(title: const Text(AppStrings.navSettings)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(AppSpacing.lg),
          children: <Widget>[
            SettingsGroup(
              shell: MeloraShell.mobile,
              title: AppStrings.settingsPlayback,
              rows: <SettingsRow>[
                const SettingsRow.value(
                  label: AppStrings.settingsStreamingQuality,
                  value: AppStrings.settingsStreamingQualityAuto,
                ),
                SettingsRow.toggle(
                  label: AppStrings.settingsGaplessPlayback,
                  toggleValue: true,
                  onToggleChanged: (_) {},
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.lg),
            SettingsGroup(
              shell: MeloraShell.mobile,
              title: AppStrings.settingsDownloads,
              rows: <SettingsRow>[
                SettingsRow.label(
                  label: AppStrings.savedToServerNotYourDevice(
                    MeloraShell.mobile,
                  ),
                ),
                SettingsRow.navigable(
                  label: AppStrings.navDownloads,
                  onTap: () => context.go(Routes.downloads),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.lg),
            SettingsGroup(
              shell: MeloraShell.mobile,
              title: AppStrings.settingsGeneral,
              rows: <SettingsRow>[
                SettingsRow.navigable(
                  label: AppStrings.lastFmTitle,
                  onTap: () =>
                      context.go(Routes.settingsLinkedAccountsLastFm),
                ),
                // Visible pero deshabilitado: M0 entrega solo inglés y el
                // catálogo de textos está preparado para añadir idiomas
                // después (§9.3 y §13.2).
                SettingsRow.navigable(
                  label: AppStrings.settingsLanguage,
                  onTap: () {},
                  disabledReason: AppStrings.settingsLanguageDisabledHint,
                ),
                SettingsRow.navigable(
                  label: AppStrings.settingsDemoStates,
                  subtitle: AppStrings.settingsDemoStatesHint,
                  onTap: () => context.go(Routes.settingsSection('demo-states')),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.xl),
            DestructiveButton(
              label: AppStrings.settingsSignOut,
              shell: MeloraShell.mobile,
              onPressed: () {
                ref.read(sessionControllerProvider.notifier).signOut();
                context.go(Routes.login);
              },
            ),
          ],
        ),
      ),
    );
  }
}

/// Panel de demostración de M0.
///
/// **Es andamiaje**, no una feature: sin backend no hay forma honesta de
/// enseñar *loading*, *error*, *sin permisos* o *servidor incompatible*, así
/// que estos interruptores fuerzan cada estado. Debe **retirarse** cuando
/// exista servidor real (`m0-client-architecture.md` §8 y §13.4).
class DemoStatesScreen extends ConsumerWidget {
  const DemoStatesScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final UiFlagsState flags = ref.watch(uiFlagsControllerProvider);
    final UiFlagsController controller = ref.read(
      uiFlagsControllerProvider.notifier,
    );

    return Scaffold(
      appBar: AppBar(title: const Text(AppStrings.settingsDemoStates)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(AppSpacing.lg),
          children: <Widget>[
            SettingsGroup(
              shell: MeloraShell.mobile,
              title: AppStrings.demoRoleTitle,
              rows: <SettingsRow>[
                for (final Role role in Role.values)
                  SettingsRow.navigable(
                    label: role.name,
                    subtitle: flags.forcedRole == role
                        ? AppStrings.demoActive
                        : null,
                    onTap: () {
                      controller.setForcedRole(role);
                      ref
                          .read(sessionControllerProvider.notifier)
                          .overrideRole(role);
                    },
                  ),
              ],
            ),
            const SizedBox(height: AppSpacing.lg),
            SettingsGroup(
              shell: MeloraShell.mobile,
              title: AppStrings.demoLastFmTitle,
              rows: <SettingsRow>[
                SettingsRow.navigable(
                  label: AppStrings.lastFmNotLinked,
                  onTap: () =>
                      ref.read(lastFmControllerProvider.notifier).unlink(),
                ),
                SettingsRow.navigable(
                  label: AppStrings.lastFmWarmingUp,
                  onTap: () {
                    final LastFmController lastFm = ref.read(
                      lastFmControllerProvider.notifier,
                    );
                    lastFm
                      ..completeLinking('joel')
                      ..setReadiness(PersonalizationReadiness.warming);
                  },
                ),
                SettingsRow.navigable(
                  label: AppStrings.lastFmLinked,
                  onTap: () {
                    final LastFmController lastFm = ref.read(
                      lastFmControllerProvider.notifier,
                    );
                    lastFm
                      ..completeLinking('joel')
                      ..setReadiness(PersonalizationReadiness.ready);
                  },
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.lg),
            _SectionStateGroup(
              title: AppStrings.demoHomeTitle,
              current: flags.homeState,
              onSelected: controller.setHomeState,
            ),
            _SectionStateGroup(
              title: AppStrings.demoSearchTitle,
              current: flags.searchState,
              onSelected: controller.setSearchState,
            ),
            _SectionStateGroup(
              title: AppStrings.demoLibraryTitle,
              current: flags.libraryState,
              onSelected: controller.setLibraryState,
            ),
            _SectionStateGroup(
              title: AppStrings.demoDownloadsTitle,
              current: flags.downloadsState,
              onSelected: controller.setDownloadsState,
            ),
            const SizedBox(height: AppSpacing.lg),
            SettingsGroup(
              shell: MeloraShell.mobile,
              title: AppStrings.demoConnectionTitle,
              rows: <SettingsRow>[
                for (final ConnectionPhase phase in ConnectionPhase.values)
                  SettingsRow.navigable(
                    label: phase.name,
                    subtitle: flags.forcedConnectionPhase == phase
                        ? AppStrings.demoActive
                        : null,
                    onTap: () => controller.setForcedConnectionPhase(phase),
                  ),
              ],
            ),
            const SizedBox(height: AppSpacing.xl),
            DestructiveButton(
              label: AppStrings.demoReset,
              shell: MeloraShell.mobile,
              onPressed: controller.resetAll,
            ),
          ],
        ),
      ),
    );
  }
}

class _SectionStateGroup extends StatelessWidget {
  const _SectionStateGroup({
    required this.title,
    required this.current,
    required this.onSelected,
  });

  final String title;
  final SectionLoadState current;
  final ValueChanged<SectionLoadState> onSelected;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: AppSpacing.lg),
      child: SettingsGroup(
        shell: MeloraShell.mobile,
        title: title,
        rows: <SettingsRow>[
          for (final SectionLoadState state in SectionLoadState.values)
            SettingsRow.navigable(
              label: state.name,
              subtitle: current == state ? AppStrings.demoActive : null,
              onTap: () => onSelected(state),
            ),
        ],
      ),
    );
  }
}

/// Subvista genérica de ajustes o de perfil. En M0 cada sección enseña su
/// título y su contenido mínimo; las que tienen contenido real propio —Last.fm,
/// dispositivos— viven en su propia pantalla.
class SettingsSectionScreen extends ConsumerWidget {
  const SettingsSectionScreen({required this.section, super.key});

  final String section;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (section == 'demo-states') {
      return const DemoStatesScreen();
    }
    if (section == 'devices') {
      return const DevicesScreen();
    }
    return Scaffold(
      appBar: AppBar(title: Text(_titleFor(section))),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(AppSpacing.lg),
          child: SettingsGroup(
            shell: MeloraShell.mobile,
            rows: <SettingsRow>[
              SettingsRow.label(label: _bodyFor(section)),
            ],
          ),
        ),
      ),
    );
  }

  String _titleFor(String section) => switch (section) {
    'profile' => AppStrings.profileEditProfile,
    'account' => AppStrings.profileAccount,
    'appearance' => AppStrings.profileAppearance,
    'notifications' => AppStrings.profileNotifications,
    'privacy' => AppStrings.profilePrivacy,
    'help' => AppStrings.profileHelp,
    _ => AppStrings.navSettings,
  };

  String _bodyFor(String section) => switch (section) {
    // `D-45`: la atribución de descargas es visible para administradores, y en
    // una instancia self-hosted eso hay que decirlo claramente.
    'privacy' => AppStrings.profilePrivacyAttributionNotice,
    _ => AppStrings.settingsSectionPlaceholderBody,
  };
}

/// Sesiones activas (`D-28`).
///
/// Solo se guarda lo necesario para reconocer el dispositivo: nombre,
/// plataforma, creación y última actividad. **Ni IP, ni ciudad, ni
/// geolocalización.**
class DevicesScreen extends ConsumerWidget {
  const DevicesScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState state = ref.watch(sessionControllerProvider);
    final SessionController controller = ref.read(
      sessionControllerProvider.notifier,
    );

    return Scaffold(
      appBar: AppBar(title: const Text(AppStrings.profileDevices)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(AppSpacing.lg),
          children: <Widget>[
            SettingsGroup(
              shell: MeloraShell.mobile,
              rows: <SettingsRow>[
                for (final Session session in state.activeSessions)
                  SettingsRow.navigable(
                    label: session.deviceName,
                    subtitle: session.isCurrent
                        ? AppStrings.devicesCurrentDevice
                        : session.platform,
                    onTap: () => controller.revokeSession(session.id),
                  ),
              ],
            ),
            const SizedBox(height: AppSpacing.xl),
            DestructiveButton(
              label: AppStrings.profileDevicesSignOutOthers,
              shell: MeloraShell.mobile,
              onPressed: controller.revokeAllOtherSessions,
            ),
            const SizedBox(height: AppSpacing.md),
            DestructiveButton(
              label: AppStrings.profileDevicesSignOutAll,
              shell: MeloraShell.mobile,
              onPressed: () {
                controller.revokeAllSessions();
                context.go(Routes.login);
              },
            ),
          ],
        ),
      ),
    );
  }
}
