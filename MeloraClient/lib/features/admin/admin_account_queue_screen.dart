/// Ficha de una cuenta en la cola de descargas del servidor, móvil: marco 05
/// de `docs/design/m24c-mobile.html`, sin los botones de prioridad (llegan en
/// M24c-7). Ruta empujada desde la fila de la cuenta en la lista de la cola.
///
/// Datos de `GET /admin/downloads/queue/accounts/{id}`. Se relee cada
/// [adminQueuePollInterval] mientras está abierta: cada lectura renueva el
/// interés de 90 s del servidor. Una ficha vacía (`200` sin jobs) vuelve a la
/// lista con aviso; un error nunca lo hace (m24c-downloads.md §4.3).
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_downloads_queue_repository.dart';
import '../../data/api/realtime_events.dart';
import '../../state/admin_downloads_queue.dart';
import '../../state/realtime_channel_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';
import 'admin_downloads_queue_view.dart' show adminQueuePollInterval;
import 'admin_user_detail.dart' show adminAvatarGradient, adminInitialsOf;

const double _artworkSize = 40;
const double _artworkRadius = 9;
const double _barHeight = 5;
const Duration _barTween = Duration(milliseconds: 300);
const Duration _highlightFade = Duration(milliseconds: 250);
// [propio]: cuánto dura el resaltado de un job nuevo o que cambia de grupo.
const Duration _highlightDuration = Duration(milliseconds: 1500);

bool _isMotionReduced(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context) ||
    View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

class AdminAccountQueueScreen extends ConsumerStatefulWidget {
  const AdminAccountQueueScreen({
    required this.accountId,
    this.initialName,
    this.onClose,
    super.key,
  });

  final String accountId;

  /// El nombre que la fila de la lista ya conocía: título mientras carga.
  final String? initialName;

  /// Escritorio (D05): la ficha es un panel junto a la tabla y no una ruta.
  /// Con esto, «volver» (ficha vacía, 404, botón de cerrar) cierra el panel en
  /// vez de navegar. `null` es la pantalla móvil (marco 05).
  final VoidCallback? onClose;

  @override
  ConsumerState<AdminAccountQueueScreen> createState() =>
      _AdminAccountQueueScreenState();
}

class _AdminAccountQueueScreenState
    extends ConsumerState<AdminAccountQueueScreen> {
  Timer? _poll;

  /// Última ficha que llegó bien (por lectura o por evento): si una relectura
  /// falla se sigue pintando con el aviso encima. Lleva el sello de la sesión
  /// con que se leyó.
  AdminAccountReading? _lastGood;

  /// La última lectura de Riverpod ya adoptada: un `build` que vuelve a ver la
  /// misma no debe pisar lo que los eventos aplicaron después.
  AdminAccountReading? _lastFetched;
  bool _isForbidden = false;
  bool _isLeaving = false;

  /// Último `(attempt, seq)` aplicado por job: el progreso viejo se descarta.
  final Map<String, ({int attempt, int seq})> _progressOrder =
      <String, ({int attempt, int seq})>{};

  /// Jobs que acaban de aparecer o cambiar de grupo, resaltados un momento.
  final Set<String> _highlighted = <String>{};
  Timer? _highlightTimer;

  StreamSubscription<RealtimeEvent>? _events;
  String? _subscribedServerUrl;
  String? _subscribedUserId;
  bool _isSubscribed = false;

  @override
  void initState() {
    super.initState();
    _poll = Timer.periodic(adminQueuePollInterval, (_) {
      // Con 403 releer solo repetiría el 403.
      if (!_isForbidden) {
        ref.invalidate(adminAccountQueueProvider(widget.accountId));
      }
    });
  }

  @override
  void dispose() {
    _poll?.cancel();
    _highlightTimer?.cancel();
    unawaited(_events?.cancel());
    super.dispose();
  }

  void _subscribe(String? serverUrl, String? userId) {
    if (_isSubscribed &&
        _subscribedServerUrl == serverUrl &&
        _subscribedUserId == userId) {
      return;
    }
    unawaited(_events?.cancel());
    _isSubscribed = true;
    _subscribedServerUrl = serverUrl;
    _subscribedUserId = userId;
    // Leer el estado reconstruye el canal antes de pedir `events`.
    ref.read(realtimeChannelControllerProvider);
    _events = ref
        .read(realtimeChannelControllerProvider.notifier)
        .events
        .listen(_onRealtimeEvent);
  }

  void _onRealtimeEvent(RealtimeEvent event) {
    if (!mounted) {
      return;
    }
    if (event is AdminDownloadsAccountChangedEvent) {
      _applyAccount(event.queue);
    } else if (event is AdminDownloadProgressEvent) {
      _applyProgress(event);
    } else if (event is RealtimeHello && !_isForbidden) {
      // El stream se abrió o reabrió: un `GET` con `register=true` rehace el
      // interés que la API pudo perder.
      ref.invalidate(adminAccountQueueProvider(widget.accountId));
    }
  }

  /// La ficha que se muestra, solo si es de la sesión de ahora. Los eventos no
  /// llevan sello: se aceptan sobre lo que la pantalla ya muestra.
  AdminAccountQueue? _shownQueue() {
    final SessionState session = ref.read(sessionControllerProvider);
    final AdminAccountReading? shown = _lastGood;
    if (shown == null || !shown.isFor(session.server?.url, session.user?.id)) {
      return null;
    }
    return (shown.result as AdminAccountQueueLoaded).queue;
  }

  void _store(AdminAccountQueue queue) {
    final SessionState session = ref.read(sessionControllerProvider);
    _lastGood = AdminAccountReading(
      serverUrl: session.server?.url,
      userId: session.user?.id,
      result: AdminAccountQueueLoaded(queue),
    );
  }

  void _applyAccount(AdminAccountQueue incoming) {
    // Un evento de otra cuenta no es de esta ficha.
    if (incoming.account.userId != widget.accountId) {
      return;
    }
    final AdminAccountQueue? previous = _shownQueue();
    if (previous == null ||
        !incoming.generatedAt.isAfter(previous.generatedAt)) {
      return;
    }
    final AdminAccountQueue merged = mergeAccountQueueArtwork(
      previous,
      incoming,
    );
    _progressOrder.removeWhere(
      (String jobId, _) => !merged.jobs.any((job) => job.jobId == jobId),
    );
    setState(() {
      _store(merged);
      _noteChanges(previous, merged);
    });
    if (merged.jobs.isEmpty) {
      _leaveBecauseEmpty(merged.account.displayName);
    }
  }

  /// Resalta y anuncia lo que `next` cambia respecto a lo que se mostraba, sea
  /// cual sea el camino que lo trae (evento o relectura): un job nuevo, que
  /// cambia de grupo o que gana o pierde prioridad.
  void _noteChanges(AdminAccountQueue previous, AdminAccountQueue next) {
    final Map<String, AdminAccountJob> before = <String, AdminAccountJob>{
      for (final AdminAccountJob job in previous.jobs) job.jobId: job,
    };
    final Set<String> groupChanged = <String>{
      for (final AdminAccountJob job in next.jobs)
        if (before[job.jobId]?.state != job.state) job.jobId,
    };
    final List<AdminAccountJob> priorityFlipped = <AdminAccountJob>[
      for (final AdminAccountJob job in next.jobs)
        if (before[job.jobId] case final AdminAccountJob old
            when old.isPrioritised != job.isPrioritised)
          job,
    ];
    _highlight(<String>{
      ...groupChanged,
      for (final AdminAccountJob job in priorityFlipped) job.jobId,
    });
    if (next.jobs.isEmpty) {
      return;
    }
    // R10: se anuncia la aparición o el cambio de grupo, una vez y sin mover
    // el foco; el porcentaje no es una región viva. La prioridad se anuncia
    // por job, con su título, porque el cambio es de posición y no de grupo.
    final List<String> messages = <String>[
      if (groupChanged.isNotEmpty)
        AppStrings.adminAccountQueueJobsChanged(groupChanged.length),
      for (final AdminAccountJob job in priorityFlipped)
        job.isPrioritised
            ? AppStrings.adminAccountJobMovedToNext(job.title)
            : AppStrings.adminAccountJobBackInPlace(job.title),
    ];
    if (messages.isEmpty) {
      return;
    }
    final view = View.of(context);
    final TextDirection direction = Directionality.of(context);
    for (final String message in messages) {
      unawaited(SemanticsService.sendAnnouncement(view, message, direction));
    }
  }

  void _applyProgress(AdminDownloadProgressEvent event) {
    final AdminAccountQueue? previous = _shownQueue();
    if (previous == null) {
      return;
    }
    // Solo se pinta el avance de un job que la ficha muestra descargando.
    final int index = previous.jobs.indexWhere(
      (AdminAccountJob job) => job.jobId == event.jobId,
    );
    if (index < 0 ||
        previous.jobs[index].state != AdminAccountJobState.downloading) {
      return;
    }
    final ({int attempt, int seq})? last = _progressOrder[event.jobId];
    if (last != null &&
        (event.attempt < last.attempt ||
            (event.attempt == last.attempt && event.seq <= last.seq))) {
      return;
    }
    _progressOrder[event.jobId] = (attempt: event.attempt, seq: event.seq);
    final List<AdminAccountJob> jobs = <AdminAccountJob>[...previous.jobs];
    jobs[index] = jobs[index].withProgress(event.bytesDone, event.bytesTotal);
    setState(() {
      _store(
        AdminAccountQueue(
          account: previous.account,
          jobs: jobs,
          generatedAt: previous.generatedAt,
          downloadNextAvailable: previous.downloadNextAvailable,
        ),
      );
    });
  }

  void _highlight(Set<String> jobIds) {
    if (jobIds.isEmpty) {
      return;
    }
    _highlighted.addAll(jobIds);
    _highlightTimer?.cancel();
    _highlightTimer = Timer(_highlightDuration, () {
      if (mounted) {
        setState(_highlighted.clear);
      }
    });
  }

  Future<void> _refresh() {
    ref.invalidate(adminAccountQueueProvider(widget.accountId));
    return ref.read(adminAccountQueueProvider(widget.accountId).future);
  }

  void _goBack() {
    final VoidCallback? closePanel = widget.onClose;
    if (closePanel != null) {
      closePanel();
    } else if (context.canPop()) {
      context.pop();
    } else {
      context.go(Routes.adminSection('queue'));
    }
  }

  /// Sin descargas la ficha no tiene nada que enseñar: vuelve a la lista y lo
  /// dice (el cambio no se ve en el sitio, así que lleva aviso).
  void _leaveBecauseEmpty(String name) {
    if (_isLeaving) {
      return;
    }
    _isLeaving = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) {
        return;
      }
      ref
          .read(toastControllerProvider.notifier)
          .show(AppStrings.adminAccountQueueEmptied(name));
      // La lista guarda lo que había al entrar: que relea.
      ref.invalidate(adminDownloadsQueueLiveProvider);
      _goBack();
    });
  }

  @override
  Widget build(BuildContext context) {
    final AsyncValue<AdminAccountReading> async = ref.watch(
      adminAccountQueueProvider(widget.accountId),
    );
    final String? serverUrl = ref.watch(
      sessionControllerProvider.select((s) => s.server?.url),
    );
    final String? userId = ref.watch(
      sessionControllerProvider.select((s) => s.user?.id),
    );
    // Riverpod conserva el valor anterior mientras recarga: solo vale si se
    // leyó con la sesión de ahora.
    // Un `AsyncError` puede conservar el valor anterior: el fallo manda.
    final AdminAccountReading? fetched = async.hasError ? null : async.value;
    final AdminAccountQueueResult? result =
        fetched != null && fetched.isFor(serverUrl, userId)
        ? fetched.result
        : null;
    final AdminAccountReading? staleLastGood = _lastGood;
    if (staleLastGood != null && !staleLastGood.isFor(serverUrl, userId)) {
      _lastGood = null;
    }
    _isForbidden = result is AdminAccountQueueForbidden;
    if (result is AdminAccountQueueForbidden ||
        result is AdminAccountQueueNotFound) {
      _lastGood = null;
    }
    if (result is AdminAccountQueueLoaded &&
        !identical(fetched, _lastFetched)) {
      _lastFetched = fetched;
      // Una lectura anterior a lo que un evento ya aplicó no lo revierte.
      final AdminAccountReading? shown = _lastGood;
      if (shown == null ||
          !result.queue.generatedAt.isBefore(
            (shown.result as AdminAccountQueueLoaded).queue.generatedAt,
          )) {
        // Si un evento ya trajo este cambio, `shown` ya lo lleva y no hay
        // diferencia que resaltar dos veces. `_highlight` solo muta el set y
        // arma el temporizador: no llama a `setState` durante el `build`.
        if (shown != null) {
          _noteChanges(
            (shown.result as AdminAccountQueueLoaded).queue,
            result.queue,
          );
        }
        _lastGood = fetched;
      }
    }
    _subscribe(serverUrl, userId);
    final AdminAccountQueue? lastQueue = _lastGood == null
        ? null
        : (_lastGood!.result as AdminAccountQueueLoaded).queue;
    final String title =
        lastQueue?.account.displayName ??
        widget.initialName ??
        AppStrings.adminAccountQueueTitleFallback;

    // Un fallo con ficha anterior: las filas siguen, con el aviso encima.
    List<Widget> failedOver(String message) => <Widget>[
      _AccountQueueError(message: message, onRetry: _refresh),
      if (lastQueue != null) ..._jobGroups(lastQueue),
    ];
    final List<Widget> body = switch (result) {
      null =>
        async.hasError
            ? failedOver(AppStrings.adminAccountQueueLoadFailed)
            : <Widget>[
                if (lastQueue != null)
                  ..._jobGroups(lastQueue)
                else
                  const _AccountQueueLoading(),
              ],
      AdminAccountQueueLoaded() => () {
        // `lastQueue` es la lectura o, si un evento la superó, el evento.
        final AdminAccountQueue queue = lastQueue!;
        if (queue.jobs.isEmpty) {
          _leaveBecauseEmpty(queue.account.displayName);
        }
        return _jobGroups(queue);
      }(),
      AdminAccountQueueNotFound() => <Widget>[
        const _AccountQueueError(message: AppStrings.adminAccountQueueNotFound),
        SubPageAction(
          label: AppStrings.adminAccountQueueBack,
          onPressed: _goBack,
        ),
      ],
      AdminAccountQueueForbidden() => const <Widget>[
        _AccountQueueError(message: AppStrings.adminQueueForbidden),
      ],
      AdminAccountQueueUnavailable() => failedOver(
        AppStrings.adminQueueUnavailable,
      ),
      AdminAccountQueueFailure() => failedOver(
        AppStrings.adminAccountQueueLoadFailed,
      ),
    };

    if (widget.onClose != null) {
      return _AccountPanel(
        accountId: widget.accountId,
        title: title,
        onClose: _goBack,
        children: body,
      );
    }
    return SubPage(
      title: title,
      lead: AppStrings.adminAccountQueueLead,
      isAdmin: true,
      onRefresh: _isForbidden ? null : _refresh,
      children: body,
    );
  }

  List<Widget> _jobGroups(AdminAccountQueue queue) {
    final List<AdminAccountJob> downloading = <AdminAccountJob>[
      for (final AdminAccountJob job in queue.jobs)
        if (job.state == AdminAccountJobState.downloading) job,
    ];
    final List<AdminAccountJob> queued = <AdminAccountJob>[
      for (final AdminAccountJob job in queue.jobs)
        if (job.state == AdminAccountJobState.queued) job,
    ];
    final AdminJobPriorityState priority = ref.watch(
      adminJobPriorityControllerProvider,
    );
    final AdminJobPriorityController priorityController = ref.read(
      adminJobPriorityControllerProvider.notifier,
    );
    // Siempre se comunica la cola mostrada: el controlador necesita su
    // `generatedAt` cuando llegue un 200. No se muta el estado durante el build.
    final Map<String, bool> shown = <String, bool>{
      for (final AdminAccountJob job in queue.jobs) job.jobId: job.isPrioritised,
    };
    final DateTime shownGeneratedAt = queue.generatedAt;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) {
        priorityController.settle(shown, shownGeneratedAt);
      }
    });
    return <Widget>[
      if (downloading.isNotEmpty)
        _JobGroup(
          label: AppStrings.adminAccountQueueDownloading,
          jobs: downloading,
          highlighted: _highlighted,
          downloadNextAvailable: queue.downloadNextAvailable,
          priority: priority,
          priorityController: priorityController,
        ),
      if (queued.isNotEmpty)
        _JobGroup(
          label: AppStrings.adminAccountQueueQueued,
          jobs: queued,
          highlighted: _highlighted,
          downloadNextAvailable: queue.downloadNextAvailable,
          priority: priority,
          priorityController: priorityController,
        ),
      if (queued.isNotEmpty)
        Text(
          AppStrings.adminAccountPriorityHint,
          key: const ValueKey<String>('account-priority-hint'),
          style: AppTypography.caption.copyWith(
            fontSize: 12,
            color: AppColors.textMuted,
          ),
        ),
    ];
  }
}

/// Cabecera y cuerpo del panel D05: avatar de 44, nombre de 22, frase y los
/// grupos. El panel ya está dentro del scroll de la página.
class _AccountPanel extends StatelessWidget {
  const _AccountPanel({
    required this.accountId,
    required this.title,
    required this.onClose,
    required this.children,
  });

  final String accountId;
  final String title;
  final VoidCallback onClose;
  final List<Widget> children;

  static const double _avatarSize = 44;
  static const double _gap = 18;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Row(
          children: <Widget>[
            Container(
              width: _avatarSize,
              height: _avatarSize,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                gradient: adminAvatarGradient(accountId),
              ),
              child: Text(
                adminInitialsOf(title),
                style: AppTypography.coverInitials.copyWith(fontSize: 16),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Semantics(
                header: true,
                child: Text(
                  title,
                  key: const ValueKey<String>('account-panel-title'),
                  style: AppTypography.pageTitle.copyWith(fontSize: 22),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ),
            Semantics(
              button: true,
              label: AppStrings.close,
              excludeSemantics: true,
              child: MouseRegion(
                cursor: SystemMouseCursors.click,
                child: GestureDetector(
                  key: const ValueKey<String>('account-panel-close'),
                  behavior: HitTestBehavior.opaque,
                  onTap: onClose,
                  child: const Padding(
                    padding: EdgeInsets.all(8),
                    child: Icon(
                      Icons.close,
                      size: 20,
                      color: AppColors.textSecondary,
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 10),
        Text(
          AppStrings.adminAccountQueueLead,
          style: AppTypography.body.copyWith(color: AppColors.textSecondary),
        ),
        for (final Widget child in children) ...<Widget>[
          const SizedBox(height: _gap),
          child,
        ],
      ],
    );
  }
}

/// `.grp` del marco 05: rótulo en mayúsculas y tarjeta de radio 18.
class _JobGroup extends StatelessWidget {
  const _JobGroup({
    required this.label,
    required this.jobs,
    required this.highlighted,
    required this.downloadNextAvailable,
    required this.priority,
    required this.priorityController,
  });

  final String label;
  final List<AdminAccountJob> jobs;
  final Set<String> highlighted;
  final bool downloadNextAvailable;
  final AdminJobPriorityState priority;
  final AdminJobPriorityController priorityController;

  static String? _errorText(AdminJobPriorityError? error) => switch (error) {
    null => null,
    AdminJobPriorityError.alreadyStarted =>
      AppStrings.adminAccountPriorityAlreadyStarted,
    AdminJobPriorityError.gone => AppStrings.adminAccountPriorityGone,
    AdminJobPriorityError.forbidden => AppStrings.adminAccountPriorityForbidden,
    AdminJobPriorityError.failed => AppStrings.adminAccountPriorityFailed,
  };

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text(
          label.toUpperCase(),
          style: AppTypography.overline.copyWith(color: AppColors.textFaint),
        ),
        const SizedBox(height: 9),
        ClipRRect(
          borderRadius: BorderRadius.circular(18),
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: AppColors.surface,
              borderRadius: BorderRadius.circular(18),
              border: Border.all(color: AppColors.cardBorder),
            ),
            child: Column(
              children: <Widget>[
                for (int i = 0; i < jobs.length; i++)
                  AdminAccountJobRow(
                    key: ValueKey<String>('account-job-${jobs[i].jobId}'),
                    job: jobs[i],
                    showDivider: i != jobs.length - 1,
                    isHighlighted: highlighted.contains(jobs[i].jobId),
                    downloadNextAvailable: downloadNextAvailable,
                    onDownloadNext: () =>
                        priorityController.setPriority(jobs[i].jobId),
                    onRemovePriority: () =>
                        priorityController.clearPriority(jobs[i].jobId),
                    confirmedPriority: priority.confirmed[jobs[i].jobId],
                    isPriorityBusy: priority.busyJobIds.contains(jobs[i].jobId),
                    priorityError: _errorText(priority.errors[jobs[i].jobId]),
                  ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

/// Fila de un job de la ficha de una cuenta (marco 05 / D05). Pública solo para
/// probarla directamente: los callbacks y el estado de prioridad los pone la
/// pantalla (M24c-7 C7c); con callbacks nulos las píldoras se pintan y no hacen
/// nada.
class AdminAccountJobRow extends StatelessWidget {
  const AdminAccountJobRow({
    required this.job,
    required this.showDivider,
    required this.isHighlighted,
    required this.downloadNextAvailable,
    this.onDownloadNext,
    this.onRemovePriority,
    this.isPriorityBusy = false,
    this.priorityError,
    this.confirmedPriority,
    super.key,
  });

  final AdminAccountJob job;
  final bool showDivider;

  /// Acaba de aparecer o de cambiar de grupo: tinte y filete a la izquierda
  /// (no solo color) un momento.
  final bool isHighlighted;

  /// Falso: «Download next» no tendría efecto (D-345 Q2, D-355).
  final bool downloadNextAvailable;
  final VoidCallback? onDownloadNext;
  final VoidCallback? onRemovePriority;

  /// Hay una petición de prioridad en vuelo: la píldora lo muestra ya y ignora
  /// toques.
  final bool isPriorityBusy;

  /// Marca persistente con el motivo del último fallo de prioridad.
  final String? priorityError;

  /// Prioridad que el servidor acaba de confirmar y que `job` aún no refleja.
  final bool? confirmedPriority;

  @override
  Widget build(BuildContext context) {
    final bool isDownloading = job.state == AdminAccountJobState.downloading;
    final bool isQueued = !isDownloading;
    // Sólo las filas en cola enseñan la prioridad: el servidor conserva la marca
    // mientras descarga, pero el diseño (marco 05) no la muestra ahí.
    final bool isPrioritised =
        isQueued && (confirmedPriority ?? job.isPrioritised);
    final bool canDownloadNext = isQueued && !isPrioritised;
    final bool waitsForSlot =
        isQueued && isPrioritised && !downloadNextAvailable;
    final String? reason = canDownloadNext && !downloadNextAvailable
        ? AppStrings.adminAccountDownloadNextNeedsMore
        : waitsForSlot
        ? AppStrings.adminAccountPriorityWaits
        : null;
    final int? percent = _percentOf(job);
    final bool hasPill = canDownloadNext || isPrioritised;
    // La zona de toque de la píldora mide 48 px y la visual 32: los 8 px de
    // diferencia salen del relleno vertical para que la fila siga midiendo lo
    // que el HTML (58 px) y el resto de filas.
    final double pillInset = hasPill ? (_pillHitHeight - 32) / 2 : 0;
    final double verticalPadding = 11 - pillInset;
    final bool hasNotes = reason != null || priorityError != null;
    final Widget row = AnimatedContainer(
      duration: _isMotionReduced(context) ? Duration.zero : _highlightFade,
      constraints: const BoxConstraints(minHeight: 58),
      padding: EdgeInsets.fromLTRB(
        15,
        verticalPadding,
        15,
        hasNotes ? 11 : verticalPadding,
      ),
      decoration: BoxDecoration(
        color: isHighlighted
            ? AppColors.tint(AppColors.blueLight, 0.14)
            : Colors.transparent,
        border: Border(
          left: isHighlighted
              ? const BorderSide(color: AppColors.blueLight, width: 3)
              : BorderSide.none,
          bottom: showDivider
              ? const BorderSide(color: AppColors.rowDivider)
              : BorderSide.none,
        ),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) {
              // Tope para que, con fuentes anchas o textos largos, la píldora
              // se recorte con puntos suspensivos en vez de dejar al título
              // sin sitio y desbordar la fila.
              final double pillMaxWidth =
                  constraints.maxWidth * _pillMaxWidthFraction;
              return Row(
        children: <Widget>[
          ArtworkImage.server(
            artworkId: job.artwork?.artworkId,
            fallbackText: job.title,
            size: _artworkSize,
            radius: BorderRadius.circular(_artworkRadius),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Padding(
              padding: EdgeInsets.symmetric(vertical: pillInset),
              child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  job.title,
                  style: AppTypography.listTitle,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                const SizedBox(height: 3),
                Text(
                  job.artist,
                  style: AppTypography.caption.copyWith(
                    fontSize: 12,
                    color: AppColors.textSecondary,
                  ),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                if (isDownloading) ...<Widget>[
                  const SizedBox(height: 4),
                  _ProgressBar(percent: percent),
                ],
              ],
            ),
            ),
          ),
          if (isPrioritised) ...<Widget>[
            const SizedBox(width: 12),
            const _NextTag(),
          ],
          if (canDownloadNext) ...<Widget>[
            const SizedBox(width: 12),
            _PriorityPill(
              label: AppStrings.adminAccountDownloadNext,
              onTap: downloadNextAvailable ? onDownloadNext : null,
              isEnabled: downloadNextAvailable,
              isBusy: isPriorityBusy,
              reason: reason,
              maxWidth: pillMaxWidth,
            ),
          ],
          if (isPrioritised) ...<Widget>[
            const SizedBox(width: 8),
            _PriorityPill(
              label: AppStrings.adminAccountRemovePriority,
              onTap: onRemovePriority,
              isEnabled: true,
              isBusy: isPriorityBusy,
              maxWidth: pillMaxWidth,
            ),
          ],
          if (isDownloading) ...<Widget>[
            const SizedBox(width: 12),
            Text(
              percent == null
                  ? '…'
                  : AppStrings.adminAccountJobProgress(percent),
              style: AppTypography.caption.copyWith(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
                color: AppColors.blueLight,
              ),
            ),
          ],
        ],
              );
            },
          ),
          // Bajo el título y a todo el ancho restante: con las etiquetas y las
          // píldoras a la derecha, la columna del título queda estrecha y estas
          // líneas largas no caben a su lado.
          if (reason != null || priorityError != null)
            Padding(
              padding: const EdgeInsets.only(left: _artworkSize + 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  if (reason != null)
                    Text(
                      reason,
                      key: const ValueKey<String>('account-job-reason'),
                      style: AppTypography.caption.copyWith(
                        fontSize: 12,
                        color: AppColors.warningLight,
                      ),
                    ),
                  if (priorityError != null)
                    Semantics(
                      liveRegion: true,
                      child: Row(
                        key: const ValueKey<String>('account-job-error'),
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: <Widget>[
                          const Padding(
                            padding: EdgeInsets.only(top: 1),
                            child: Icon(
                              Icons.error_outline,
                              size: 14,
                              color: AppColors.errorLight,
                            ),
                          ),
                          const SizedBox(width: 4),
                          Expanded(
                            child: Text(
                              priorityError!,
                              style: AppTypography.caption.copyWith(
                                fontSize: 12,
                                color: AppColors.errorLight,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                ],
              ),
            ),
        ],
      ),
    );
    return row;
  }

  /// `null` mientras el servidor no sabe el tamaño: no se inventa un 0 %.
  static int? _percentOf(AdminAccountJob job) {
    final int? total = job.bytesTotal;
    if (total == null || total <= 0) {
      return null;
    }
    return (job.bytesDone * 100 ~/ total).clamp(0, 100);
  }
}

/// `.tag.act` del marco 05: «Next».
class _NextTag extends StatelessWidget {
  const _NextTag();

  @override
  Widget build(BuildContext context) {
    return Container(
      key: const ValueKey<String>('account-job-next-tag'),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: AppColors.tint(AppColors.blue, 0.16),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(
        AppStrings.adminAccountNextTag,
        style: AppTypography.caption.copyWith(
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
          color: AppColors.blueLight,
        ),
      ),
    );
  }
}

const double _pillHitHeight = 48;
const double _pillMaxWidthFraction = 0.45;

/// `.pill` del marco 05. Ocupada o sin callback no reacciona a toques; ocupada
/// se nota al instante (rueda, o puntos fijos con movimiento reducido).
class _PriorityPill extends StatelessWidget {
  const _PriorityPill({
    required this.label,
    required this.onTap,
    required this.isEnabled,
    required this.isBusy,
    required this.maxWidth,
    this.reason,
  });

  final String label;

  /// Ancho máximo de la píldora; más allá, la etiqueta se recorta.
  final double maxWidth;
  final VoidCallback? onTap;
  final bool isEnabled;
  final bool isBusy;

  /// Por qué está desactivada; lo lee también el lector de pantalla.
  final String? reason;

  @override
  Widget build(BuildContext context) {
    final bool isActive = isEnabled && !isBusy;
    final Widget indicator = _isMotionReduced(context)
        ? const Text('…', key: ValueKey<String>('account-pill-busy-static'))
        : const SizedBox(
            key: ValueKey<String>('account-pill-busy-spinner'),
            width: 12,
            height: 12,
            child: CircularProgressIndicator(strokeWidth: 2),
          );
    return Semantics(
      button: true,
      enabled: isActive,
      label: reason == null ? label : '$label. $reason',
      value: isBusy ? AppStrings.adminAccountPriorityBusy : null,
      excludeSemantics: true,
      child: MouseRegion(
        cursor: isActive ? SystemMouseCursors.click : MouseCursor.defer,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: isActive ? onTap : null,
          // Zona de toque de 48 px alrededor de la píldora, que visualmente
          // sigue midiendo 32 px como en el HTML.
          child: ConstrainedBox(
            constraints: BoxConstraints(
              minHeight: _pillHitHeight,
              maxWidth: maxWidth,
            ),
            child: Center(
              widthFactor: 1,
              child: Opacity(
                opacity: isEnabled ? 1 : 0.5,
                child: Container(
                  constraints: const BoxConstraints(minHeight: 32),
                  padding: const EdgeInsets.symmetric(horizontal: 12),
                  decoration: BoxDecoration(
                    color: AppColors.tint(AppColors.textPrimary, 0.07),
                    borderRadius: BorderRadius.circular(99),
                  ),
                  alignment: Alignment.center,
                  child: DefaultTextStyle.merge(
                    style: AppTypography.caption.copyWith(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.textSecondary,
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        if (isBusy) ...<Widget>[
                          indicator,
                          const SizedBox(width: 6),
                        ],
                        Flexible(
                          child: Text(
                            label,
                            maxLines: 1,
                            softWrap: false,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// `.bar5` del marco 05. Sin tamaño conocido es indeterminada (una espera no se
/// parece a un 0 %), y con `reduceMotion` se queda quieta, con su etiqueta.
class _ProgressBar extends StatelessWidget {
  const _ProgressBar({required this.percent});

  final int? percent;

  // `.bar5`: blanco al 9 %.
  static final Color _track = AppColors.tint(AppColors.textPrimary, 0.09);
  static const LinearGradient _fill = LinearGradient(
    colors: <Color>[AppColors.cyan, AppColors.violet, AppColors.pink],
    stops: <double>[0, 0.6, 1],
  );

  @override
  Widget build(BuildContext context) {
    final int? known = percent;
    if (known != null) {
      return Semantics(
        label: AppStrings.adminAccountJobProgress(known),
        child: ExcludeSemantics(
          child: ClipRRect(
            borderRadius: BorderRadius.circular(3),
            child: Container(
              key: const ValueKey<String>('account-job-bar'),
              height: _barHeight,
              color: _track,
              alignment: Alignment.centerLeft,
              // La barra anima entre valores; sin movimiento, salta.
              child: TweenAnimationBuilder<double>(
                tween: Tween<double>(end: known / 100),
                duration: _isMotionReduced(context) ? Duration.zero : _barTween,
                builder: (BuildContext context, double factor, Widget? child) =>
                    FractionallySizedBox(widthFactor: factor, child: child),
                child: const DecoratedBox(
                  decoration: BoxDecoration(gradient: _fill),
                  child: SizedBox.expand(),
                ),
              ),
            ),
          ),
        ),
      );
    }
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    return Semantics(
      label: AppStrings.adminAccountJobProgressUnknown,
      child: ExcludeSemantics(
        child: ClipRRect(
          borderRadius: BorderRadius.circular(3),
          child: SizedBox(
            key: const ValueKey<String>('account-job-bar-indeterminate'),
            height: _barHeight,
            child: reduceMotion
                ? ColoredBox(color: _track)
                : LinearProgressIndicator(
                    minHeight: _barHeight,
                    color: AppColors.violet,
                    backgroundColor: _track,
                  ),
          ),
        ),
      ),
    );
  }
}

/// Una espera no se parece a una pausa ni a un fallo (ui-feedback R7).
class _AccountQueueLoading extends StatelessWidget {
  const _AccountQueueLoading();

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    return Semantics(
      liveRegion: true,
      label: AppStrings.adminAccountQueueLoading,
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
            const Text(
              AppStrings.adminAccountQueueLoading,
              style: AppTypography.body,
            ),
          ],
        ),
      ),
    );
  }
}

/// Error persistente (R4), con «Try again» si reintentar puede servir.
class _AccountQueueError extends StatelessWidget {
  const _AccountQueueError({required this.message, this.onRetry});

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
            key: const ValueKey<String>('account-queue-error'),
            style: AppTypography.body.copyWith(color: AppColors.errorLight),
          ),
        ),
        if (onRetry != null) ...<Widget>[
          const SizedBox(height: 14),
          SubPageAction(
            label: AppStrings.adminUsersRetry,
            onPressed: () => unawaited(onRetry!()),
          ),
        ],
      ],
    );
  }
}
