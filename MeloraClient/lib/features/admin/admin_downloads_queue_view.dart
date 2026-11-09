/// «Server download queue» en móvil, M24c-1a: marcos 01 (en marcha), 02 (freno
/// automático) y 08 (vacía) de `docs/design/m24c-mobile.html`.
///
/// Solo lectura con datos reales de `GET /admin/downloads/queue`. Los
/// controles de «Queue settings» se pintan con el valor del servidor pero
/// quedan inertes: llegan en M24c-2 (pausa), M24c-3 (concurrencia) y M24c-6
/// (reintento). La fila de cada cuenta no navega hasta M24c-4.
///
/// Se relee al tirar para refrescar y cada [adminQueuePollInterval] mientras
/// la pantalla está abierta (D-345 1a); el tiempo real llega en 1b.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_downloads_queue_repository.dart';
import '../../domain/track.dart';
import '../../state/admin_downloads_queue.dart';
import '../../state/admin_users.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';
import 'admin_user_detail.dart' show adminAvatarGradient;

/// Cada cuánto se relee la cola mientras la pantalla está abierta.
const Duration adminQueuePollInterval = Duration(seconds: 30);

class AdminDownloadsQueueView extends ConsumerStatefulWidget {
  const AdminDownloadsQueueView({super.key});

  @override
  ConsumerState<AdminDownloadsQueueView> createState() =>
      _AdminDownloadsQueueViewState();
}

class _AdminDownloadsQueueViewState
    extends ConsumerState<AdminDownloadsQueueView> {
  Timer? _poll;

  @override
  void initState() {
    super.initState();
    // La entrada del perfil mantiene vivo el proveedor, así que sin esto la
    // pantalla enseñaría una respuesta vieja. Invalidar conserva el valor
    // anterior mientras recarga: sin parpadeo. Solo si ya estaba vivo: en
    // frío el `watch` de `build` ya lo pide.
    if (ref.exists(adminDownloadsQueueProvider)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) {
          ref.invalidate(adminDownloadsQueueProvider);
        }
      });
    }
    _poll = Timer.periodic(adminQueuePollInterval, (_) {
      ref.invalidate(adminDownloadsQueueProvider);
    });
  }

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  Future<void> _refresh() {
    ref.invalidate(adminDownloadsQueueProvider);
    return ref.read(adminDownloadsQueueProvider.future);
  }

  @override
  Widget build(BuildContext context) {
    final AsyncValue<AdminDownloadsQueueResult> async = ref.watch(
      adminDownloadsQueueProvider,
    );
    final AdminDownloadsQueueResult? result = async.value;
    final List<Widget> body = switch (result) {
      null => <Widget>[
        async.hasError
            ? _QueueError(
                message: AppStrings.adminQueueLoadFailed,
                onRetry: _refresh,
              )
            : const _QueueLoading(),
      ],
      AdminDownloadsQueueLoaded(:final AdminDownloadsQueue queue) =>
        _loadedBody(queue),
      AdminDownloadsQueueForbidden() => const <Widget>[
        _QueueError(message: AppStrings.adminQueueForbidden),
      ],
      AdminDownloadsQueueUnavailable() => <Widget>[
        _QueueError(
          message: AppStrings.adminQueueUnavailable,
          onRetry: _refresh,
        ),
      ],
      AdminDownloadsQueueFailure() => <Widget>[
        _QueueError(
          message: AppStrings.adminQueueLoadFailed,
          onRetry: _refresh,
        ),
      ],
    };

    return SubPage(
      title: AppStrings.adminQueueTitle,
      lead: AppStrings.adminQueueLead,
      isAdmin: true,
      onRefresh: _refresh,
      children: body,
    );
  }

  List<Widget> _loadedBody(AdminDownloadsQueue queue) {
    final AdminQueueStats stats = queue.stats;
    return <Widget>[
      if (queue.brake.state != AdminQueueBrakeState.none)
        _BrakeNote(brake: queue.brake),
      SubPageStats(
        stats: <SubPageStat>[
          SubPageStat(
            label: AppStrings.availabilityLabel(
              Availability.downloading,
              MeloraShell.mobile,
            ),
            value: '${stats.downloading}',
            color: AppColors.blueLight,
          ),
          SubPageStat(
            label: AppStrings.availabilityLabel(
              Availability.queued,
              MeloraShell.mobile,
            ),
            value: '${stats.queued}',
            color: AppColors.warningLight,
          ),
          SubPageStat(
            label: AppStrings.adminQueueFailedStat,
            value: '${stats.failed}',
            color: AppColors.errorLight,
          ),
        ],
      ),
      SettingsGroup(
        shell: MeloraShell.mobile,
        title: AppStrings.adminJobsByAccount,
        rows: queue.accounts.isEmpty
            ? const <SettingsRow>[
                SettingsRow.label(
                  label: AppStrings.adminQueueIdle,
                  subtitle: AppStrings.adminQueueIdleSub,
                  labelColor: AppColors.textSecondary,
                ),
              ]
            : <SettingsRow>[
                for (final AdminQueueAccount account in queue.accounts)
                  _accountRow(account),
              ],
      ),
      SettingsGroup(
        shell: MeloraShell.mobile,
        title: AppStrings.adminQueueSettings,
        rows: <SettingsRow>[
          // Sin `onToggleChanged` el interruptor queda deshabilitado (M24c-2).
          SettingsRow.toggle(
            label: AppStrings.adminPauseQueue,
            subtitle: AppStrings.adminPauseQueueSub,
            toggleValue: queue.pause.isPaused,
            onToggleChanged: null,
          ),
          SettingsRow.value(
            label: AppStrings.adminMaxParallelJobs,
            value: '${queue.maxParallelJobs}',
          ),
          SettingsRow.label(
            label: AppStrings.adminRetryFailedJobs,
            subtitle: stats.failed == 0
                ? AppStrings.adminNoFailedDownloads
                : AppStrings.adminRetryableCount(stats.retryableFailed),
            isDimmed: stats.failed == 0,
          ),
        ],
      ),
    ];
  }

  SettingsRow _accountRow(AdminQueueAccount account) {
    final String? version = account.avatarVersion;
    final Uint8List? photo = version == null
        ? null
        : ref
              .watch(
                otherUserAvatarBytesProvider((
                  userId: account.userId,
                  version: version,
                )),
              )
              .value;
    return SettingsRow.label(
      label: account.displayName,
      subtitle: AppStrings.adminJobCount(account.jobs),
      leadingInitials: _initialsOf(account.displayName),
      leadingGradient: adminAvatarGradient(account.userId),
      leadingImageBytes: photo,
      tag: account.isActive
          ? AppStrings.adminJobActive
          : AppStrings.adminJobQueued,
      tagColor: account.isActive ? AppColors.blueLight : AppColors.warningLight,
    );
  }
}

String _initialsOf(String name) =>
    name.length < 2 ? name.toUpperCase() : name.substring(0, 2).toUpperCase();

/// `.note` del marco 02: lectura, no un control. Dice qué pasa y que el
/// servidor lo resuelve solo.
class _BrakeNote extends StatelessWidget {
  const _BrakeNote({required this.brake});

  final AdminQueueBrake brake;

  @override
  Widget build(BuildContext context) {
    final String? reason = AppStrings.adminQueueBrakeReason(brake.reason);
    final DateTime? until = brake.until?.toLocal();
    final String title = switch (brake.state) {
      AdminQueueBrakeState.active when until != null =>
        AppStrings.adminQueueSlowedDown(_clock(until), reason),
      _ => AppStrings.adminQueueRecovering(reason),
    };
    final bool hasSubtitle =
        brake.state == AdminQueueBrakeState.active && until != null;
    return Semantics(
      container: true,
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
        decoration: BoxDecoration(
          color: AppColors.tint(AppColors.warning, 0.10),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: AppColors.tint(AppColors.warning, 0.25)),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(
              title,
              style: AppTypography.caption.copyWith(
                fontSize: 12.5,
                height: 1.5,
                fontWeight: FontWeight.w700,
                color: AppColors.warningLight,
              ),
            ),
            if (hasSubtitle)
              Text(
                AppStrings.adminQueueSlowedDownSub,
                style: AppTypography.caption.copyWith(
                  fontSize: 12.5,
                  height: 1.5,
                  color: AppColors.warningLight,
                ),
              ),
          ],
        ),
      ),
    );
  }

  static String _clock(DateTime local) =>
      '${local.hour.toString().padLeft(2, '0')}:'
      '${local.minute.toString().padLeft(2, '0')}';
}

/// Una espera no se parece a una pausa ni a un fallo (ui-feedback R7): texto
/// propio y, salvo con `reduceMotion`, un indicador (R11).
class _QueueLoading extends StatelessWidget {
  const _QueueLoading();

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    return Semantics(
      liveRegion: true,
      label: AppStrings.adminQueueLoading,
      child: ExcludeSemantics(
        child: Row(
          children: <Widget>[
            if (!reduceMotion) ...<Widget>[
              const SizedBox(
                width: 16,
                height: 16,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
              const SizedBox(width: 12),
            ],
            const Text(AppStrings.adminQueueLoading, style: AppTypography.body),
          ],
        ),
      ),
    );
  }
}

/// Error persistente (R4), con «Try again» si reintentar puede servir.
class _QueueError extends StatelessWidget {
  const _QueueError({required this.message, this.onRetry});

  final String message;
  final Future<void> Function()? onRetry;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Semantics(
          liveRegion: true,
          child: Text(
            message,
            style: AppTypography.body.copyWith(color: AppColors.errorLight),
          ),
        ),
        if (onRetry != null) ...<Widget>[
          const SizedBox(height: 14),
          SubPageAction(
            label: AppStrings.adminUsersRetry,
            onPressed: () => onRetry!(),
          ),
        ],
      ],
    );
  }
}
