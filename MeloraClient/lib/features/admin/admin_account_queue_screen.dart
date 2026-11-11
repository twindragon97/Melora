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
    final Map<String, AdminAccountJobState> before =
        <String, AdminAccountJobState>{
          for (final AdminAccountJob job in previous.jobs) job.jobId: job.state,
        };
    final Set<String> changed = <String>{
      for (final AdminAccountJob job in merged.jobs)
        if (before[job.jobId] != job.state) job.jobId,
    };
    _progressOrder.removeWhere(
      (String jobId, _) => !merged.jobs.any((job) => job.jobId == jobId),
    );
    setState(() {
      _store(merged);
      _highlight(changed);
    });
    if (changed.isNotEmpty && merged.jobs.isNotEmpty) {
      // R10: se anuncia la aparición o el cambio de grupo, una vez y sin
      // mover el foco; el porcentaje no es una región viva.
      unawaited(
        SemanticsService.sendAnnouncement(
          View.of(context),
          AppStrings.adminAccountQueueJobsChanged(changed.length),
          Directionality.of(context),
        ),
      );
    }
    if (merged.jobs.isEmpty) {
      _leaveBecauseEmpty(merged.account.displayName);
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
    return <Widget>[
      if (downloading.isNotEmpty)
        _JobGroup(
          label: AppStrings.adminAccountQueueDownloading,
          jobs: downloading,
          highlighted: _highlighted,
        ),
      if (queued.isNotEmpty)
        _JobGroup(
          label: AppStrings.adminAccountQueueQueued,
          jobs: queued,
          highlighted: _highlighted,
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
  });

  final String label;
  final List<AdminAccountJob> jobs;
  final Set<String> highlighted;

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
                  _JobRow(
                    key: ValueKey<String>('account-job-${jobs[i].jobId}'),
                    job: jobs[i],
                    showDivider: i != jobs.length - 1,
                    isHighlighted: highlighted.contains(jobs[i].jobId),
                  ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class _JobRow extends StatelessWidget {
  const _JobRow({
    required this.job,
    required this.showDivider,
    required this.isHighlighted,
    super.key,
  });

  final AdminAccountJob job;
  final bool showDivider;

  /// Acaba de aparecer o de cambiar de grupo: tinte y filete a la izquierda
  /// (no solo color) un momento.
  final bool isHighlighted;

  @override
  Widget build(BuildContext context) {
    final bool isDownloading = job.state == AdminAccountJobState.downloading;
    final int? percent = _percentOf(job);
    final Widget row = AnimatedContainer(
      duration: _isMotionReduced(context) ? Duration.zero : _highlightFade,
      constraints: const BoxConstraints(minHeight: 58),
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 11),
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
      child: Row(
        children: <Widget>[
          ArtworkImage.server(
            artworkId: job.artwork?.artworkId,
            fallbackText: job.title,
            size: _artworkSize,
            radius: BorderRadius.circular(_artworkRadius),
          ),
          const SizedBox(width: 12),
          Expanded(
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
