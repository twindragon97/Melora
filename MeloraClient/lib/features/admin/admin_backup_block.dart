/// Bloque de copias de seguridad de la pantalla Storage (M25 P8 C2, solo
/// lectura).
///
/// Pinta lo que dice `GET /admin/status/backup`: la última copia según
/// `state` (nunca comparando instantes, plan §4.1), la fila de la nocturna
/// (D-400, un estado, no un interruptor) y los dos avisos de D-401. Mientras
/// espera dice «Measuring…»; un fallo deja marca persistente con «Try again»
/// que vuelve a pedir solo este bloque.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/backup_status_repository.dart';
import '../../domain/user.dart';
import '../../state/backup_status_providers.dart';
import '../../state/session_controller.dart';
import '../../ui/strings/app_strings.dart';

const double _retryTapHeight = 44;
const double _desktopTopGap = 12;

/// El servidor ya escapa el nombre (`display_name`), así que esto es solo una
/// guarda barata por si un servidor futuro dejara pasar un control real; la
/// fila se acota a una línea por el ancho (hasta 80 caracteres y elipsis).
final RegExp _controlCharacters = RegExp(r'[\x00-\x1f\x7f-\x9f  ]+');

String _singleLine(String text) =>
    text.replaceAll(_controlCharacters, ' ').trim();

class AdminBackupBlock extends ConsumerWidget {
  const AdminBackupBlock({super.key, required this.isDesktop});

  final bool isDesktop;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool canRead = ref.watch(
      sessionControllerProvider.select(
        (SessionState session) =>
            session.permissions.contains(Permission.serverStatusRead),
      ),
    );
    if (!canRead) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: EdgeInsets.only(top: isDesktop ? _desktopTopGap : 0),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Semantics(
            header: true,
            child: Text(
              AppStrings.backupGroupLabel.toUpperCase(),
              style: AppTypography.fieldLabel.copyWith(
                fontSize: 10.5,
                letterSpacing: 1.2,
                color: AppColors.textMuted,
              ),
            ),
          ),
          const SizedBox(height: 8),
          const _BackupStatusBody(),
        ],
      ),
    );
  }
}

class _BackupStatusBody extends ConsumerWidget {
  const _BackupStatusBody();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AsyncValue<BackupStatusResult> result = ref.watch(
      backupStatusProvider,
    );
    if (result.isLoading) {
      return const _Card(
        children: <Widget>[
          Text(
            AppStrings.storageMeasuring,
            style: TextStyle(fontSize: 12, color: AppColors.textMuted),
          ),
        ],
      );
    }
    final BackupStatusResult? value = result.value;
    if (value is! BackupStatusApplied) {
      return _Card(
        children: <Widget>[
          _Notice(
            title: value is BackupStatusFailure && value.isUnavailable
                ? AppStrings.backupLoadUnavailable
                : AppStrings.backupLoadFailed,
            detail: null,
            icon: Icons.warning_amber_rounded,
            iconColor: AppColors.warningLight,
          ),
          _TryAgain(onRetry: () => ref.invalidate(backupStatusProvider)),
        ],
      );
    }
    final BackupStatus status = value.status;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        _LastBackupCard(status: status),
        if (status.nightlyEnabled != null) ...<Widget>[
          const SizedBox(height: 8),
          _NightlyRow(status: status),
        ],
        if (status.lastfmPurge != LastfmPurgeState.notPending) ...<Widget>[
          const SizedBox(height: 8),
          _PurgeNotice(state: status.lastfmPurge),
        ],
        if (status.notCountedTotal > 0) ...<Widget>[
          const SizedBox(height: 8),
          _NotCountedNotice(status: status),
        ],
      ],
    );
  }
}

class _Card extends StatelessWidget {
  const _Card({required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: children,
      ),
    );
  }
}

/// Título con icono (el color nunca va solo) y, si hay, una explicación.
class _Notice extends StatelessWidget {
  const _Notice({
    required this.title,
    required this.detail,
    required this.icon,
    required this.iconColor,
    this.titleColor = AppColors.textPrimary,
  });

  final String title;
  final String? detail;
  final IconData icon;
  final Color iconColor;
  final Color titleColor;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Icon(icon, size: 16, color: iconColor),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                title,
                style: AppTypography.cardTitle.copyWith(
                  fontSize: 14,
                  color: titleColor,
                ),
              ),
            ),
          ],
        ),
        if (detail != null) ...<Widget>[
          const SizedBox(height: 6),
          Text(
            detail!,
            style: AppTypography.caption.copyWith(color: AppColors.textMuted),
          ),
        ],
      ],
    );
  }
}

class _TryAgain extends StatelessWidget {
  const _TryAgain({required this.onRetry});

  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: AppStrings.storageTryAgain,
      excludeSemantics: true,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onRetry,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: _retryTapHeight),
          child: Align(
            alignment: Alignment.centerLeft,
            child: Text(
              AppStrings.storageTryAgain,
              style: AppTypography.chip.copyWith(
                fontSize: 13,
                fontWeight: FontWeight.w700,
                color: AppColors.blueLight,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// «Última copia» según `state`. `failed` es el único que alarma; `in_progress`
/// lleva su propio indicador y no se parece a una pausa ni a un fallo.
class _LastBackupCard extends StatelessWidget {
  const _LastBackupCard({required this.status});

  final BackupStatus status;

  @override
  Widget build(BuildContext context) {
    final DateTime? lastBackupAt = status.lastBackupAt;
    final String? lastGood = lastBackupAt == null
        ? null
        : AppStrings.backupLastGood(DateTime.now().difference(lastBackupAt));
    final Widget notice = switch (status.state) {
      BackupHealthState.ok => _Notice(
        title: lastGood ?? AppStrings.backupLastGoodUnknownTime,
        detail: AppStrings.backupRetained(
          status.retainedCount,
          status.retentionLimit,
        ),
        icon: Icons.check_circle_outline_rounded,
        iconColor: AppColors.blueLight,
      ),
      BackupHealthState.failed => _Notice(
        title: AppStrings.backupFailedTitle,
        detail: lastGood == null
            ? AppStrings.backupFailedDetail
            : '${AppStrings.backupFailedDetail} $lastGood.',
        icon: Icons.error_outline_rounded,
        iconColor: AppColors.errorLight,
        titleColor: AppColors.errorLight,
      ),
      BackupHealthState.inProgress => const _InProgressNotice(),
      BackupHealthState.notConfigured => const _Notice(
        title: AppStrings.backupNotConfiguredTitle,
        detail: AppStrings.backupNotConfiguredDetail,
        icon: Icons.info_outline_rounded,
        iconColor: AppColors.textMuted,
      ),
      BackupHealthState.neverRun => const _Notice(
        title: AppStrings.backupNeverRunTitle,
        detail: AppStrings.backupNeverRunDetail,
        icon: Icons.info_outline_rounded,
        iconColor: AppColors.textMuted,
      ),
      BackupHealthState.markUnreadable => const _Notice(
        title: AppStrings.backupUnreadableTitle,
        detail: AppStrings.backupUnreadableDetail,
        icon: Icons.help_outline_rounded,
        iconColor: AppColors.textMuted,
      ),
      BackupHealthState.markInFuture => const _Notice(
        title: AppStrings.backupInFutureTitle,
        detail: AppStrings.backupInFutureDetail,
        icon: Icons.help_outline_rounded,
        iconColor: AppColors.textMuted,
      ),
      BackupHealthState.unknown => _Notice(
        title: AppStrings.backupUnknownTitle(_singleLine(status.rawState)),
        detail: AppStrings.backupUnknownDetail,
        icon: Icons.help_outline_rounded,
        iconColor: AppColors.textMuted,
      ),
    };
    return _Card(
      children: <Widget>[
        // Anuncia el cambio de estado (p. ej. de «Backing up…» a «Last
        // backup just now») sin que nadie tenga que volver a mirar.
        Semantics(container: true, liveRegion: true, child: notice),
      ],
    );
  }
}

/// «Backing up…» con indicador propio; con `disableAnimations` o
/// `reduceMotion` el indicador se queda quieto y el texto sigue diciéndolo.
class _InProgressNotice extends StatelessWidget {
  const _InProgressNotice();

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Row(
          children: <Widget>[
            SizedBox(
              width: 16,
              height: 16,
              child: reduceMotion
                  ? const Icon(
                      Icons.sync_rounded,
                      size: 16,
                      color: AppColors.blueLight,
                    )
                  : const CircularProgressIndicator(
                      strokeWidth: 2,
                      color: AppColors.blueLight,
                    ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                AppStrings.backupInProgressTitle,
                style: AppTypography.cardTitle.copyWith(fontSize: 14),
              ),
            ),
          ],
        ),
        const SizedBox(height: 6),
        Text(
          AppStrings.backupInProgressDetail,
          style: AppTypography.caption.copyWith(color: AppColors.textMuted),
        ),
      ],
    );
  }
}

/// Fila de estado, no un interruptor apagado y desactivado (D-400).
class _NightlyRow extends StatelessWidget {
  const _NightlyRow({required this.status});

  final BackupStatus status;

  @override
  Widget build(BuildContext context) {
    final String value = status.nightlyEnabled!
        ? AppStrings.backupNightlyOn(
            status.nightlyRunHour,
            status.nightlyTimezone,
          )
        : AppStrings.backupNightlyOff;
    return _Card(
      children: <Widget>[
        Semantics(
          container: true,
          label: '${AppStrings.backupNightlyLabel} $value',
          child: ExcludeSemantics(
            child: Row(
              children: <Widget>[
                Expanded(
                  child: Text(
                    AppStrings.backupNightlyLabel,
                    style: AppTypography.cardTitle.copyWith(fontSize: 14),
                  ),
                ),
                Text(
                  value,
                  style: AppTypography.cardTitle.copyWith(
                    fontSize: 14,
                    color: AppColors.blueLight,
                  ),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 6),
        Text(
          AppStrings.backupNightlyHint,
          style: AppTypography.caption.copyWith(color: AppColors.textMuted),
        ),
      ],
    );
  }
}

/// `unverifiable` es un caso propio: no se pinta como «nada pendiente».
class _PurgeNotice extends StatelessWidget {
  const _PurgeNotice({required this.state});

  final LastfmPurgeState state;

  @override
  Widget build(BuildContext context) {
    final bool isPending = state == LastfmPurgeState.pending;
    return _Card(
      children: <Widget>[
        _Notice(
          title: isPending
              ? AppStrings.backupPurgePendingTitle
              : AppStrings.backupPurgeUnverifiableTitle,
          detail: isPending
              ? AppStrings.backupPurgePendingDetail
              : AppStrings.backupPurgeUnverifiableDetail,
          icon: isPending
              ? Icons.warning_amber_rounded
              : Icons.help_outline_rounded,
          iconColor: isPending ? AppColors.warningLight : AppColors.textMuted,
        ),
      ],
    );
  }
}

/// La cuenta es `notCountedTotal`: la lista llega recortada por el servidor.
class _NotCountedNotice extends StatelessWidget {
  const _NotCountedNotice({required this.status});

  final BackupStatus status;

  @override
  Widget build(BuildContext context) {
    final int hidden = status.notCountedTotal - status.notCounted.length;
    return _Card(
      children: <Widget>[
        _Notice(
          title: AppStrings.backupNotCountedTitle(status.notCountedTotal),
          detail: AppStrings.backupNotCountedDetail,
          icon: Icons.warning_amber_rounded,
          iconColor: AppColors.warningLight,
        ),
        for (final BackupNotCounted entry in status.notCounted)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: _NotCountedRow(entry: entry),
          ),
        if (hidden > 0)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              AppStrings.backupNotCountedMore(hidden),
              style: AppTypography.caption.copyWith(color: AppColors.textMuted),
            ),
          ),
      ],
    );
  }
}

class _NotCountedRow extends StatelessWidget {
  const _NotCountedRow({required this.entry});

  final BackupNotCounted entry;

  @override
  Widget build(BuildContext context) {
    final String reason = _singleLine(
      AppStrings.backupNotCountedReason(entry.reason.label, entry.rawReason),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          _singleLine(entry.name),
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: AppTypography.cardTitle.copyWith(fontSize: 13),
        ),
        Text(
          reason,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: AppTypography.caption.copyWith(color: AppColors.textMuted),
        ),
      ],
    );
  }
}
