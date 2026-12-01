/// Perfil del móvil, copiado del prototipo (M:L460-520): avatar y nombre,
/// tarjeta del servidor, bloque de administración y la lista de accesos.
///
/// `D-05` y `D-20`: el bloque de **Administración** solo se muestra si el
/// usuario tiene permisos administrativos. Y conviene tenerlo claro: eso es
/// **una decisión de UX, no una medida de seguridad**. MeloraServer valida el
/// permiso en cada petición administrativa por su cuenta; esconder la entrada
/// aquí no protege nada, solo evita enseñar una puerta que no se puede abrir.
///
/// Diferencias con el prototipo, por decisión:
/// - Las cifras de la tarjeta del servidor las ve cualquier usuario (D-357.3,
///   M24b) y salen de `GET /server/stats`, no del mock de administración.
/// - No existe "This device": su contenido eran copias offline y caché del
///   móvil, fuera de v1 (`D-04`).
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_downloads_queue_repository.dart';
import '../../data/api/admin_users_repository.dart';
import '../../data/api/server_storage_repository.dart';
import '../../domain/lastfm.dart';
import '../../domain/session.dart';
import '../../domain/user.dart';
import '../../state/admin_downloads_queue.dart';
import '../../state/admin_duplicates.dart';
import '../../state/admin_users.dart';
import '../../state/lastfm_controller.dart';
import '../../state/library_saves_controller.dart';
import '../../state/preferences_controller.dart';
import '../../data/api/server_settings_repository.dart';
import '../../state/server_settings_providers.dart';
import '../../state/server_stats_provider.dart';
import '../../state/server_storage_providers.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/user_avatar.dart';
import '../admin/server_admin_entries.dart';
import '../common/page_layout.dart';
import '../common/unsent_listens_warning.dart';
import 'server_figures.dart';
import 'sub_page.dart';

/// Texto del modo de tema para filas y selector: una sola fuente, para que la
/// fila de Apariencia nunca diga un tema distinto del activo.
String themeModeLabel(AppThemeMode mode) => switch (mode) {
  AppThemeMode.dark => AppStrings.appearanceThemeDark,
  AppThemeMode.light => AppStrings.appearanceThemeLight,
  AppThemeMode.system => AppStrings.appearanceThemeSystem,
};

class ProfileScreen extends ConsumerStatefulWidget {
  const ProfileScreen({super.key});

  @override
  ConsumerState<ProfileScreen> createState() => _ProfileScreenState();
}

class _ProfileScreenState extends ConsumerState<ProfileScreen> {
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
    // La cifra del resumen del servidor, no la del set local; null hasta que
    // llega.
    final int? likedCount = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) => saves.summary?.likedTracks,
      ),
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

    final User? user = session.user;
    final bool canAdminister = canAdministerInstance(session.permissions);

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: ListView(
          padding: const EdgeInsets.fromLTRB(
            pageSideGap,
            pageTopGap,
            pageSideGap,
            pageBottomGap,
          ),
          children: <Widget>[
            _ProfileHeader(user: user, likedCount: likedCount),
            const SizedBox(height: 22),
            if (session.server != null) ...<Widget>[
              _ServerCard(server: session.server!),
              const SizedBox(height: 22),
            ],
            if (canAdminister) ...<Widget>[
              const _AdminCard(),
              const SizedBox(height: 22),
            ],
            _ProfileRow(
              icon: Icons.edit_outlined,
              color: AppColors.blueLight,
              label: AppStrings.profileEditProfile,
              onTap: () => context.push(Routes.settingsSection('profile')),
            ),
            _ProfileRow(
              icon: Icons.shield_outlined,
              color: AppColors.success,
              label: AppStrings.profileAccount,
              onTap: () => context.push(Routes.settingsSection('account')),
            ),
            _ProfileRow(
              icon: Icons.contrast_rounded,
              color: AppColors.violetLight,
              label: AppStrings.profileAppearance,
              value: themeModeLabel(ref.watch(themeModeProvider)),
              onTap: () => context.push(Routes.settingsSection('appearance')),
            ),
            _ProfileRow(
              icon: Icons.notifications_none_rounded,
              color: AppColors.warningLight,
              label: AppStrings.profileNotifications,
              onTap: () =>
                  context.push(Routes.settingsSection('notifications')),
            ),
            _ProfileRow(
              icon: Icons.lock_outline_rounded,
              color: AppColors.pinkLight,
              label: AppStrings.profilePrivacy,
              onTap: () => context.push(Routes.settingsSection('privacy')),
            ),
            _ProfileRow(
              text: 'fm',
              color: AppColors.errorLight,
              label: AppStrings.lastFmTitle,
              value: lastFmValue,
              onTap: () => context.push(Routes.settingsLinkedAccountsLastFm),
            ),
            _ProfileRow(
              icon: Icons.settings_outlined,
              color: AppColors.textSecondary,
              label: AppStrings.navSettings,
              onTap: () => context.push(Routes.settings),
            ),
            if (session.server != null)
              _ProfileRow(
                icon: Icons.swap_horiz_rounded,
                color: AppColors.success,
                label: AppStrings.profileServer,
                value: serverHost(session.server!.url),
                onTap: () => _showServerSheet(context, ref, session.server!),
              ),
            _ProfileRow(
              text: '?',
              color: AppColors.textSecondary,
              label: AppStrings.profileHelp,
              onTap: () => context.push(Routes.settingsSection('help')),
            ),
          ],
        ),
      ),
    );
  }

  void _showServerSheet(
    BuildContext context,
    WidgetRef ref,
    ServerInfo server,
  ) {
    showMeloraSheet<void>(
      context: context,
      title: serverHost(server.url),
      subtitle: server.serverVersion == null
          ? null
          : AppStrings.profileServerVersion(server.serverVersion!),
      children: <Widget>[
        SheetRow(
          title: AppStrings.profileChangeServer,
          subtitle: AppStrings.profileChangeServerSub,
          destructive: true,
          onTap: () {
            closeMeloraSheet(context);
            // CF-17: con la sesion ya muerta, el 401 del `logout` hace que la
            // raiz lleve al login y desmonte Perfil; el router se captura antes
            // para ir a la conexion igualmente, o el usuario se queda en el
            // login sin servidor.
            final GoRouter router = GoRouter.of(context);
            unawaited(
              runAfterUnsentListensWarning(
                context: context,
                ref: ref,
                title: AppStrings.unsentListensChangeServerTitle,
                confirmLabel: AppStrings.unsentListensChangeServerAnyway,
                action: () async {
                  // D-297: el cierre puede esperar hasta 2 s al servidor; el
                  // aviso responde al instante (R1). `changeServer` lo retira
                  // al limpiar.
                  ref
                      .read(toastControllerProvider.notifier)
                      .show(AppStrings.profileChangingServer);
                  // Esperar antes de navegar: ver el comentario equivalente en
                  // `login_screen.dart`.
                  await ref
                      .read(sessionControllerProvider.notifier)
                      .changeServer();
                  router.go(Routes.connect);
                },
              ),
            );
          },
        ),
      ],
    );
  }
}

/// Mismo criterio que la pantalla de administración: cualquiera de los
/// permisos administrativos da acceso al bloque.
bool canAdministerInstance(Set<Permission> permissions) =>
    permissions.contains(Permission.usersRead) ||
    permissions.contains(Permission.serverSettingsRead) ||
    permissions.contains(Permission.serverStatusRead) ||
    permissions.contains(Permission.downloadsQueueRead);

/// `https://music.melora.io` → `music.melora.io`, como lo escribe el prototipo.
String serverHost(String url) =>
    Uri.tryParse(url)?.host.isNotEmpty == true ? Uri.parse(url).host : url;

/// Avatar de 68 px con la inicial, nombre y la línea de antigüedad
/// (M:L462-468).
class _ProfileHeader extends StatelessWidget {
  const _ProfileHeader({required this.user, required this.likedCount});

  final User? user;
  final int? likedCount;

  @override
  Widget build(BuildContext context) {
    final User? value = user;
    final String name = value?.displayName ?? '';
    return Row(
      children: <Widget>[
        CurrentUserAvatar(name: name, size: 68),
        const SizedBox(width: 15),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                name,
                style: AppTypography.mixTitle.copyWith(letterSpacing: -0.7),
              ),
              const SizedBox(height: 5),
              if (value != null)
                Text(
                  AppStrings.profileMeta(value.memberSince.year, likedCount),
                  style: AppTypography.caption.copyWith(fontSize: 13),
                ),
            ],
          ),
        ),
      ],
    );
  }
}

/// Tarjeta del servidor (M:L469-483, maquetas M24b 01a-01e): host con la
/// versión debajo, píldora "Online" y tres cifras reales de `/server/stats`.
/// Con error, toda la tarjeta reintenta al tocarla.
class _ServerCard extends ConsumerWidget {
  const _ServerCard({required this.server});

  final ServerInfo server;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final ServerCardView view = buildServerCardView(
      ref.watch(serverStatsProvider),
      isDesktop: false,
    );
    final bool hasFailed = view.phase == ServerCardPhase.failed;

    final Widget card = Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      serverHost(server.url),
                      style: AppTypography.cardTitle.copyWith(fontSize: 14),
                    ),
                    const SizedBox(height: 3),
                    if (view.phase == ServerCardPhase.loading)
                      const ExcludeSemantics(
                        child: ServerSkeletonBar(width: 46, height: 11),
                      )
                    else if (view.versionLabel != null)
                      Text(view.versionLabel!, style: AppTypography.caption),
                  ],
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 11,
                  vertical: 6,
                ),
                decoration: BoxDecoration(
                  color: AppColors.tint(AppColors.success, 0.12),
                  borderRadius: BorderRadius.circular(99),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    Container(
                      width: 6,
                      height: 6,
                      decoration: BoxDecoration(
                        color: AppColors.success,
                        shape: BoxShape.circle,
                      ),
                    ),
                    const SizedBox(width: 7),
                    Text(
                      AppStrings.profileOnline,
                      style: AppTypography.chip.copyWith(
                        fontSize: 11.5,
                        color: AppColors.success,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 14),
          ServerFiguresRow(view: view, labelFontSize: 11.5),
          if (hasFailed) ...<Widget>[
            const SizedBox(height: 10),
            Semantics(
              liveRegion: true,
              child: Text.rich(
                TextSpan(
                  style: AppTypography.caption.copyWith(
                    color: AppColors.textSecondary,
                  ),
                  children: <InlineSpan>[
                    const TextSpan(text: '${AppStrings.serverCardFailedMobile} · '),
                    TextSpan(
                      text: AppStrings.serverCardRetryMobile,
                      style: AppTypography.caption.copyWith(
                        color: AppColors.blueLight,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ],
        ],
      ),
    );
    if (!hasFailed) {
      return card;
    }
    return Semantics(
      button: true,
      label: AppStrings.serverCardRetryMobile,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: () => ref.invalidate(serverStatsProvider),
        child: card,
      ),
    );
  }
}

/// Subtítulo de «Users and access»: el número real de cuentas, o una frase
/// neutra mientras carga o si falla (el error se muestra en la propia lista,
/// no en una fila de resumen).
String usersAccessSubtitle(WidgetRef ref) {
  // Sin `users.read` la lista daría 403: ni se pide.
  final bool canReadUsers = ref.watch(
    sessionControllerProvider.select(
      (s) => s.permissions.contains(Permission.usersRead),
    ),
  );
  if (!canReadUsers) {
    return AppStrings.adminUsersSubUnknown;
  }
  final AdminUsersResult? result = ref.watch(adminUsersProvider).value;
  return result is AdminUsersLoaded
      ? AppStrings.adminUsersSub(result.users.length)
      : AppStrings.adminUsersSubUnknown;
}

/// Subtítulo de «Storage»: el libre/total real del disco (el mismo `GET` que
/// la pantalla), «Measuring…» mientras espera y «—» si no se pudo medir. La
/// fila sigue siendo pulsable en los tres casos.
String storageEntrySubtitle(WidgetRef ref) {
  final AsyncValue<ServerStorageReading?> disk = ref.watch(serverDiskProvider);
  if (disk.isLoading) {
    return AppStrings.adminStorageSubLoading;
  }
  final ServerStorageReading? reading = disk.value;
  return reading == null
      ? AppStrings.adminStorageSubUnknown
      : AppStrings.adminStorageSub(reading.freeBytes, reading.totalBytes);
}

/// Si el diario de seguridad pide atención (solo con `server.status.read`).
/// Las filas lo pintan **junto** al subtítulo de la retención, no en su lugar
/// (02b/D02b).
bool serverSettingsNeedsAttention(WidgetRef ref) {
  final Set<Permission> permissions = ref
      .watch(sessionControllerProvider)
      .permissions;
  if (!permissions.contains(Permission.serverStatusRead)) {
    return false;
  }
  final SecurityJournalStatus? journal = ref
      .watch(securityJournalProvider)
      .value;
  return journal != null && journal.needsAttention;
}

/// Subtítulo de «Server settings»: la retención real.
String serverSettingsEntrySubtitle(WidgetRef ref) {
  final AsyncValue<int?> retention = ref.watch(auditRetentionProvider);
  if (retention.isLoading) {
    return AppStrings.settingsEntrySubLoading;
  }
  final int? days = retention.value;
  return days == null
      ? AppStrings.settingsEntrySubUnknown
      : AppStrings.settingsEntrySub(days);
}

/// Subtítulo de «Server download queue»: el número real de trabajos vivos del
/// mismo `GET` que la pantalla, o una frase neutra mientras carga o si falla.
String queueEntrySubtitle(WidgetRef ref) {
  final String? serverUrl = ref.watch(
    sessionControllerProvider.select((s) => s.server?.url),
  );
  final String? userId = ref.watch(
    sessionControllerProvider.select((s) => s.user?.id),
  );
  final AdminQueueReading? reading = ref
      .watch(adminDownloadsQueueProvider)
      .value;
  // Riverpod conserva el valor anterior al recargar: solo vale el sellado con
  // la sesión de ahora.
  final AdminDownloadsQueueResult? result =
      reading != null && reading.isFor(serverUrl, userId)
      ? reading.result
      : null;
  if (result is! AdminDownloadsQueueLoaded) {
    return AppStrings.adminQueueEntryUnknown;
  }
  final int liveJobs = result.queue.stats.liveJobs;
  return liveJobs == 0
      ? AppStrings.adminQueueIdle
      : AppStrings.adminQueueSub(liveJobs);
}

/// Subtítulo de «Duplicates»: «{n} possible duplicates», «No duplicates found»
/// o «—» si no se pudo leer (y mientras carga: nunca «No duplicates found»
/// antes de saberlo). La fila sigue siendo pulsable en todos los casos.
String duplicatesEntrySubtitle(WidgetRef ref) {
  final int? count = ref.watch(duplicatesCountProvider).value;
  if (count == null) {
    return AppStrings.duplicatesEntryUnknown;
  }
  return count == 0
      ? AppStrings.duplicatesEntryNone
      : AppStrings.duplicatesEntrySub(count);
}

/// Bloque ámbar de administración (M:L484-506).
class _AdminCard extends ConsumerWidget {
  const _AdminCard();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Set<Permission> permissions = ref
        .watch(sessionControllerProvider)
        .permissions;
    final List<ServerAdminEntry> visibleEntries = visibleServerAdminEntries(
      permissions,
    );
    final bool canCorrectCatalog = permissions.contains(
      Permission.catalogCorrect,
    );
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        gradient: AppGradients.adminCard,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.tint(AppColors.warning, 0.22)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Expanded(
                child: Text(
                  AppStrings.profileAdminTitle,
                  style: AppTypography.sectionTitle.copyWith(
                    fontSize: 15,
                    fontWeight: FontWeight.w800,
                  ),
                ),
              ),
              const AdminBadge(),
            ],
          ),
          const SizedBox(height: 11),
          Text(
            AppStrings.profileAdminSub,
            style: AppTypography.caption.copyWith(
              height: 1.55,
              color: AppColors.textSecondary,
            ),
          ),
          const SizedBox(height: 11),
          _AdminRow(
            icon: Icons.people_outline_rounded,
            label: AppStrings.adminUsersTitle,
            subtitle: usersAccessSubtitle(ref),
            onTap: () => context.push(Routes.adminSection('users')),
          ),
          _AdminRow(
            icon: Icons.download_rounded,
            label: AppStrings.adminQueueTitle,
            subtitle: queueEntrySubtitle(ref),
            onTap: () => context.push(Routes.adminSection('queue')),
          ),
          for (final ServerAdminEntry entry in visibleEntries) ...<Widget>[
            // «Duplicates» va entre Providers y Server settings (maqueta 01a).
            // Solo móvil: el hub de escritorio lo trae otra pieza (D-364.1).
            if (entry.section == 'settings' && canCorrectCatalog)
              _AdminRow(
                icon: Icons.copy_all_rounded,
                label: AppStrings.duplicatesTitle,
                subtitle: duplicatesEntrySubtitle(ref),
                onTap: () => context.push(Routes.adminSection('duplicates')),
              ),
            _AdminRow(
              icon: entry.icon,
              label: entry.title,
              subtitle: entry.subtitle(ref),
              warning: entry.warning?.call(ref),
              onTap: () => context.push(Routes.adminSection(entry.section)),
            ),
          ],
          // Sin acceso a Server settings no hay entrada ante la que ponerla.
          if (canCorrectCatalog &&
              !visibleEntries.any(
                (ServerAdminEntry entry) => entry.section == 'settings',
              ))
            _AdminRow(
              icon: Icons.copy_all_rounded,
              label: AppStrings.duplicatesTitle,
              subtitle: duplicatesEntrySubtitle(ref),
              onTap: () => context.push(Routes.adminSection('duplicates')),
            ),
          if (ref
              .watch(sessionControllerProvider)
              .permissions
              .contains(Permission.auditRead))
            _AdminRow(
              icon: Icons.history_rounded,
              label: AppStrings.auditTitle,
              subtitle: AppStrings.auditSub,
              onTap: () => context.push(Routes.adminSection('audit')),
            ),
        ],
      ),
    );
  }
}

class _AdminRow extends StatelessWidget {
  const _AdminRow({
    required this.icon,
    required this.label,
    required this.subtitle,
    required this.onTap,
    this.warning,
  });

  final IconData icon;
  final String label;
  final String subtitle;
  final VoidCallback onTap;

  /// Segunda línea ámbar con icono (02b): un aviso que acompaña al subtítulo.
  final String? warning;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(12),
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 52),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 6),
          child: Row(
            children: <Widget>[
              Container(
                width: 32,
                height: 32,
                decoration: BoxDecoration(
                  color: AppColors.tint(AppColors.warning, 0.14),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Icon(icon, size: 16, color: AppColors.warningLight),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      label,
                      style: AppTypography.listTitle.copyWith(fontSize: 14),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      subtitle,
                      style: AppTypography.caption.copyWith(fontSize: 11.5),
                    ),
                    if (warning != null)
                      Padding(
                        padding: const EdgeInsets.only(top: 2),
                        child: Row(
                          children: <Widget>[
                            Icon(
                              Icons.warning_amber_rounded,
                              size: 13,
                              color: AppColors.warningLight,
                            ),
                            const SizedBox(width: 4),
                            Flexible(
                              child: Text(
                                warning!,
                                style: AppTypography.caption.copyWith(
                                  fontSize: 11.5,
                                  color: AppColors.warningLight,
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                  ],
                ),
              ),
              Icon(
                Icons.chevron_right_rounded,
                size: 20,
                color: AppColors.textFaint,
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Fila de la lista del perfil (M:L509-517): icono de 34 px en su color,
/// etiqueta, valor opcional y "›".
class _ProfileRow extends StatelessWidget {
  const _ProfileRow({
    required this.color,
    required this.label,
    required this.onTap,
    this.icon,
    this.text,
    this.value,
  });

  final IconData? icon;

  /// Glifo de texto en lugar de icono ("fm", "?").
  final String? text;
  final Color color;
  final String label;
  final String? value;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(12),
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 56),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 8),
          child: Row(
            children: <Widget>[
              Container(
                width: 34,
                height: 34,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: color == AppColors.textSecondary
                      ? AppColors.ghostFill
                      : AppColors.tint(color, 0.14),
                  borderRadius: BorderRadius.circular(11),
                ),
                child: icon != null
                    ? Icon(icon, size: 17, color: color)
                    : Text(
                        text ?? '',
                        style: AppTypography.cardTitle.copyWith(
                          fontSize: 13,
                          color: color,
                        ),
                      ),
              ),
              const SizedBox(width: 13),
              Expanded(child: Text(label, style: AppTypography.listTitle)),
              if (value != null)
                Text(
                  value!,
                  style: AppTypography.caption.copyWith(
                    fontWeight: FontWeight.w600,
                    color: AppColors.textFaint,
                  ),
                ),
              const SizedBox(width: 8),
              const Icon(
                Icons.chevron_right_rounded,
                size: 20,
                color: Color(0xFF4E5372),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
