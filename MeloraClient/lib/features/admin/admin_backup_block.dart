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
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/backup_start_repository.dart';
import '../../data/api/backup_status_repository.dart';
import '../../data/api/restore_notice_dismiss_repository.dart';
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

  /// El `started_at` del 202 de la última pulsación. Es la identidad de esa
  /// pasada: solo el recuerdo del servidor con el mismo instante es suyo.
  DateTime? _acceptedStartedAt;

  bool _isDismissingNotice = false;

  /// El servidor confirmó el descarte (204): la tarjeta sale sin esperar a la
  /// relectura del estado.
  bool _isNoticeDismissed = false;

  /// El `raised_at` del aviso que se descartó: solo ese queda oculto. Un aviso
  /// anunciado después, con otro instante, es nuevo y se muestra.
  DateTime? _dismissedRaisedAt;

  /// La marca persistente del último descarte fallido.
  RestoreNoticeDismissFailure? _dismissFailure;

  @override
  void initState() {
    super.initState();
    // El sondeo lo guía `state`, no «yo pulsé»: se puede entrar con la
    // nocturna ya en curso. `fireImmediately` cubre ese caso.
    ref.listenManual<AsyncValue<BackupStatusResult>>(backupStatusProvider, (
      _,
      AsyncValue<BackupStatusResult> next,
    ) {
      final BackupStatusResult? nextValue = next.value;
      // El 204 ya retiró la tarjeta; solo cuando el servidor deja de
      // anunciar el aviso se olvida, para que uno nuevo pueda verse. Con el
      // aviso fuera por cualquier camino, tampoco sobrevive la marca de un
      // descarte fallido: sería de un aviso que ya no está.
      if (nextValue is BackupStatusApplied &&
          nextValue.status.restoreNotice is! RestoreNoticeRaised &&
          (_isNoticeDismissed || _dismissFailure != null)) {
        setState(() {
          _isNoticeDismissed = false;
          _dismissFailure = null;
        });
      }
      final bool inProgress = _isInProgress(next);
      // Una negativa vieja no puede reaparecer cuando acabe esta copia: el
      // usuario la leería como si fuera de ahora. Se borra, no se oculta.
      if (inProgress && _outcome != null) {
        setState(() => _outcome = null);
      }
      _syncPolling(inProgress || _isOwnPassRunning(next));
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

  /// El recuerdo de ESTA pulsación dice `running`. Se sondea también por él y
  /// no solo por `state`: que «pasada corriendo» implique `in_progress` es un
  /// invariante del servidor que este cliente no comprueba, y si no se cumpliera
  /// el aviso no aparecería jamás. El recuerdo vive en memoria del servidor, así
  /// que un reinicio lo borra y el sondeo para.
  ///
  /// **No lleva tope de intentos a propósito, y está medido:** un recuerdo
  /// atascado en `running` haría sondear sin fin, pero no es alcanzable con un
  /// `api` vivo. Para quedarse atascado hace falta que la tarea se **cancele**
  /// —`_run` captura `Exception`, no `BaseException`, así que una cancelación se
  /// salta la línea que escribe el resultado—, y el único que cancela es
  /// `ManualBackupRunner.stop()`, al que sólo se llama **al apagar** el proceso
  /// (`interfaces/http/app.py:824-827`): entonces el recuerdo muere con él. Un
  /// tope aquí sería complejidad para un estado que no puede existir.
  bool _isOwnPassRunning(AsyncValue<BackupStatusResult> result) {
    final BackupStatusResult? value = result.value;
    if (value is! BackupStatusApplied) {
      return false;
    }
    final ManualPassMemory? pass = value.status.manualPass;
    return pass != null &&
        pass.status == ManualPassStatus.running &&
        pass.belongsTo(_acceptedStartedAt);
  }

  /// No hace falta tope de intentos: `in_progress` es «marca sin resolver y
  /// clave 15 tomada», y esa clave es un advisory lock de Postgres que se
  /// suelta cuando muere la sesión que la tiene. Un `in_progress` huérfano
  /// pasa solo a `failed`, y entonces el sondeo para.
  void _syncPolling(bool shouldPoll) {
    if (!shouldPoll) {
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
      _acceptedStartedAt = null;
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
      _acceptedStartedAt = result is BackupStartAccepted
          ? result.startedAt
          : null;
    });
    // Tras el 202 se relee el estado: si ya dice `in_progress`, el listener
    // arranca el sondeo. Tras una negativa también, por si el estado cambió.
    ref.invalidate(backupStatusProvider);
  }

  /// Sin quitar la tarjeta antes de tiempo: solo el 204 la retira.
  Future<void> _dismissNotice() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    final BackupStatusResult? current = ref.read(backupStatusProvider).value;
    final RestoreNotice? shownNotice = current is BackupStatusApplied
        ? current.status.restoreNotice
        : null;
    setState(() {
      _isDismissingNotice = true;
      _dismissFailure = null;
      _dismissedRaisedAt = shownNotice is RestoreNoticeRaised
          ? shownNotice.raisedAt
          : null;
    });
    final RestoreNoticeDismissResult result = await ref
        .read(restoreNoticeDismissRepositoryProvider)
        .dismiss(baseUrl: baseUrl);
    if (!mounted) {
      return;
    }
    setState(() {
      _isDismissingNotice = false;
      _isNoticeDismissed = result is RestoreNoticeDismissed;
      _dismissFailure = result is RestoreNoticeDismissFailure ? result : null;
    });
    if (result is RestoreNoticeDismissed) {
      unawaited(
        SemanticsService.sendAnnouncement(
          View.of(context),
          AppStrings.restoreNoticeDismissed,
          Directionality.of(context),
        ),
      );
      ref.invalidate(backupStatusProvider);
    }
  }

  @override
  Widget build(BuildContext context) {
    final AsyncValue<BackupStatusResult> result = ref.watch(
      backupStatusProvider,
    );
    final bool canDismissNotice = ref.watch(
      sessionControllerProvider.select(
        (SessionState session) =>
            session.permissions.contains(Permission.serverRestoreNoticeDismiss),
      ),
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
      return _Card(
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
    final RestoreNotice announced = status.restoreNotice;
    final bool isDismissedNoticeStillAnnounced =
        _isNoticeDismissed &&
        announced is RestoreNoticeRaised &&
        announced.raisedAt == _dismissedRaisedAt;
    // La marca es del aviso que se intentó descartar: uno anunciado con otro
    // instante es nuevo y aparece limpio, con su botón.
    final RestoreNoticeDismissFailure? shownFailure =
        announced is RestoreNoticeRaised &&
            announced.raisedAt == _dismissedRaisedAt
        ? _dismissFailure
        : null;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        if (status.volumeWarning != null) ...<Widget>[
          _VolumeWarningCard(message: status.volumeWarning!),
          const SizedBox(height: 8),
        ],
        _RestoreNoticeSlot(
          notice: isDismissedNoticeStillAnnounced
              ? const RestoreNoticeNone()
              : announced,
          canDismiss: canDismissNotice,
          isDismissing: _isDismissingNotice,
          failure: shownFailure,
          onDismiss: _dismissNotice,
        ),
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
            // Solo el recuerdo de ESTA pulsación; el de una pasada anterior
            // se leería como si fuera el resultado de ahora.
            pass:
                status.state != BackupHealthState.inProgress &&
                    (status.manualPass?.belongsTo(_acceptedStartedAt) ?? false)
                ? status.manualPass
                : null,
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

/// La carpeta de copias no admite escritura: marca persistente (icono y texto)
/// con el mensaje del servidor, seleccionable porque lleva el comando de
/// arreglo. No tiene botón: solo desaparece al reiniciar el servidor.
class _VolumeWarningCard extends StatelessWidget {
  const _VolumeWarningCard({required this.message});

  final String message;

  @override
  Widget build(BuildContext context) {
    return _Card(
      children: <Widget>[
        Semantics(
          container: true,
          liveRegion: true,
          child: _Notice(
            title: AppStrings.backupVolumeWarningTitle,
            detail: null,
            icon: Icons.warning_amber_rounded,
            iconColor: AppColors.warningLight,
          ),
        ),
        const SizedBox(height: 6),
        SelectableText(
          message,
          style: AppTypography.caption.copyWith(color: AppColors.textMuted),
        ),
        const SizedBox(height: 6),
        Text(
          AppStrings.backupVolumeWarningRestart,
          style: AppTypography.caption.copyWith(color: AppColors.textMuted),
        ),
      ],
    );
  }
}

/// El aviso de restauración, arriba del bloque. Al salir se encoge animado; con
/// `disableAnimations` o `reduceMotion` desaparece en seco.
class _RestoreNoticeSlot extends StatelessWidget {
  const _RestoreNoticeSlot({
    required this.notice,
    required this.canDismiss,
    required this.isDismissing,
    required this.failure,
    required this.onDismiss,
  });

  final RestoreNotice notice;
  final bool canDismiss;
  final bool isDismissing;
  final RestoreNoticeDismissFailure? failure;
  final VoidCallback onDismiss;

  static const Duration _exitDuration = Duration(milliseconds: 200);

  @override
  Widget build(BuildContext context) {
    final Widget? card = switch (notice) {
      RestoreNoticeRaised(:final DateTime? backupMark) => _RaisedCard(
        text: AppStrings.restoreNoticeText(backupMark),
        canDismiss: canDismiss,
        isDismissing: isDismissing,
        failure: failure,
        onDismiss: onDismiss,
      ),
      RestoreNoticeUnverifiable() => _Card(
        children: <Widget>[
          Semantics(
            container: true,
            liveRegion: true,
            child: _Notice(
              title: AppStrings.restoreNoticeUnverifiable,
              detail: null,
              icon: Icons.help_outline_rounded,
              iconColor: AppColors.textMuted,
            ),
          ),
        ],
      ),
      RestoreNoticeNone() => null,
    };
    return AnimatedSize(
      duration: _reduceMotion(context) ? Duration.zero : _exitDuration,
      alignment: Alignment.topCenter,
      child: card == null
          ? const SizedBox(width: double.infinity)
          : Padding(padding: const EdgeInsets.only(bottom: 8), child: card),
    );
  }
}

class _RaisedCard extends StatelessWidget {
  const _RaisedCard({
    required this.text,
    required this.canDismiss,
    required this.isDismissing,
    required this.failure,
    required this.onDismiss,
  });

  final String text;
  final bool canDismiss;
  final bool isDismissing;
  final RestoreNoticeDismissFailure? failure;
  final VoidCallback onDismiss;

  static String _failureText(RestoreNoticeDismissFailure failure) {
    if (failure.isForbidden) {
      return AppStrings.restoreNoticeForbidden;
    }
    if (failure.isUnremovable) {
      return AppStrings.restoreNoticeUnremovable;
    }
    if (failure.isUnverifiable) {
      return AppStrings.restoreNoticeServerUnreadable;
    }
    if (!failure.canRetry) {
      return AppStrings.restoreNoticeFailed;
    }
    // Reintentable con respuesta es un 503 del propio servidor: decir que no
    // se le alcanzó sería falso.
    return failure.hasResponse
        ? AppStrings.restoreNoticeServerUnavailable
        : AppStrings.restoreNoticeRetryable;
  }

  @override
  Widget build(BuildContext context) {
    final RestoreNoticeDismissFailure? shown = isDismissing ? null : failure;
    // Repetir solo sirve si el fallo es transitorio; con un 403 o un aviso
    // imposible de retirar o de leer el botón no ofrecería nada.
    final bool keepsControl =
        canDismiss &&
        (shown == null ||
            !(shown.isForbidden ||
                shown.isUnremovable ||
                shown.isUnverifiable));
    return _Card(
      children: <Widget>[
        Semantics(
          container: true,
          liveRegion: true,
          child: _Notice(
            title: text,
            detail: null,
            icon: Icons.warning_amber_rounded,
            iconColor: AppColors.warningLight,
          ),
        ),
        if (shown != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Semantics(
              container: true,
              liveRegion: true,
              child: _Notice(
                title: _failureText(shown),
                detail: null,
                icon: Icons.error_outline_rounded,
                iconColor: AppColors.errorLight,
                titleColor: AppColors.errorLight,
              ),
            ),
          ),
        if (keepsControl && shown != null && shown.canRetry)
          _TryAgain(onRetry: onDismiss),
        if (keepsControl && !(shown != null && shown.canRetry))
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: _DismissButton(
              isDismissing: isDismissing,
              onPressed: onDismiss,
            ),
          ),
      ],
    );
  }
}

/// Responde en la propia pulsación: `isDismissing` se pone antes de esperar al
/// servidor y el botón enseña trabajo con texto propio.
class _DismissButton extends StatelessWidget {
  const _DismissButton({required this.isDismissing, required this.onPressed});

  final bool isDismissing;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    return Align(
      alignment: Alignment.centerLeft,
      child: Semantics(
        liveRegion: true,
        child: OutlinedButton(
          onPressed: isDismissing ? null : onPressed,
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              if (isDismissing) ...<Widget>[
                SizedBox(
                  width: 14,
                  height: 14,
                  child: _reduceMotion(context)
                      ? const Icon(Icons.sync_rounded, size: 14)
                      : const CircularProgressIndicator(strokeWidth: 2),
                ),
                const SizedBox(width: 8),
              ],
              Text(
                isDismissing
                    ? AppStrings.restoreNoticeDismissing
                    : AppStrings.restoreNoticeDismiss,
              ),
            ],
          ),
        ),
      ),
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
    this.titleColor,
  });

  final String title;
  final String? detail;
  final IconData icon;
  final Color iconColor;

  /// `null` vale el texto principal de la paleta activa (ADR-0045).
  final Color? titleColor;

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
                  color: titleColor ?? AppColors.textPrimary,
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

/// Las negativas que dejan la tarjeta **sin ningún control**, enumeradas a
/// propósito por este lado: es el caso excepcional, así que lo que hay que
/// justificar es quitar el botón, no conservarlo.
///
/// - `notConfigured`: la contraseña se lee al arrancar el servidor, así que
///   ponerla exige reiniciarlo y la pantalla se recarga sola. Pulsar no puede
///   funcionar nunca.
/// - `failed`: hay que mirar por qué falló antes de repetir (plan §2.3).
///
/// Cualquier otra negativa conserva **algún control**, no siempre el mismo: las
/// cuatro reintentables (`busy`, `restorePending`, `tooRecent`, `unavailable`)
/// sustituyen «Back up now» por «Try again»; los tres 503 de volumen conservan
/// el botón porque la cura puede ser una acción del operador y entonces pulsar
/// es lo correcto. Un fallo sin `code` conocido sigue el `canRetry` del fallo:
/// red o 503 desconocido dan «Try again», cualquier otro estado da el botón.
///
/// Una pasada manual que acaba `failed` recibe el mismo trato que la negativa
/// `backup.failed`: el mismo mensaje no cambia de controles según por dónde
/// llegó.
const Set<BackupRefusal> _noControlRefusals = <BackupRefusal>{
  BackupRefusal.notConfigured,
  BackupRefusal.failed,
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
    required this.pass,
    required this.onStart,
  });

  final bool isStarting;
  final bool isInProgress;
  final BackupStartResult? outcome;

  /// El recuerdo de la pasada de esta pulsación, ya filtrado por la pantalla.
  final ManualPassMemory? pass;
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
    // - Un fallo que el cliente NO reconoce y no es transitorio (código nuevo
    //   con un estado distinto de 503, un 403 por permiso revocado) también lo
    //   lleva. Sin respuesta o con un 503 desconocido, en cambio, sale «Try
    //   again» (`canRetry`), no el botón.
    //
    // Y la regla se escribe por el lado de QUITAR, no por el de conservar, que
    // es la corrección de mi propia formulación anterior: decía que los casos
    // sin controles eran «una lista explícita», y no lo eran — lo explícito era
    // el conjunto de los que lo conservaban, así que «sin controles» salía por
    // omisión y un décimo `code` con `canRetry` falso habría caído en el
    // callejón él solo, sin que nadie lo decidiera. Ahora lo que se enumera es
    // lo que se queda sin nada, y todo lo demás conserva el botón.
    final bool keepsButton = switch (shown) {
      BackupStartRefused(:final BackupRefusal refusal) =>
        !_noControlRefusals.contains(refusal) && !canRetry,
      BackupStartFailure() => !canRetry,
      _ => false,
    };
    // Una pasada `failed` de esta pulsación no deja el botón, igual que la
    // negativa `backup.failed` (están en la misma situación: hay que mirar por
    // qué falló antes de repetir).
    final bool passFailed = pass?.status == ManualPassStatus.failed;
    final bool offersButton =
        (shown == null && !passFailed) || isStarting || keepsButton;
    return _Card(
      children: <Widget>[
        if (shown != null && !isStarting)
          Semantics(
            container: true,
            liveRegion: true,
            child: _startOutcomeNotice(shown),
          ),
        if (pass != null && !isStarting) _PassResultNotice(pass: pass!),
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

/// Una pasada manual que ya había respondido 202 y acabó sin hacerse (D-402).
/// `done` y `running` no pintan nada: la tarjeta de la última copia y el
/// sondeo ya lo dicen.
class _PassResultNotice extends StatelessWidget {
  const _PassResultNotice({required this.pass});

  final ManualPassMemory pass;

  static const int _maxRawLength = 60;

  static (String, String)? _text(ManualPassMemory pass) {
    return switch (pass.status) {
      ManualPassStatus.running || ManualPassStatus.done => null,
      ManualPassStatus.skippedLockBusy => (
        AppStrings.backupPassSkippedTitle,
        AppStrings.backupPassSkippedLockBusyDetail,
      ),
      ManualPassStatus.skippedRestorePending => (
        AppStrings.backupPassSkippedTitle,
        AppStrings.backupPassSkippedRestorePendingDetail,
      ),
      ManualPassStatus.skippedRestoreUnverifiable => (
        AppStrings.backupPassSkippedTitle,
        AppStrings.backupPassSkippedRestoreUnverifiableDetail,
      ),
      ManualPassStatus.skippedAttemptMarkUnwritable => (
        AppStrings.backupPassSkippedTitle,
        AppStrings.backupPassSkippedAttemptMarkUnwritableDetail,
      ),
      ManualPassStatus.failed => (
        AppStrings.backupRefusedFailedTitle,
        AppStrings.backupRefusedFailedDetail,
      ),
      ManualPassStatus.unknown => (
        AppStrings.backupPassUnknownTitle,
        AppStrings.backupPassUnknownDetail(_clip(pass.rawStatus)),
      ),
    };
  }

  static String _clip(String raw) {
    final String line = _singleLine(raw);
    return line.length <= _maxRawLength
        ? line
        : '${line.substring(0, _maxRawLength)}…';
  }

  @override
  Widget build(BuildContext context) {
    final (String, String)? text = _text(pass);
    if (text == null) {
      return const SizedBox.shrink();
    }
    final String errors = pass.technicalErrors.entries
        .map((MapEntry<String, String> entry) => '${entry.key}=${entry.value}')
        .join(' · ');
    return Semantics(
      container: true,
      liveRegion: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          _Notice(
            title: text.$1,
            detail: text.$2,
            icon: Icons.error_outline_rounded,
            iconColor: AppColors.errorLight,
          ),
          if (errors.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                AppStrings.backupPassTechnicalDetail(_singleLine(errors)),
                // TRES lineas, no una. Con `maxLines: 1` la elipsis cortaba por
                // el final, o sea justo por el NOMBRE DE LA CLASE, que es el
                // unico dato util de esta linea: «Technical detail:
                // attempt_mark_error=PermissionError» son 52 caracteres y no
                // caben. Es el mismo defecto que la fila nocturna, dos pantallas
                // arriba, y se me quedo aqui al arreglar alli.
                maxLines: 3,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.caption.copyWith(
                  color: AppColors.textMuted,
                ),
              ),
            ),
          const SizedBox(height: 8),
        ],
      ),
    );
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
      BackupHealthState.notConfigured => _Notice(
        title: AppStrings.backupNotConfiguredTitle,
        detail: AppStrings.backupNotConfiguredDetail,
        icon: Icons.info_outline_rounded,
        iconColor: AppColors.textMuted,
      ),
      BackupHealthState.neverRun => _Notice(
        title: AppStrings.backupNeverRunTitle,
        detail: AppStrings.backupNeverRunDetail,
        icon: Icons.info_outline_rounded,
        iconColor: AppColors.textMuted,
      ),
      BackupHealthState.markUnreadable => _Notice(
        title: AppStrings.backupUnreadableTitle,
        detail: AppStrings.backupUnreadableDetail,
        icon: Icons.help_outline_rounded,
        iconColor: AppColors.textMuted,
      ),
      BackupHealthState.markInFuture => _Notice(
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
                  ? Icon(
                      Icons.sync_rounded,
                      size: 16,
                      color: AppColors.blueLight,
                    )
                  : CircularProgressIndicator(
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
          // `_singleLine` tambien aqui: con el valor crudo en la etiqueta, un
          // caracter de control llegaria al lector de pantalla aunque el `Text`
          // de debajo lo limpie.
          label: '${AppStrings.backupNightlyLabel} ${_singleLine(value)}',
          child: ExcludeSemantics(
            // APILADO, no etiqueta-izquierda/valor-derecha, y esto esta medido,
            // no es gusto. Con una zona IANA real
            // (`America/Argentina/Buenos_Aires`, 30 caracteres, que se pone con
            // `MELORA_BACKUP_TIMEZONE`) la fila desbordaba: 246 px en movil y 18
            // en escritorio (medido con la fuente de prueba de `flutter test`,
            // sin `FontLoader`: los glifos no son los reales, asi que las cifras
            // son orientativas; que desbordaba en las dos shells no depende de
            // ellas). Acotarla con elipsis quitaba el desbordamiento pero
            // dejaba «America/Arge…», o sea destruia el motivo por el que D-400
            // hace que el servidor mande la zona en vez de fijar «03:00». Y en
            // una sola linea NO CABE ni quedandose con toda la fila, asi que no
            // era un problema de reparto. Apilarlo es ademas lo que hace el
            // prototipo, que pone el texto secundario debajo de la etiqueta.
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  AppStrings.backupNightlyLabel,
                  style: AppTypography.cardTitle.copyWith(fontSize: 14),
                ),
                const SizedBox(height: 2),
                Text(
                  _singleLine(value),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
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
