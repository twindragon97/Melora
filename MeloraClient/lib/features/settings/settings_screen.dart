/// Ajustes del móvil y las subvistas de perfil, copiados del prototipo
/// (Ajustes M:L620-653; subvistas M:L522-618 y M:L1209-1260).
///
/// Lo que **no** está aquí es tan importante como lo que está (§9.4):
/// - Sin "Keep offline copies" ni contador de copias: la reproducción offline
///   está fuera de v1 (`D-04`). Por eso tampoco existe "This device".
/// - Sin "New release from artists you follow" (`D-12`).
/// - Sin "Visible to other accounts" ni "Share what I play": no hay funciones
///   sociales, y un ajuste sin función real es peor que no tenerlo (`D-46`).
/// - Sin opciones de FLAC, lossless ni 24/96, ni "Auto-download liked songs":
///   la fuente de v1 no puede entregarlo y Melora no promete lo que no puede
///   dar (`D-37`).
///
/// Ninguno de esos controles aparece tampoco deshabilitado: **no existen**.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/session.dart';
import '../../domain/user.dart';
import '../../state/personalization_settings_controller.dart';
import '../../state/preferences_controller.dart';
import '../../state/private_session_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/filter_chips.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/user_avatar.dart';
import '../common/unsent_listens_warning.dart';
import '../onboarding/onboarding_widgets.dart';
import '../profile/profile_screen.dart' show themeModeLabel;
import '../profile/sub_page.dart';
import 'change_email.dart';
import 'change_password.dart';
import 'edit_profile.dart';

class SettingsScreen extends ConsumerWidget {
  const SettingsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Map<Preference, bool> prefs = ref.watch(
      preferencesControllerProvider,
    );
    final PreferencesController preferences = ref.read(
      preferencesControllerProvider.notifier,
    );

    return SubPage(
      title: AppStrings.navSettings,
      largeTitle: true,
      gap: 22,
      children: <Widget>[
        SettingsGroup(
          shell: MeloraShell.mobile,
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
        SettingsGroup(
          shell: MeloraShell.mobile,
          title: AppStrings.settingsDownloads,
          rows: <SettingsRow>[
            SettingsRow.navigable(
              label: AppStrings.navDownloads,
              subtitle: AppStrings.savedToServerNotYourDevice(
                MeloraShell.mobile,
              ),
              onTap: () => context.go(Routes.downloads),
            ),
          ],
        ),
        SettingsGroup(
          shell: MeloraShell.mobile,
          title: AppStrings.settingsGeneral,
          rows: <SettingsRow>[
            SettingsRow.navigable(
              label: AppStrings.settingsDemoStates,
              subtitle: AppStrings.settingsDemoStatesHint,
              onTap: () => context.push(Routes.settingsSection('demo-states')),
            ),
          ],
        ),
        SubPageAction(
          label: AppStrings.settingsSignOut,
          style: SubPageActionStyle.destructiveSoft,
          onPressed: () => runAfterUnsentListensWarning(
            context: context,
            ref: ref,
            title: AppStrings.unsentListensSignOutTitle,
            confirmLabel: AppStrings.unsentListensSignOutAnyway,
            action: () async {
              // El cierre espera hasta 2 s al servidor; el aviso responde al
              // instante (R1) y `signOut` lo retira al limpiar.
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
      ],
    );
  }
}

/// Subvista de ajustes o de perfil, según la sección de la ruta.
class SettingsSectionScreen extends StatelessWidget {
  const SettingsSectionScreen({required this.section, super.key});

  final String section;

  @override
  Widget build(BuildContext context) {
    return switch (section) {
      'demo-states' => const DemoStatesScreen(),
      'profile' => const _EditProfileView(),
      // Las sesiones activas viven en "Account", como en el prototipo; la
      // ruta antigua de dispositivos lleva al mismo sitio.
      'account' || 'devices' => const _AccountView(),
      'change-password' => const ChangePasswordScreen(),
      'change-email' => const ChangeEmailScreen(),
      'appearance' => const _AppearanceView(),
      'notifications' => const _NotificationsView(),
      'privacy' => const _PrivacyView(),
      'help' => const _HelpView(),
      _ => const SettingsScreen(),
    };
  }
}

/// Edit profile (M:L1210-1217) sin "Visible to other accounts" (`D-46`) ni
/// biografía, que solo tenía sentido para un perfil público.
class _EditProfileView extends ConsumerWidget {
  const _EditProfileView();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final User? user = ref.watch(sessionControllerProvider).user;
    final String name = user?.displayName ?? '';
    final String email = user?.email ?? '';
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;

    return SubPage(
      title: AppStrings.profileEditProfile,
      lead: AppStrings.editProfileLead,
      children: <Widget>[
        Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: AppColors.surface,
            borderRadius: BorderRadius.circular(18),
            border: Border.all(color: AppColors.cardBorder),
          ),
          child: Row(
            children: <Widget>[
              CurrentUserAvatar(name: name, size: 64),
              const SizedBox(width: 15),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      name,
                      style: AppTypography.sheetTitle.copyWith(
                        fontSize: 18,
                        letterSpacing: -0.5,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      AppStrings.editProfileAvatarHint,
                      style: AppTypography.caption,
                    ),
                  ],
                ),
              ),
              GestureDetector(
                onTap: () => unawaited(showEditProfile(context)),
                child: Container(
                  height: 36,
                  padding: const EdgeInsets.symmetric(horizontal: 13),
                  alignment: Alignment.center,
                  decoration: BoxDecoration(
                    color: AppColors.ghostFill,
                    borderRadius: BorderRadius.circular(99),
                  ),
                  child: Text(
                    AppStrings.editProfileChange,
                    style: AppTypography.buttonSmall.copyWith(
                      fontSize: 11.5,
                      color: AppColors.textSecondary,
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            SettingsRow.value(
              label: AppStrings.editProfileDisplayName,
              value: name,
              onTap: () => unawaited(showEditProfile(context)),
            ),
            SettingsRow.value(
              label: AppStrings.editProfileEmail,
              value: email.isEmpty ? AppStrings.accountAddEmail : email,
              onTap: () => isDesktop
                  ? unawaited(showChangeEmailDialog(context))
                  : context.push(Routes.settingsSection('change-email')),
            ),
          ],
        ),
      ],
    );
  }
}

/// Account and security (M:L1218-1229). Las sesiones son las reales del
/// controlador (`D-28`): nombre, plataforma y última actividad, nunca ciudad
/// ni IP. Tocar una sesión que no es la actual la cierra.
class _AccountView extends ConsumerStatefulWidget {
  const _AccountView();

  @override
  ConsumerState<_AccountView> createState() => _AccountViewState();
}

class _AccountViewState extends ConsumerState<_AccountView> {
  static const List<String> _gradientKeys = <String>['thunder', 'zep', 'night'];

  @override
  void initState() {
    super.initState();
    // §8.5: la lista se rellena con `GET /me/sessions`. Antes solo se pedía
    // en el login, así que era una foto de ese instante: entrar desde otro
    // dispositivo no aparecía aquí nunca. `microtask` porque `initState` no
    // puede esperar y no debe tocar providers durante la construcción.
    Future<void>.microtask(
      () =>
          ref.read(sessionControllerProvider.notifier).refreshActiveSessions(),
    );
    // Cada apertura relee el ajuste: otra sesión pudo cambiarlo.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) {
        _retryHistory();
      }
    });
  }

  void _retryHistory() {
    unawaited(
      ref.read(personalizationSettingsControllerProvider.notifier).refresh(),
    );
  }

  void _onToggleHistory(bool enabled) {
    // R10: se anuncia sin mover el foco, antes del `await`.
    unawaited(
      SemanticsService.sendAnnouncement(
        View.of(context),
        AppStrings.privacyUseHistoryAnnouncement(isOn: enabled),
        Directionality.of(context),
      ),
    );
    unawaited(
      ref
          .read(personalizationSettingsControllerProvider.notifier)
          .set(useListeningHistory: enabled),
    );
  }

  @override
  Widget build(BuildContext context) {
    final SessionState state = ref.watch(sessionControllerProvider);
    final SessionController controller = ref.read(
      sessionControllerProvider.notifier,
    );
    final String email = state.user?.email ?? '';
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final bool isDesktop = shell == MeloraShell.desktop;
    final PersonalizationSettingsState personalization = ref.watch(
      personalizationSettingsControllerProvider,
    );
    final bool? useHistory = personalization.useListeningHistory;

    final SettingsRow emailRow = SettingsRow.label(
      label: AppStrings.editProfileEmail,
      subtitle: email.isEmpty ? null : email,
      tag: email.isEmpty
          ? AppStrings.accountAddEmail
          : AppStrings.accountEmailChangePill,
      // D09 (escritorio): «Change» es texto azul, no píldora; móvil 09 sí.
      tagColor: isDesktop ? AppColors.blueLight : AppColors.textSecondary,
      isTagPlainText: isDesktop,
      onTap: () => isDesktop
          ? unawaited(showChangeEmailDialog(context))
          : context.push(Routes.settingsSection('change-email')),
    );
    final SettingsRow passwordRow = SettingsRow.navigable(
      label: AppStrings.accountChangePassword,
      onTap: () => isDesktop
          ? unawaited(showChangePasswordDialog(context))
          : context.push(Routes.settingsSection('change-password')),
    );
    // D-328.8: visible y atenuada; pulsarla no hace nada.
    final SettingsRow twoFactorRow = SettingsRow.label(
      label: AppStrings.accountTwoFactor,
      tag: AppStrings.accountComingSoon,
      tagColor: AppColors.textMuted,
      isDimmed: true,
    );
    // Se observa el estado para repintar; `isActive` compara con el reloj.
    final DateTime? privateEndsAt = ref
        .watch(privateSessionControllerProvider)
        .endsAt;
    final bool isPrivateSessionActive = ref
        .read(privateSessionControllerProvider.notifier)
        .isActive;
    final SettingsRow privateSessionRow = SettingsRow.toggle(
      label: AppStrings.privacyPrivateSession,
      subtitle: isPrivateSessionActive
          ? AppStrings.privacyPrivateSessionOnSub(_clockTime(privateEndsAt!))
          : AppStrings.privacyPrivateSessionOffSub,
      toggleValue: isPrivateSessionActive,
      onToggleChanged: _onTogglePrivateSession,
    );
    final SettingsRow signOutAllRow = SettingsRow.label(
      label: _signingOutAll
          ? AppStrings.accountSigningOutAll
          : AppStrings.accountSignOutAll,
      subtitle: AppStrings.accountSignOutAllSub,
      labelColor: AppColors.error,
      onTap: () => _confirmSignOutEverywhere(controller),
    );
    final SettingsRow useHistoryRow = SettingsRow.toggle(
      label: AppStrings.accountUseHistory,
      // Mientras espera no afirma valor (R6/R7), pero dice que espera.
      subtitle: useHistory == null && !personalization.hasReadFailed
          ? AppStrings.privacyUseHistoryLoading
          : AppStrings.accountUseHistorySub,
      toggleValue: useHistory ?? false,
      onToggleChanged: useHistory == null ? null : _onToggleHistory,
    );
    final Widget privacyGroup = SettingsGroup(
      shell: shell,
      title: AppStrings.profilePrivacy,
      rows: <SettingsRow>[
        privateSessionRow,
        useHistoryRow,
        if (personalization.hasReadFailed)
          SettingsRow.navigable(
            label: AppStrings.privacyUseHistoryRetry,
            onTap: _retryHistory,
          ),
      ],
    );

    return SubPage(
      title: AppStrings.profileAccount,
      children: <Widget>[
        _AccountHero(
          user: state.user,
          isDesktop: isDesktop,
          serverHost: Uri.tryParse(state.server?.url ?? '')?.host,
          onEdit: () => showEditProfile(context),
        ),
        if (isDesktop) ...<Widget>[
          SettingsGroup(
            shell: shell,
            title: AppStrings.desktopSettingsAccount,
            rows: <SettingsRow>[emailRow],
          ),
          SettingsGroup(
            shell: shell,
            title: AppStrings.accountSecurity,
            rows: <SettingsRow>[passwordRow, twoFactorRow, signOutAllRow],
          ),
        ] else
          SettingsGroup(
            shell: shell,
            title: AppStrings.accountSignIn,
            rows: <SettingsRow>[emailRow, passwordRow, twoFactorRow],
          ),
        privacyGroup,
        // R4: la marca queda hasta la siguiente pulsación; no es sólo un toast.
        if (personalization.hasWriteFailed)
          StatusBanner(
            color: AppColors.error,
            icon: Icons.error_outline,
            title: personalization.isWriteOutcomeUnknown
                ? AppStrings.privacyUseHistoryOutcomeUnknown
                : AppStrings.privacyUseHistorySaveFailed,
            announce: true,
          ),
        if (personalization.hasReadFailed)
          StatusBanner(
            color: AppColors.error,
            icon: Icons.error_outline,
            title: AppStrings.privacyUseHistoryLoadFailed,
            announce: true,
          ),
        SettingsGroup(
          shell: shell,
          title: AppStrings.accountSessions,
          rows: <SettingsRow>[
            for (int i = 0; i < state.activeSessions.length; i++)
              _sessionRow(ref, controller, state.activeSessions[i], i),
          ],
        ),
        // R4: si el servidor no confirmó, la marca queda hasta el siguiente
        // intento; no es un toast que se va.
        if (_signOutAllFailed)
          StatusBanner(
            color: AppColors.error,
            icon: Icons.error_outline,
            title: AppStrings.accountSignOutAllFailed,
            announce: true,
          ),
        // D09 la mete en «Security»; en móvil (09) es su propia tarjeta.
        if (!isDesktop)
          SubPageAction(
            label: _signingOutAll
                ? AppStrings.accountSigningOutAll
                : AppStrings.accountSignOutAll,
            style: SubPageActionStyle.destructive,
            onPressed: () => _confirmSignOutEverywhere(controller),
          ),
      ],
    );
  }

  void _confirmSignOutEverywhere(SessionController controller) {
    if (_signingOutAll) {
      return;
    }
    unawaited(
      runAfterUnsentListensWarning(
        context: context,
        ref: ref,
        title: AppStrings.unsentListensSignOutEverywhereTitle,
        confirmLabel: AppStrings.unsentListensSignOutAnyway,
        action: () => _signOutEverywhere(controller),
      ),
    );
  }

  void _onTogglePrivateSession(bool enabled) {
    // R10: se anuncia sin mover el foco; el cambio de estado es síncrono.
    unawaited(
      SemanticsService.sendAnnouncement(
        View.of(context),
        AppStrings.privacyPrivateSessionAnnouncement(isOn: enabled),
        Directionality.of(context),
      ),
    );
    final PrivateSessionController privateSession = ref.read(
      privateSessionControllerProvider.notifier,
    );
    enabled ? privateSession.activate() : privateSession.deactivate();
  }

  static String _clockTime(DateTime instant) {
    final DateTime local = instant.toLocal();
    final String hours = local.hour.toString().padLeft(2, '0');
    final String minutes = local.minute.toString().padLeft(2, '0');
    return '$hours:$minutes';
  }

  bool _signingOutAll = false;
  bool _signOutAllFailed = false;

  /// Sin tope: aquí importa el resultado. Mientras espera, el control muestra su
  /// estado ocupado (R1, R7); sólo se sale si el servidor confirmó (o la sesión
  /// ya estaba muerta), y si no, se queda dentro con la marca de fallo.
  Future<void> _signOutEverywhere(SessionController controller) async {
    setState(() {
      _signingOutAll = true;
      _signOutAllFailed = false;
    });
    final bool signedOut;
    try {
      signedOut = await controller.revokeAllSessions();
    } catch (_) {
      // Un fallo inesperado no puede dejar el control ocupado para siempre.
      if (mounted) {
        setState(() {
          _signingOutAll = false;
          _signOutAllFailed = true;
        });
      }
      return;
    }
    if (!mounted) {
      return;
    }
    if (signedOut) {
      context.go(Routes.login);
      return;
    }
    setState(() {
      _signingOutAll = false;
      _signOutAllFailed = true;
    });
  }

  SettingsRow _sessionRow(
    WidgetRef ref,
    SessionController controller,
    Session session,
    int index,
  ) {
    final Duration sinceLastSeen = DateTime.now().toUtc().difference(
      session.lastSeenAt,
    );
    return SettingsRow.label(
      // D-109: una sesión que no se identificó se nombra por eso, no por el
      // `Unknown device` del servidor, que suena a detalle que falta en vez de
      // a «quien entró no era la app».
      label: session.identifiedItself
          ? session.deviceName
          : AppStrings.accountSessionUnidentified,
      subtitle: session.identifiedItself
          ? AppStrings.accountSessionSub(session.platform, sinceLastSeen)
          : AppStrings.accountSessionUnidentifiedSub(sinceLastSeen),
      leadingInitials: _initialsOf(session.platform),
      leadingGradient: AppGradients.cover(
        _gradientKeys[index % _gradientKeys.length],
      ),
      tag: session.isCurrent ? AppStrings.accountCurrent : null,
      tagColor: AppColors.success,
      onTap: session.isCurrent
          ? null
          : () async {
              final bool revoked = await controller.revokeSession(session.id);
              // CF-17: con 401 la raiz ya desmonto esta pantalla.
              if (!mounted) {
                return;
              }
              ref
                  .read(toastControllerProvider.notifier)
                  .show(
                    revoked
                        ? AppStrings.accountSessionRevoked
                        : AppStrings.accountSessionRevokeFailed,
                  );
            },
    );
  }

  static String _initialsOf(String platform) =>
      platform.length < 2 ? platform : platform.substring(0, 2).toUpperCase();
}

/// Cabecera de «Your account» (M09, D09): avatar, nombre, rol y «Edit».
class _AccountHero extends StatelessWidget {
  const _AccountHero({
    required this.user,
    required this.isDesktop,
    required this.serverHost,
    required this.onEdit,
  });

  final User? user;
  final bool isDesktop;

  /// Sólo el host del servidor conectado; D09 lo muestra junto al rol en
  /// escritorio y el 09 móvil sólo muestra el rol.
  final String? serverHost;
  final VoidCallback onEdit;

  @override
  Widget build(BuildContext context) {
    final String name = user == null
        ? ''
        : (user!.displayName.isNotEmpty ? user!.displayName : user!.username);
    return Container(
      padding: EdgeInsets.all(isDesktop ? 20 : 16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Row(
        children: <Widget>[
          CurrentUserAvatar(name: name, size: isDesktop ? 62 : 56),
          const SizedBox(width: 15),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  name,
                  style: AppTypography.sheetTitle.copyWith(
                    fontSize: isDesktop ? 20 : 18,
                    letterSpacing: -0.5,
                  ),
                ),
                if (user != null) ...<Widget>[
                  const SizedBox(height: 4),
                  Text(
                    isDesktop && serverHost != null && serverHost!.isNotEmpty
                        ? '${AppStrings.roleLabel(user!.role)} · $serverHost'
                        : AppStrings.roleLabel(user!.role),
                    style: AppTypography.caption,
                  ),
                ],
              ],
            ),
          ),
          Semantics(
            button: true,
            enabled: true,
            excludeSemantics: true,
            label: isDesktop
                ? AppStrings.profileEditProfile
                : AppStrings.accountEditPill,
            onTap: onEdit,
            child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: onEdit,
            child: Container(
              height: 36,
              padding: const EdgeInsets.symmetric(horizontal: 13),
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: AppColors.ghostFill,
                borderRadius: BorderRadius.circular(99),
              ),
              child: Text(
                isDesktop
                    ? AppStrings.profileEditProfile
                    : AppStrings.accountEditPill,
                style: AppTypography.buttonSmall.copyWith(
                  fontSize: 11.5,
                  color: AppColors.textSecondary,
                ),
              ),
            ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Appearance (M:L1230-1238): tema, idioma y movimiento reducido.
class _AppearanceView extends ConsumerWidget {
  const _AppearanceView();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Map<Preference, bool> prefs = ref.watch(
      preferencesControllerProvider,
    );

    return SubPage(
      title: AppStrings.profileAppearance,
      lead: AppStrings.appearanceLead,
      children: <Widget>[
        const _ThemeModePicker(),
        const SizedBox(height: 16),
        const _LanguagePicker(),
        const SizedBox(height: 16),
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            SettingsRow.toggle(
              label: AppStrings.appearanceReducedMotion,
              subtitle: AppStrings.appearanceReducedMotionSub,
              toggleValue: prefs[Preference.reducedMotion]!,
              onToggleChanged: (_) => ref
                  .read(preferencesControllerProvider.notifier)
                  .toggle(Preference.reducedMotion),
            ),
          ],
        ),
      ],
    );
  }
}

/// Selector de tema de tres opciones (D-408.1). El modo cambia en el mismo
/// fotograma que el toque: la chip activa y toda la app se repintan a la vez,
/// sin esperar al guardado.
class _ThemeModePicker extends ConsumerWidget {
  const _ThemeModePicker();

  static const List<AppThemeMode> _modes = <AppThemeMode>[
    AppThemeMode.dark,
    AppThemeMode.light,
    AppThemeMode.system,
  ];

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AppThemeMode mode = ref.watch(themeModeProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(AppStrings.appearanceTheme, style: AppTypography.rowTitle),
        const SizedBox(height: 10),
        FilterChips(
          shell: ref.watch(meloraShellProvider),
          labels: <String>[for (final AppThemeMode m in _modes) themeModeLabel(m)],
          selectedIndex: _modes.indexOf(mode),
          onSelected: (int index) => ref
              .read(preferencesControllerProvider.notifier)
              .setThemeMode(_modes[index]),
        ),
      ],
    );
  }
}

/// Selector de idioma, con el mismo patrón que el de tema. El hint dice que la
/// traducción al español está a medias, porque es verdad.
class _LanguagePicker extends ConsumerWidget {
  const _LanguagePicker();

  static const List<AppLanguage> _languages = <AppLanguage>[
    AppLanguage.system,
    AppLanguage.english,
    AppLanguage.spanish,
  ];

  static String _label(AppLanguage language) => switch (language) {
    AppLanguage.system => AppStrings.appearanceThemeSystem,
    AppLanguage.english => AppStrings.settingsLanguageEnglish,
    AppLanguage.spanish => AppStrings.settingsLanguageSpanish,
  };

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AppLanguage language = ref.watch(languageProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(AppStrings.settingsLanguage, style: AppTypography.rowTitle),
        const SizedBox(height: 10),
        FilterChips(
          shell: ref.watch(meloraShellProvider),
          labels: <String>[for (final AppLanguage l in _languages) _label(l)],
          selectedIndex: _languages.indexOf(language),
          onSelected: (int index) => ref
              .read(preferencesControllerProvider.notifier)
              .setLanguage(_languages[index]),
        ),
        const SizedBox(height: 8),
        Text(AppStrings.settingsLanguageHint, style: AppTypography.caption),
      ],
    );
  }
}

/// Notifications (M:L1239-1246) sin avisos de lanzamientos (`D-12`).
class _NotificationsView extends ConsumerWidget {
  const _NotificationsView();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Map<Preference, bool> prefs = ref.watch(
      preferencesControllerProvider,
    );
    final PreferencesController preferences = ref.read(
      preferencesControllerProvider.notifier,
    );

    return SubPage(
      title: AppStrings.profileNotifications,
      lead: AppStrings.notificationsLead,
      children: <Widget>[
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            SettingsRow.toggle(
              label: AppStrings.notificationsDownloadFinished,
              subtitle: AppStrings.notificationsDownloadFinishedSub,
              toggleValue: prefs[Preference.notifyDownloadFinished]!,
              onToggleChanged: (_) =>
                  preferences.toggle(Preference.notifyDownloadFinished),
            ),
            SettingsRow.toggle(
              label: AppStrings.notificationsServerProblems,
              subtitle: AppStrings.notificationsServerProblemsSub,
              toggleValue: prefs[Preference.notifyServerProblems]!,
              onToggleChanged: (_) =>
                  preferences.toggle(Preference.notifyServerProblems),
            ),
          ],
        ),
      ],
    );
  }
}

/// Privacy (M:L1247-1254) sin "Share what I play" (`D-46`), y con el aviso
/// de `D-45`: en una instancia self-hosted, los administradores ven quién
/// pidió cada descarga, y eso se dice claramente.
class _PrivacyView extends ConsumerStatefulWidget {
  const _PrivacyView();

  @override
  ConsumerState<_PrivacyView> createState() => _PrivacyViewState();
}

class _PrivacyViewState extends ConsumerState<_PrivacyView> {
  @override
  void initState() {
    super.initState();
    // Cada apertura relee: otra sesión pudo cambiar el ajuste. Fuera del
    // montaje, porque el controlador asigna `state`.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) {
        unawaited(
          ref
              .read(personalizationSettingsControllerProvider.notifier)
              .refresh(),
        );
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final PersonalizationSettingsState personalization = ref.watch(
      personalizationSettingsControllerProvider,
    );
    final bool? useHistory = personalization.useListeningHistory;
    // Se observa el estado para repintar; `isActive` compara con el reloj.
    final DateTime? endsAt = ref.watch(privateSessionControllerProvider).endsAt;
    final PrivateSessionController privateSession = ref.read(
      privateSessionControllerProvider.notifier,
    );
    final bool isPrivateSessionActive = privateSession.isActive;

    return SubPage(
      title: AppStrings.profilePrivacy,
      lead: AppStrings.privacyLead,
      children: <Widget>[
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            SettingsRow.toggle(
              label: AppStrings.privacyPrivateSession,
              subtitle: isPrivateSessionActive
                  ? AppStrings.privacyPrivateSessionOnSub(_clockTime(endsAt!))
                  : AppStrings.privacyPrivateSessionOffSub,
              toggleValue: isPrivateSessionActive,
              onToggleChanged: (bool enabled) => enabled
                  ? privateSession.activate()
                  : privateSession.deactivate(),
            ),
            SettingsRow.toggle(
              label: AppStrings.privacyUseHistory,
              // Mientras espera no afirma valor (R6/R7), pero dice que espera.
              subtitle: useHistory == null && !personalization.hasReadFailed
                  ? AppStrings.privacyUseHistoryLoading
                  : null,
              // Sin valor confirmado: atenuado y sin pulsar, no afirma nada.
              toggleValue: useHistory ?? false,
              onToggleChanged: useHistory == null ? null : _onToggle,
            ),
            if (personalization.hasReadFailed)
              SettingsRow.navigable(
                label: AppStrings.privacyUseHistoryRetry,
                onTap: _retry,
              ),
            const SettingsRow.label(
              label: AppStrings.privacyAdminNotice,
              subtitle: AppStrings.profilePrivacyAttributionNotice,
            ),
          ],
        ),
        // R4: la marca queda hasta la siguiente pulsación; no es sólo un toast.
        if (personalization.hasWriteFailed)
          StatusBanner(
            color: AppColors.error,
            icon: Icons.error_outline,
            title: personalization.isWriteOutcomeUnknown
                ? AppStrings.privacyUseHistoryOutcomeUnknown
                : AppStrings.privacyUseHistorySaveFailed,
            announce: true,
          ),
        if (personalization.hasReadFailed)
          StatusBanner(
            color: AppColors.error,
            icon: Icons.error_outline,
            title: AppStrings.privacyUseHistoryLoadFailed,
            announce: true,
          ),
      ],
    );
  }

  void _retry() {
    unawaited(
      ref.read(personalizationSettingsControllerProvider.notifier).refresh(),
    );
  }

  void _onToggle(bool enabled) {
    // R10: se anuncia sin mover el foco, antes del `await`.
    unawaited(
      SemanticsService.sendAnnouncement(
        View.of(context),
        AppStrings.privacyUseHistoryAnnouncement(isOn: enabled),
        Directionality.of(context),
      ),
    );
    unawaited(
      ref
          .read(personalizationSettingsControllerProvider.notifier)
          .set(useListeningHistory: enabled),
    );
  }

  String _clockTime(DateTime instant) {
    final DateTime local = instant.toLocal();
    final String hours = local.hour.toString().padLeft(2, '0');
    final String minutes = local.minute.toString().padLeft(2, '0');
    return '$hours:$minutes';
  }
}

/// Help and about (M:L1264-1267). Las licencias abren la página real de
/// Flutter con las licencias de todas las dependencias.
class _HelpView extends ConsumerWidget {
  const _HelpView();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final ServerInfo? server = ref.watch(sessionControllerProvider).server;

    return SubPage(
      title: AppStrings.profileHelp,
      lead: AppStrings.helpLead,
      children: <Widget>[
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            if (server?.serverVersion != null)
              SettingsRow.value(
                label: AppStrings.helpServerVersion,
                value: server!.serverVersion,
              ),
            SettingsRow.navigable(
              label: AppStrings.helpLicenses,
              onTap: () => showLicensePage(
                context: context,
                applicationName: AppStrings.appName,
              ),
            ),
          ],
        ),
      ],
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

    return SubPage(
      title: AppStrings.settingsDemoStates,
      lead: AppStrings.settingsDemoStatesHint,
      children: <Widget>[
        _sectionStateGroup(
          AppStrings.demoHomeTitle,
          flags.homeState,
          controller.setHomeState,
        ),
        _sectionStateGroup(
          AppStrings.demoSearchTitle,
          flags.searchState,
          controller.setSearchState,
        ),
        _sectionStateGroup(
          AppStrings.demoLibraryTitle,
          flags.libraryState,
          controller.setLibraryState,
        ),
        SubPageAction(
          label: AppStrings.demoReset,
          style: SubPageActionStyle.destructiveSoft,
          onPressed: controller.resetAll,
        ),
      ],
    );
  }

  Widget _sectionStateGroup(
    String title,
    SectionLoadState current,
    ValueChanged<SectionLoadState> onSelected,
  ) {
    return SettingsGroup(
      shell: MeloraShell.mobile,
      title: title,
      rows: <SettingsRow>[
        for (final SectionLoadState state in SectionLoadState.values)
          _choice(
            label: state.name,
            isActive: current == state,
            onTap: () => onSelected(state),
          ),
      ],
    );
  }

  SettingsRow _choice({
    required String label,
    required bool isActive,
    required VoidCallback onTap,
  }) {
    return SettingsRow.label(
      label: label,
      tag: isActive ? AppStrings.demoActive : null,
      tagColor: AppColors.blueLight,
      onTap: onTap,
    );
  }
}
