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
/// - La línea bajo el nombre y las cifras de la tarjeta del servidor no
///   enseñan "12,480 tracks" a cualquiera: son **estadísticas de instancia**
///   y solo las ve quien puede leer los ajustes del servidor (`D-03`,
///   `m0-client-architecture.md` §9.2). El resto ve la versión y sus propias
///   sesiones.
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
import '../../domain/admin.dart';
import '../../domain/download.dart';
import '../../domain/lastfm.dart';
import '../../domain/session.dart';
import '../../domain/track.dart';
import '../../domain/user.dart';
import '../../state/admin_controller.dart';
import '../../state/admin_downloads_queue.dart';
import '../../state/admin_users.dart';
import '../../state/lastfm_controller.dart';
import '../../state/library_saves_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/user_avatar.dart';
import '../common/page_layout.dart';
import '../common/unsent_listens_warning.dart';
import 'sub_page.dart';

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
    final bool canReadInstanceStats = session.permissions.contains(
      Permission.serverSettingsRead,
    );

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
              _ServerCard(
                server: session.server!,
                sessionCount: session.activeSessions.length,
                showInstanceStats: canReadInstanceStats,
              ),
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
              value: AppStrings.appearanceThemeDark,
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
    permissions.contains(Permission.downloadsQueueRead);

/// Trabajos de la cola global que siguen vivos. Lee el estado **global** de
/// la pista, no el proyectado: solo se usa en vistas administrativas, que
/// tienen permiso para ver la cola de todos (`D-45`).
int countLiveJobs(
  List<DownloadRequest> queue,
  Map<String, Availability> globalAvailability,
) => queue
    .where((DownloadRequest r) => isLiveJob(globalAvailability[r.trackId]))
    .length;

bool isLiveJob(Availability? availability) =>
    availability == Availability.downloading ||
    availability == Availability.matching ||
    availability == Availability.queued;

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

/// Tarjeta del servidor (M:L469-483): host, píldora "Online" y tres cifras.
class _ServerCard extends ConsumerWidget {
  const _ServerCard({
    required this.server,
    required this.sessionCount,
    required this.showInstanceStats,
  });

  final ServerInfo server;
  final int sessionCount;
  final bool showInstanceStats;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final List<(String, String)> stats = serverStats(
      ref,
      server: server,
      sessionCount: sessionCount,
      showInstanceStats: showInstanceStats,
    );

    return Container(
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
                child: Text(
                  serverHost(server.url),
                  style: AppTypography.cardTitle.copyWith(fontSize: 14),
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
                      decoration: const BoxDecoration(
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
          Row(
            children: <Widget>[
              for (int i = 0; i < stats.length; i++) ...<Widget>[
                if (i != 0) const SizedBox(width: 22),
                Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      stats[i].$1,
                      style: AppTypography.sectionTitle.copyWith(
                        fontSize: 17,
                        fontWeight: FontWeight.w800,
                        letterSpacing: 0,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      stats[i].$2,
                      style: AppTypography.caption.copyWith(fontSize: 11.5),
                    ),
                  ],
                ),
              ],
            ],
          ),
        ],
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

/// Subtítulo de «Server download queue»: el número real de trabajos vivos del
/// mismo `GET` que la pantalla, o una frase neutra mientras carga o si falla.
String queueEntrySubtitle(WidgetRef ref) {
  final AdminDownloadsQueueResult? result = ref
      .watch(adminDownloadsQueueProvider)
      .value;
  if (result is! AdminDownloadsQueueLoaded) {
    return AppStrings.adminQueueEntryUnknown;
  }
  final int liveJobs = result.queue.stats.liveJobs;
  return liveJobs == 0
      ? AppStrings.adminQueueIdle
      : AppStrings.adminQueueSub(liveJobs);
}

/// Bloque ámbar de administración (M:L484-506).
class _AdminCard extends ConsumerWidget {
  const _AdminCard();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminState admin = ref.watch(adminControllerProvider);
    final int configured = admin.providers
        .where((ProviderStatus p) => p.state == ProviderConfigState.configured)
        .length;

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
          _AdminRow(
            icon: Icons.storage_rounded,
            label: AppStrings.adminStorageTitle,
            subtitle: AppStrings.adminStorageSub(admin.storage),
            onTap: () => context.push(Routes.adminSection('storage')),
          ),
          _AdminRow(
            icon: Icons.swap_horiz_rounded,
            label: AppStrings.adminSourcesTitle,
            subtitle: AppStrings.adminSourcesSub(
              configured,
              admin.providers.length,
            ),
            onTap: () => context.push(Routes.adminSection('providers')),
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
  });

  final IconData icon;
  final String label;
  final String subtitle;
  final VoidCallback onTap;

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
                  ],
                ),
              ),
              const Icon(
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

/// Cifras de la tarjeta del servidor, como pares (valor, rótulo).
///
/// Las de instancia ("12,480 tracks · 186 albums · 1.2 TB") solo las ve quien
/// puede leer los ajustes del servidor (`D-03`, §9.2); el resto ve la versión
/// y sus propias sesiones. La comparten el perfil móvil y los ajustes de
/// escritorio.
List<(String, String)> serverStats(
  WidgetRef ref, {
  required ServerInfo server,
  required int sessionCount,
  required bool showInstanceStats,
}) {
  if (showInstanceStats) {
    final StorageStats storage = ref.watch(adminControllerProvider).storage;
    return <(String, String)>[
      (
        AppStrings.compactCount(storage.trackCount),
        AppStrings.profileStatTracks,
      ),
      (
        AppStrings.compactCount(storage.albumCount),
        AppStrings.profileStatAlbums,
      ),
      (
        AppStrings.adminStorageBytes(storage.audioBytes + storage.artworkBytes),
        AppStrings.profileStatOnDisk,
      ),
    ];
  }
  return <(String, String)>[
    if (server.serverVersion != null)
      (server.serverVersion!, AppStrings.profileStatVersion),
    ('$sessionCount', AppStrings.profileStatDevices),
  ];
}
