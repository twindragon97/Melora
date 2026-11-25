/// Bloque de copias de seguridad de la pantalla Storage (M25 P8).
///
/// Pinta lo que dice `GET /admin/status/backup`: la última copia según
/// `state` (nunca comparando instantes, plan §4.1), la fila de la nocturna
/// (D-400, un estado, no un interruptor) y los dos avisos de D-401. Mientras
/// espera dice «Measuring…»; un fallo deja marca persistente con «Try again»
/// que vuelve a pedir solo este bloque.
///
/// Y **no es sólo de lectura**, aunque naciera así: también hace el `POST` de
/// «Back up now» con sus negativas (plan §2.3 y §2.3 bis) y **sondea** mientras
/// hay una copia en curso. El sondeo lo guía `state == in_progress`, no «yo
/// pulsé», porque se puede entrar con la nocturna ya corriendo.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/backup_start_repository.dart';
import '../../data/api/backup_status_repository.dart';
import '../../domain/user.dart';
import '../../state/backup_status_providers.dart';
import '../../state/session_controller.dart';
import '../../ui/strings/app_strings.dart';

const double _retryTapHeight = 44;
const double _desktopTopGap = 12;

/// La pasada dura minutos: 5 s son ~12 lecturas por minuto de una pantalla.
const Duration _pollInterval = Duration(seconds: 5);

bool _reduceMotion(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context) ||
    View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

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

class _BackupStatusBody extends ConsumerStatefulWidget {
  const _BackupStatusBody();

  @override
  ConsumerState<_BackupStatusBody> createState() => _BackupStatusBodyState();
}

class _BackupStatusBodyState extends ConsumerState<_BackupStatusBody> {
  Timer? _poll;
  bool _isStarting = false;

  /// La última negativa o fallo al pulsar. Es la marca persistente: se queda
  /// hasta la siguiente pulsación o hasta que una copia arranca de verdad.
  BackupStartResult? _outcome;

  @override
  void initState() {
    super.initState();
    // El sondeo lo guía `state`, no «yo pulsé»: se puede entrar con la
    // nocturna ya en curso. `fireImmediately` cubre ese caso.
    ref.listenManual<AsyncValue<BackupStatusResult>>(backupStatusProvider, (
      _,
      AsyncValue<BackupStatusResult> next,
    ) {
      final bool inProgress = _isInProgress(next);
      // Una negativa vieja no puede reaparecer cuando acabe esta copia: el
      // usuario la leería como si fuera de ahora. Se borra, no se oculta.
      if (inProgress && _outcome != null) {
        setState(() => _outcome = null);
      }
      _syncPolling(inProgress);
    }, fireImmediately: true);
  }

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  static bool _isInProgress(AsyncValue<BackupStatusResult> result) {
    final BackupStatusResult? value = result.value;
    return value is BackupStatusApplied &&
        value.status.state == BackupHealthState.inProgress;
  }

  /// No hace falta tope de intentos: `in_progress` es «marca sin resolver y
  /// clave 15 tomada», y esa clave es un advisory lock de Postgres que se
  /// suelta cuando muere la sesión que la tiene. Un `in_progress` huérfano
  /// pasa solo a `failed`, y entonces el sondeo para.
  void _syncPolling(bool inProgress) {
    if (!inProgress) {
      _poll?.cancel();
      _poll = null;
      return;
    }
    _poll ??= Timer.periodic(
      _pollInterval,
      (_) => ref.invalidate(backupStatusProvider),
    );
  }

  Future<void> _start() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    setState(() {
      _isStarting = true;
      _outcome = null;
    });
    final BackupStartResult result = await ref
        .read(backupStartRepositoryProvider)
        .start(baseUrl: baseUrl);
    if (!mounted) {
      return;
    }
    setState(() {
      _isStarting = false;
      _outcome = result is BackupStartAccepted ? null : result;
    });
    // Tras el 202 se relee el estado: si ya dice `in_progress`, el listener
    // arranca el sondeo. Tras una negativa también, por si el estado cambió.
    ref.invalidate(backupStatusProvider);
  }

  @override
  Widget build(BuildContext context) {
    final AsyncValue<BackupStatusResult> result = ref.watch(
      backupStatusProvider,
    );
    final bool canRun = ref.watch(
      sessionControllerProvider.select(
        (SessionState session) =>
            session.permissions.contains(Permission.serverMaintenanceRun),
      ),
    );
    // Un sondeo vuelve a cargar con el valor anterior a la vista: solo la
    // primera carga, o reintentar tras un fallo, enseña «Measuring…».
    if (result.isLoading && result.value is! BackupStatusApplied) {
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
        if (canRun) ...<Widget>[
          const SizedBox(height: 8),
          _BackupNowControl(
            isStarting: _isStarting,
            isInProgress: status.state == BackupHealthState.inProgress,
            // Con una copia en curso, la tarjeta de arriba ya lo explica.
            outcome: status.state == BackupHealthState.inProgress
                ? null
                : _outcome,
            onStart: _start,
          ),
        ],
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

const Set<BackupRefusal> _volumeRefusals = <BackupRefusal>{
  BackupRefusal.restoreUnverifiable,
  BackupRefusal.intervalUnverifiable,
  BackupRefusal.attemptMarkUnwritable,
};

/// «Back up now» y, debajo, el resultado de la última pulsación.
///
/// Con una negativa que se puede reintentar el botón se sustituye por «Try
/// again»; con una que no, el botón solo sigue si pulsar puede servir (ver
/// `keepsButton`).
class _BackupNowControl extends StatelessWidget {
  const _BackupNowControl({
    required this.isStarting,
    required this.isInProgress,
    required this.outcome,
    required this.onStart,
  });

  final bool isStarting;
  final bool isInProgress;
  final BackupStartResult? outcome;
  final VoidCallback onStart;

  @override
  Widget build(BuildContext context) {
    final BackupStartResult? shown = outcome;
    final bool canRetry = switch (shown) {
      BackupStartRefused(:final bool canRetry) => canRetry,
      BackupStartFailure(:final bool canRetry) => canRetry,
      _ => false,
    };
    // El criterio es si pulsar puede llegar a servir de algo, no si esperar
    // lo arregla («no se arregla esperando» no es «no se arregla nunca»):
    // - Los tres 503 de volumen conservan el botón, no un «Try again» que
    //   insinuaría que esperar cura: la cura es una acción del operador en el
    //   volumen y, hecha, pulsar es lo correcto sin perder la marca que dice
    //   qué arreglar.
    // - `notConfigured` no lo lleva: la contraseña se lee al arrancar el
    //   servidor, así que ponerla exige reiniciarlo y la pantalla se recarga
    //   sola; pulsar no puede funcionar nunca.
    // - `failed` no lo lleva: hay que mirar por qué falló antes de repetir.
    // - Un fallo que el cliente NO reconoce (código nuevo, estado HTTP
    //   inesperado, un 403 por permiso revocado) también lo lleva, y es la
    //   corrección de la tabla: los dos casos sin controles son una LISTA
    //   EXPLÍCITA de «pulsar no puede servir nunca», y algo desconocido no está
    //   en ella por definición. Dejarlo sin «Try again» y sin botón repetía el
    //   callejón sin salida que esta regla existe para quitar.
    final bool keepsButton =
        (shown is BackupStartRefused &&
            _volumeRefusals.contains(shown.refusal)) ||
        (shown is BackupStartFailure && !canRetry);
    final bool offersButton = shown == null || isStarting || keepsButton;
    return _Card(
      children: <Widget>[
        if (shown != null && !isStarting)
          Semantics(
            container: true,
            liveRegion: true,
            child: _startOutcomeNotice(shown),
          ),
        if (shown != null && !isStarting && canRetry)
          _TryAgain(onRetry: onStart),
        if (offersButton)
          _BackupNowButton(
            isStarting: isStarting,
            isEnabled: !isStarting && !isInProgress,
            onPressed: onStart,
          ),
      ],
    );
  }

  static Widget _startOutcomeNotice(BackupStartResult result) {
    final (String title, String detail) = switch (result) {
      BackupStartRefused() => _refusalText(result),
      BackupStartFailure(statusCode: null) => (
        AppStrings.backupStartNoConnectionTitle,
        AppStrings.backupStartNoConnectionDetail,
      ),
      // Un `code` o un estado que este cliente no conoce: texto visible.
      BackupStartFailure(:final int? statusCode, :final String? rawCode) => (
        AppStrings.backupStartUnknownTitle,
        AppStrings.backupStartUnknownDetail(
          statusCode,
          rawCode == null ? null : _singleLine(rawCode),
        ),
      ),
      BackupStartAccepted() => ('', ''),
    };
    return _Notice(
      title: title,
      detail: detail,
      icon: Icons.error_outline_rounded,
      iconColor: AppColors.errorLight,
    );
  }

  static (String, String) _refusalText(BackupStartRefused refused) {
    return switch (refused.refusal) {
      BackupRefusal.busy => (
        AppStrings.backupRefusedBusyTitle,
        AppStrings.backupRefusedBusyDetail,
      ),
      BackupRefusal.restorePending => (
        AppStrings.backupRefusedRestorePendingTitle,
        AppStrings.backupRefusedRestorePendingDetail,
      ),
      BackupRefusal.notConfigured => (
        AppStrings.backupRefusedNotConfiguredTitle,
        AppStrings.backupRefusedNotConfiguredDetail,
      ),
      BackupRefusal.tooRecent => (
        AppStrings.backupRefusedTooRecentTitle,
        '${AppStrings.backupRefusedTooRecentDetail} '
            '${AppStrings.backupRefusedTooRecentWhen(refused.nextAllowedAt, refused.retryAfterSeconds)}',
      ),
      BackupRefusal.restoreUnverifiable => (
        AppStrings.backupRefusedRestoreUnverifiableTitle,
        AppStrings.backupRefusedRestoreUnverifiableDetail,
      ),
      BackupRefusal.intervalUnverifiable => (
        AppStrings.backupRefusedIntervalUnverifiableTitle,
        AppStrings.backupRefusedIntervalUnverifiableDetail,
      ),
      BackupRefusal.attemptMarkUnwritable => (
        AppStrings.backupRefusedAttemptMarkUnwritableTitle,
        AppStrings.backupRefusedAttemptMarkUnwritableDetail,
      ),
      BackupRefusal.unavailable => (
        AppStrings.backupRefusedUnavailableTitle,
        AppStrings.backupRefusedUnavailableDetail,
      ),
      BackupRefusal.failed => (
        AppStrings.backupRefusedFailedTitle,
        AppStrings.backupRefusedFailedDetail,
      ),
    };
  }
}

/// Responde en la propia pulsación: `isStarting` se pone antes de esperar al
/// servidor, así que el botón se apaga y enseña trabajo sin esperar al 202.
class _BackupNowButton extends StatelessWidget {
  const _BackupNowButton({
    required this.isStarting,
    required this.isEnabled,
    required this.onPressed,
  });

  final bool isStarting;
  final bool isEnabled;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    final String label = isStarting
        ? AppStrings.backupNowStarting
        : AppStrings.backupNowLabel;
    return Align(
      alignment: Alignment.centerLeft,
      child: Semantics(
        liveRegion: true,
        child: OutlinedButton(
          onPressed: isEnabled ? onPressed : null,
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              if (isStarting) ...<Widget>[
                SizedBox(
                  width: 14,
                  height: 14,
                  child: _reduceMotion(context)
                      ? const Icon(Icons.sync_rounded, size: 14)
                      : const CircularProgressIndicator(strokeWidth: 2),
                ),
                const SizedBox(width: 8),
              ],
              Text(label),
            ],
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
    final bool reduceMotion = _reduceMotion(context);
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
                // `Flexible` con elipsis, y no un `Text` suelto, porque la zona
                // es configurable y las de verdad son largas:
                // `America/Argentina/Buenos_Aires` son 30 caracteres y en un
                // movil desbordaba la fila. No hace falta un servidor roto para
                // llegar aqui, basta `MELORA_BACKUP_TIMEZONE`.
                Flexible(
                  child: Text(
                    _singleLine(value),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    textAlign: TextAlign.right,
                    style: AppTypography.cardTitle.copyWith(
                      fontSize: 14,
                      color: AppColors.blueLight,
                    ),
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
