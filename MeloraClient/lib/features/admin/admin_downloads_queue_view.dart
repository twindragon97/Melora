/// «Server download queue» en móvil, M24c-1a: marcos 01 (en marcha), 02 (freno
/// automático) y 08 (vacía) de `docs/design/m24c-mobile.html`.
///
/// Datos reales de `GET /admin/downloads/queue`. El interruptor de la pausa
/// global es operativo (M24c-2: nota azul del marco 04 y quién pausó); el resto
/// de «Queue settings» se pinta con el valor del servidor pero queda inerte
/// hasta M24c-6 (reintento). La fila de cada cuenta abre su ficha: ruta en móvil
/// (marco 05) y panel junto a la tabla en escritorio (D05), M24c-4.
///
/// Se relee al tirar para refrescar y cada [adminQueuePollInterval] mientras
/// la pantalla está abierta (D-345 1a). Además aplica en vivo
/// `admin.downloads_queue.changed` (1b): su `GET` registra el interés.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_downloads_queue_repository.dart';
import '../../data/api/realtime_events.dart';
import '../../domain/track.dart';
import '../../domain/user.dart' show Permission;
import '../../state/admin_downloads_queue.dart';
import '../../state/admin_users.dart';
import '../../state/realtime_channel_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';
import 'admin_account_queue_screen.dart';
import 'admin_invite_create.dart' show AdminFlowBanner;
import 'admin_queue_parallel_picker.dart';
import 'admin_queue_pause_confirm.dart';
import 'admin_retry_failed_confirm.dart';
import 'admin_user_detail.dart' show adminAvatarGradient, adminInitialsOf;

/// Cada cuánto se relee la cola mientras la pantalla está abierta.
const Duration adminQueuePollInterval = Duration(seconds: 30);

/// `.panel` de `m24c-desktop.html`: 460 px con 22 de relleno.
const double _accountPanelWidth = 460;
const double _accountPanelPadding = 22;

class AdminDownloadsQueueView extends ConsumerStatefulWidget {
  const AdminDownloadsQueueView({this.onRetryFailed, super.key});

  /// Lo que hace la fila «Retry failed jobs» al tocarla con algo reintentable.
  /// Sin él la fila llama a su propio `_onRetryTapped`.
  final VoidCallback? onRetryFailed;

  @override
  ConsumerState<AdminDownloadsQueueView> createState() =>
      _AdminDownloadsQueueViewState();
}

class _AdminDownloadsQueueViewState
    extends ConsumerState<AdminDownloadsQueueView> {
  Timer? _poll;

  /// La cuenta cuya ficha está abierta en el panel de escritorio (D05) y el
  /// nombre con que se tocó, que es el título mientras la ficha carga.
  String? _selectedAccountId;
  String? _selectedAccountName;

  /// Última cola que llegó bien: si una relectura falla se sigue pintando con
  /// el aviso encima, en vez de sustituir las cifras por el error (R4). El 403
  /// sí la borra: ya no hay nada que la persona pueda ver. Lleva el sello de la
  /// sesión con que se leyó y solo se usa si sigue siendo la actual.
  AdminQueueReading? _lastGood;
  bool _isForbidden = false;

  /// Última cola llegada por `admin.downloads_queue.changed` que se aplicó.
  /// Gana a la lectura de Riverpod mientras sea más reciente por
  /// `generatedAt`; con la sesión sellada como la lectura.
  AdminQueueReading? _applied;

  /// El valor de paralelismo que la fila muestra ahora; `_onParallelTapped` lo
  /// lee al volver del selector, no el capturado al abrirlo.
  int? _parallelShownNow;

  StreamSubscription<RealtimeEvent>? _events;

  /// Usuario con el que se abrió la suscripción: el canal se reconstruye al
  /// cambiar de usuario y la suscripción vieja queda muerta.
  String? _subscribedServerUrl;
  String? _subscribedUserId;
  bool _isSubscribed = false;

  /// Guardado en `initState`: en `dispose` el `ref` del widget ya no es fiable.
  late final ProviderContainer _container;

  @override
  void initState() {
    super.initState();
    _container = ProviderScope.containerOf(context, listen: false);
    // Esta lectura es solo de la pantalla (registra el interés en el tiempo
    // real), así que nace en frío y su `watch` de `build` la pide.
    _poll = Timer.periodic(adminQueuePollInterval, (_) {
      // Con 403 releer solo repetiría el 403: la sesión ya no tiene permiso.
      // Además renueva la anotación de 90 s del servidor.
      if (!_isForbidden) {
        ref.invalidate(adminDownloadsQueueLiveProvider);
      }
    });
  }

  @override
  void dispose() {
    _poll?.cancel();
    unawaited(_events?.cancel());
    // El subtítulo de la entrada del perfil (`register=false`) quedó con lo que
    // había al abrir; lo visto aquí puede ser más nuevo, así que al volver relee.
    // En microtarea: invalidar con el árbol bloqueado (`dispose`) haría que el
    // perfil se marcara sucio en pleno desmontaje.
    final ProviderContainer container = _container;
    scheduleMicrotask(() => container.invalidate(adminDownloadsQueueProvider));
    super.dispose();
  }

  /// Un id de cuenta de otra sesión no vale en el servidor o usuario nuevos: el
  /// panel pediría una ficha ajena. Se vacía antes de pintar, sin `setState`.
  void _clearSelectionOnSessionChange(String? serverUrl, String? userId) {
    if (_isSubscribed &&
        (_subscribedServerUrl != serverUrl || _subscribedUserId != userId)) {
      _selectedAccountId = null;
      _selectedAccountName = null;
    }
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
    if (event is AdminDownloadsQueueChangedEvent) {
      _applyQueue(event.queue);
    } else if (event is RealtimeHello && !_isForbidden) {
      // El stream se abrió o reabrió: la API pudo perder la anotación, y un
      // `GET` con `register=true` la rehace (§1.5).
      ref.invalidate(adminDownloadsQueueLiveProvider);
    }
  }

  void _applyQueue(AdminDownloadsQueue queue) {
    final SessionState session = ref.read(sessionControllerProvider);
    final String? serverUrl = session.server?.url;
    final String? userId = session.user?.id;
    // El evento no trae sello. Solo se acepta sobre lo que la pantalla
    // muestra de la sesión de ahora: si cambió, es de otra cuenta o servidor.
    final AdminQueueReading? shown = _lastGood;
    if (shown == null || !shown.isFor(serverUrl, userId)) {
      return;
    }
    final AdminDownloadsQueue shownQueue =
        (shown.result as AdminDownloadsQueueLoaded).queue;
    if (!queue.generatedAt.isAfter(shownQueue.generatedAt)) {
      return;
    }
    final AdminQueueReading applied = AdminQueueReading(
      serverUrl: serverUrl,
      userId: userId,
      result: AdminDownloadsQueueLoaded(queue),
    );
    setState(() {
      _applied = applied;
      _lastGood = applied;
    });
    // Un evento NO es siempre posterior a nuestro commit: el hub relee, agrupa
    // 1 s y envía por el WebSocket, así que una lectura hecha justo antes del
    // commit puede llegar después del 200 (que viaja por otra conexión). Si
    // coincide con lo confirmado no arriesga nada; si discrepa, no se suelta la
    // confirmación (volvería atrás sin aviso): se pide una lectura, sellada
    // después, y esa decide en `build`.
    final AdminQueuePauseState pause = ref.read(
      adminQueuePauseControllerProvider,
    );
    final AdminQueuePause? confirmed = pause.confirmed;
    bool disagrees = false;
    if (confirmed != null) {
      if (confirmed.isPaused == queue.pause.isPaused) {
        _dropConfirmedPauseSoon(pause.confirmationSeq);
      } else {
        disagrees = true;
      }
    }
    // Lo mismo para el paralelismo, con su propia confirmación.
    final AdminQueueParallelState parallel = ref.read(
      adminQueueParallelControllerProvider,
    );
    final AdminQueueParallelSetting? parallelConfirmed = parallel.confirmed;
    if (parallelConfirmed != null) {
      if (parallelConfirmed.maxParallelJobs == queue.maxParallelJobs) {
        _dropConfirmedParallelSoon(parallel.confirmationSeq);
      } else {
        disagrees = true;
      }
    }
    if (disagrees && !ref.read(adminDownloadsQueueLiveProvider).isLoading) {
      // Con una lectura ya en vuelo no se relanza: se selló después de la
      // confirmación y basta. Invalidar de nuevo descartaría su resultado pero
      // no cancelaría la petición, y con el hub agrupando cada 1 s serían hasta
      // 1 GET/s. Si esa lectura falla, la confirmación se mantiene (es lo que
      // contestó el servidor) hasta la siguiente lectura buena o sondeo.
      ref.invalidate(adminDownloadsQueueLiveProvider);
    }
  }

  /// La respuesta del servidor a la última pausa gana a la lectura (para no
  /// parpadear hasta que la cola se relea), pero la pierde ante una lectura que
  /// la confirma o que se pidió después de ella (ver
  /// [AdminQueuePauseState.isSupersededBy]).
  void _dropConfirmedPauseIfSuperseded(AdminQueueReading? reading) {
    final AdminQueuePauseState pause = ref.read(
      adminQueuePauseControllerProvider,
    );
    if (reading == null || reading.result is! AdminDownloadsQueueLoaded) {
      return;
    }
    final AdminDownloadsQueue queue =
        (reading.result as AdminDownloadsQueueLoaded).queue;
    if (pause.isSupersededBy(
      isPaused: queue.pause.isPaused,
      requestedAtConfirmationSeq: reading.confirmationSeqAtRequest,
    )) {
      _dropConfirmedPauseSoon(pause.confirmationSeq);
    }
  }

  /// `dropConfirmed` cambia el estado de un proveedor: no durante `build`.
  /// Suelta solo la confirmación [confirmationSeq], no una posterior.
  void _dropConfirmedPauseSoon(int confirmationSeq) {
    scheduleMicrotask(() {
      if (mounted) {
        ref
            .read(adminQueuePauseControllerProvider.notifier)
            .dropConfirmed(confirmationSeq);
      }
    });
  }

  /// Igual que [_dropConfirmedPauseIfSuperseded], para «Maximum parallel jobs».
  void _dropConfirmedParallelIfSuperseded(AdminQueueReading? reading) {
    final AdminQueueParallelState parallel = ref.read(
      adminQueueParallelControllerProvider,
    );
    if (reading == null || reading.result is! AdminDownloadsQueueLoaded) {
      return;
    }
    final AdminDownloadsQueue queue =
        (reading.result as AdminDownloadsQueueLoaded).queue;
    if (parallel.isSupersededBy(
      maxParallelJobs: queue.maxParallelJobs,
      requestedAtConfirmationSeq: reading.parallelConfirmationSeqAtRequest,
    )) {
      _dropConfirmedParallelSoon(parallel.confirmationSeq);
    }
  }

  void _dropConfirmedParallelSoon(int confirmationSeq) {
    scheduleMicrotask(() {
      if (mounted) {
        ref
            .read(adminQueueParallelControllerProvider.notifier)
            .dropConfirmed(confirmationSeq);
      }
    });
  }

  /// Abre el selector con el valor mostrado. «Save» con el mismo valor cierra
  /// sin pedir nada (decisión propia: no hay cambio que enviar ni que anunciar).
  Future<void> _onParallelTapped(int shown, int limit, bool isDesktop) async {
    final SessionState opened = ref.read(sessionControllerProvider);
    final int? chosen = await showParallelJobsPicker(
      context,
      isDesktop: isDesktop,
      current: shown,
      limit: limit,
    );
    if (chosen == null ||
        !mounted ||
        !_isSameSessionWith(opened, Permission.downloadsSettingsManage)) {
      return;
    }
    // Se compara con lo que se muestra ahora: otro admin pudo cambiarlo con
    // la hoja abierta, y guardar el valor antiguo sí es un cambio.
    if (chosen == _parallelShownNow) {
      return;
    }
    await ref
        .read(adminQueueParallelControllerProvider.notifier)
        .setMaxParallelJobs(chosen);
  }

  /// Tras un diálogo: la sesión es la misma que al abrirlo y conserva el permiso.
  bool _isSameSessionWith(SessionState opened, Permission permission) {
    final SessionState now = ref.read(sessionControllerProvider);
    return now.server?.url == opened.server?.url &&
        now.user?.id == opened.user?.id &&
        now.permissions.contains(permission);
  }

  /// Apagar reanuda sin preguntar; encender pide confirmación y «Cancel» no
  /// cambia nada (el interruptor sigue como estaba porque su valor viene del
  /// estado, no del toque).
  Future<void> _onPauseToggled(bool wantsPaused, bool isDesktop) async {
    final AdminQueuePauseController controller = ref.read(
      adminQueuePauseControllerProvider.notifier,
    );
    if (!wantsPaused) {
      await controller.setPaused(false);
      return;
    }
    final SessionState opened = ref.read(sessionControllerProvider);
    final bool confirmed = await showPauseQueueConfirm(
      context,
      isDesktop: isDesktop,
    );
    if (confirmed &&
        mounted &&
        _isSameSessionWith(opened, Permission.downloadsQueueManage)) {
      await controller.setPaused(true);
    }
  }

  /// Confirmación con N y M actuales y, al confirmar, el reintento. Si la cola
  /// cambió (409) la confirmación se reabre con la cifra nueva; con 0 no.
  Future<void> _onRetryTapped(
    int retryable,
    int permanent,
    bool isDesktop,
  ) async {
    final SessionState opened = ref.read(sessionControllerProvider);
    final AdminQueueRetryController controller = ref.read(
      adminQueueRetryControllerProvider.notifier,
    );
    int retryableNow = retryable;
    int permanentNow = permanent;
    bool countChanged = false;
    while (retryableNow > 0) {
      final int expected = retryableNow;
      AdminRetryFailedResult? outcome;
      Future<void>? pendingPost;
      final bool confirmed = await showRetryFailedConfirm(
        context,
        isDesktop: isDesktop,
        retryableCount: expected,
        permanentCount: permanentNow,
        countChanged: countChanged,
        onConfirm: () {
          // La hoja va por el navegador raíz y sobrevive a un cambio de
          // sesión: sin esta comprobación el POST saldría con otra identidad.
          if (!mounted ||
              !_isSameSessionWith(opened, Permission.downloadsQueueManage)) {
            return Future<void>.value();
          }
          return pendingPost = controller
              .retryFailed(expected)
              .then((AdminRetryFailedResult? result) => outcome = result);
        },
      );
      // Si la hoja se cerró por otra vía con el POST en vuelo, el resultado
      // se trata igualmente.
      final Future<void>? inFlightPost = pendingPost;
      if (inFlightPost != null) {
        await inFlightPost;
      }
      if ((!confirmed && outcome == null) ||
          !mounted ||
          !_isSameSessionWith(opened, Permission.downloadsQueueManage)) {
        return;
      }
      switch (outcome) {
        case AdminRetryFailedApplied(:final int retriedJobs):
          unawaited(
            SemanticsService.sendAnnouncement(
              View.of(context),
              AppStrings.adminRetryAnnouncement(retriedJobs),
              Directionality.of(context),
            ),
          );
          return;
        case AdminRetryFailedCountChanged(:final int retryableFailed):
          // M sale de la cola releída: cambió junto con N.
          final AdminQueueReading reading = await ref.read(
            adminDownloadsQueueLiveProvider.future,
          );
          if (!mounted ||
              !_isSameSessionWith(opened, Permission.downloadsQueueManage)) {
            return;
          }
          final AdminDownloadsQueueResult result = reading.result;
          if (result is AdminDownloadsQueueLoaded) {
            permanentNow = (result.queue.stats.failed - retryableFailed).clamp(
              0,
              result.queue.stats.failed,
            );
          }
          retryableNow = retryableFailed;
          countChanged = true;
        default:
          // El error queda en el banner (`adminQueueRetryControllerProvider`).
          return;
      }
    }
  }

  Future<void> _refresh() {
    ref.invalidate(adminDownloadsQueueLiveProvider);
    return ref.read(adminDownloadsQueueLiveProvider.future);
  }

  @override
  Widget build(BuildContext context) {
    final AsyncValue<AdminQueueReading> async = ref.watch(
      adminDownloadsQueueLiveProvider,
    );
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final String? serverUrl = ref.watch(
      sessionControllerProvider.select((s) => s.server?.url),
    );
    final String? userId = ref.watch(
      sessionControllerProvider.select((s) => s.user?.id),
    );
    // Riverpod conserva el valor anterior mientras recarga: cada lectura lleva
    // el sello de la sesión con que se pidió, y solo se usa (para pintarla o
    // como «última buena») si es la de ahora. Cualquier resultado, no solo
    // `Loaded`, vale: así un aviso se mantiene durante la relectura.
    bool isCurrent(AdminQueueReading r) => r.isFor(serverUrl, userId);
    _clearSelectionOnSessionChange(serverUrl, userId);
    _subscribe(serverUrl, userId);
    ref.listen(adminQueuePauseControllerProvider, _announcePauseChange);
    ref.listen(adminQueueParallelControllerProvider, _announceParallelChange);
    ref.listen(adminQueueRetryControllerProvider, _announceRetryChange);
    AdminQueueReading? reading = async.value;
    AdminDownloadsQueueResult? result = reading != null && isCurrent(reading)
        ? reading.result
        : null;
    // Un evento posterior a la lectura gana a esta; si la lectura lo alcanza,
    // el evento ya no hace falta.
    final AdminQueueReading? applied = _applied;
    if (applied != null && isCurrent(applied)) {
      final AdminDownloadsQueue appliedQueue =
          (applied.result as AdminDownloadsQueueLoaded).queue;
      if (result is AdminDownloadsQueueLoaded &&
          !appliedQueue.generatedAt.isAfter(result.queue.generatedAt)) {
        _applied = null;
      } else if (result is AdminDownloadsQueueLoaded) {
        reading = applied;
        result = applied.result;
      }
    } else {
      _applied = null;
    }
    _isForbidden = result is AdminDownloadsQueueForbidden;
    // Olvidar la última buena en cuanto se observa otra sesión: si no, al
    // volver a la primera (A→B→A) reaparecería una lectura vieja como «actual».
    final AdminQueueReading? staleLastGood = _lastGood;
    if (staleLastGood != null && !isCurrent(staleLastGood)) {
      _lastGood = null;
    }
    if (_isForbidden) {
      _lastGood = null;
      _applied = null;
    }
    if (result is AdminDownloadsQueueLoaded) {
      _lastGood = reading;
    }
    final AdminQueueReading? lastGood = _lastGood;
    final AdminDownloadsQueue? lastQueue =
        lastGood != null && isCurrent(lastGood)
        ? (lastGood.result as AdminDownloadsQueueLoaded).queue
        : null;
    // Su valor se lee más abajo y en el cuerpo; el `watch` está para que `build`
    // se repita cuando cambie la confirmación y se reevalúe la comprobación de
    // abajo. Como autoDispose, el controlador vive mientras algo lo escucha:
    // este `watch` (más el `listen` de arriba) lo sostiene entre que
    // `_readQueue` lo lee y la vista lo muestra.
    ref.watch(adminQueuePauseControllerProvider);
    final AdminQueueReading? fetched = async.value;
    ref.watch(adminQueueParallelControllerProvider);
    final AdminQueueReading? currentFetched =
        fetched != null && isCurrent(fetched) ? fetched : null;
    _dropConfirmedPauseIfSuperseded(currentFetched);
    _dropConfirmedParallelIfSuperseded(currentFetched);
    // Un fallo con cola anterior: las cifras siguen, con el aviso encima.
    List<Widget> failedOver(String message) => <Widget>[
      _QueueError(message: message, onRetry: _refresh),
      if (lastQueue != null) ..._loadedBody(lastQueue, shell),
    ];
    final List<Widget> body = switch (result) {
      null =>
        async.hasError
            ? failedOver(AppStrings.adminQueueLoadFailed)
            : <Widget>[
                if (lastQueue != null)
                  ..._loadedBody(lastQueue, shell)
                else
                  const _QueueLoading(),
              ],
      AdminDownloadsQueueLoaded(:final AdminDownloadsQueue queue) =>
        _loadedBody(queue, shell),
      AdminDownloadsQueueForbidden() => <Widget>[
        _QueueError(message: AppStrings.adminQueueForbidden),
      ],
      AdminDownloadsQueueUnavailable() => failedOver(
        AppStrings.adminQueueUnavailable,
      ),
      AdminDownloadsQueueFailure() => failedOver(
        AppStrings.adminQueueLoadFailed,
      ),
    };

    return SubPage(
      title: AppStrings.adminQueueTitle,
      lead: AppStrings.adminQueueLead,
      isAdmin: true,
      onRefresh: _isForbidden ? null : _refresh,
      children: body,
    );
  }

  String _retrySubtitle(AdminQueueStats stats) {
    if (stats.retryableFailed > 0) {
      return AppStrings.adminRetryableCount(stats.retryableFailed);
    }
    return stats.failed > 0
        ? AppStrings.adminNothingToRetry
        : AppStrings.adminNoFailedDownloads;
  }

  List<Widget> _loadedBody(AdminDownloadsQueue queue, MeloraShell shell) {
    final AdminQueueStats stats = queue.stats;
    final bool isDesktop = shell == MeloraShell.desktop;
    final String? selectedAccountId = _selectedAccountId;
    final AdminQueuePauseState pause = ref.watch(
      adminQueuePauseControllerProvider,
    );
    final bool canManage = ref.watch(
      sessionControllerProvider.select(
        (s) => s.permissions.contains(Permission.downloadsQueueManage),
      ),
    );
    // Sin el permiso el valor se ve (lo lee quien tiene `queue.read`) pero la
    // fila no se toca: no se oculta.
    final bool canChangeParallel = ref.watch(
      sessionControllerProvider.select(
        (s) => s.permissions.contains(Permission.downloadsSettingsManage),
      ),
    );
    final AdminQueueParallelState parallel = ref.watch(
      adminQueueParallelControllerProvider,
    );
    final int parallelShown = parallel.displayedMaxParallelJobs(
      queue.maxParallelJobs,
    );
    final int parallelLimit = parallel.displayedLimit(
      queue.maxParallelJobsLimit,
    );
    _parallelShownNow = parallelShown;
    final AdminQueueParallelError? parallelError = parallel.error;
    final AdminQueuePauseError? pauseError = pause.error;
    // La respuesta del servidor gana a la lectura hasta `dropConfirmed`.
    final AdminQueuePause serverPause = pause.confirmed ?? queue.pause;
    final bool isPausedShown = pause.displayedPaused(queue.pause.isPaused);
    final Widget accounts = queue.accounts.isEmpty
        ? SettingsGroup(
            shell: shell,
            title: AppStrings.adminJobsByAccount,
            rows: <SettingsRow>[
              SettingsRow.label(
                label: AppStrings.adminQueueIdle,
                subtitle: AppStrings.adminQueueIdleSub,
                labelColor: AppColors.textSecondary,
              ),
            ],
          )
        : isDesktop
        ? _AccountsTable(
            selectedAccountId: _selectedAccountId,
            onSelect: (AdminQueueAccount account) => setState(() {
              _selectedAccountId = account.userId == _selectedAccountId
                  ? null
                  : account.userId;
              _selectedAccountName = account.displayName;
            }),
            accounts: queue.accounts,
            avatars: <Uint8List?>[
              for (final AdminQueueAccount account in queue.accounts)
                _photoOf(account),
            ],
          )
        : SettingsGroup(
            shell: shell,
            title: AppStrings.adminJobsByAccount,
            rows: <SettingsRow>[
              for (final AdminQueueAccount account in queue.accounts)
                _accountRow(account),
            ],
          );
    final Widget settingsGroup = SettingsGroup(
      shell: shell,
      title: AppStrings.adminQueueSettings,
      rows: <SettingsRow>[
        // Sin permiso de gestión el control se oculta, no se deshabilita.
        if (canManage)
          SettingsRow.toggle(
            label: AppStrings.adminPauseQueue,
            subtitle: _pauseSubtitle(isPausedShown, serverPause),
            toggleValue: isPausedShown,
            // Con una petición en vuelo el toggle ya muestra lo pedido; se
            // deshabilita para que un toque no se pierda en silencio.
            onToggleChanged: pause.isInFlight
                ? null
                : (bool wantsPaused) =>
                      unawaited(_onPauseToggled(wantsPaused, isDesktop)),
          ),
        SettingsRow.value(
          label: AppStrings.adminMaxParallelJobs,
          value: '$parallelShown',
          // Con una petición en vuelo la fila ya muestra lo pedido y no se toca.
          onTap: canChangeParallel && !parallel.isInFlight
              ? () => unawaited(
                  _onParallelTapped(parallelShown, parallelLimit, isDesktop),
                )
              : null,
        ),
        SettingsRow.label(
          label: AppStrings.adminRetryFailedJobs,
          subtitle: _retrySubtitle(stats),
          // El texto distingue los tres estados, no solo la atenuación.
          isDimmed: stats.retryableFailed == 0,
          onTap: canManage && stats.retryableFailed > 0
              ? widget.onRetryFailed ??
                    () => unawaited(
                      _onRetryTapped(
                        stats.retryableFailed,
                        stats.failed - stats.retryableFailed,
                        isDesktop,
                      ),
                    )
              : null,
        ),
      ],
    );
    // Persistente junto al interruptor: sigue hasta el siguiente intento.
    final AdminQueueRetryError? storedRetryError = ref
        .watch(adminQueueRetryControllerProvider)
        .error;
    // «Nothing left» describe el estado de entonces: si ahora hay reintentables
    // el aviso contradiría a la fila.
    final AdminQueueRetryError? retryError =
        storedRetryError == AdminQueueRetryError.nothingLeft &&
            stats.retryableFailed > 0
        ? null
        : storedRetryError;
    final Widget settings =
        pauseError == null && parallelError == null && retryError == null
        ? settingsGroup
        : Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              settingsGroup,
              if (pauseError != null) ...<Widget>[
                const SizedBox(height: 12),
                AdminFlowBanner(
                  _pauseErrorText(pauseError),
                  radius: isDesktop ? 12 : 14,
                  key: const ValueKey<String>('pause-error'),
                ),
              ],
              if (parallelError != null) ...<Widget>[
                const SizedBox(height: 12),
                AdminFlowBanner(
                  _parallelErrorText(parallelError),
                  radius: isDesktop ? 12 : 14,
                  key: const ValueKey<String>('parallel-error'),
                ),
              ],
              if (retryError != null) ...<Widget>[
                const SizedBox(height: 12),
                AdminFlowBanner(
                  _retryErrorText(retryError),
                  radius: isDesktop ? 12 : 14,
                  key: const ValueKey<String>('retry-error'),
                ),
              ],
            ],
          );
    return <Widget>[
      // La de pausa va primero (el orden de las maquetas no define el caso
      // de pausa y freno a la vez; es decisión del encargo).
      if (isPausedShown) _PausedNote(isDesktop: isDesktop),
      if (queue.brake.state != AdminQueueBrakeState.none)
        _BrakeNote(brake: queue.brake),
      SubPageStats(
        stats: <SubPageStat>[
          SubPageStat(
            label: AppStrings.availabilityLabel(
              Availability.downloading,
              shell,
            ),
            value: '${stats.downloading}',
            color: AppColors.blueLight,
          ),
          SubPageStat(
            label: AppStrings.availabilityLabel(Availability.queued, shell),
            value: '${stats.queued}',
            color: AppColors.warningLight,
          ),
          SubPageStat(
            label: AppStrings.adminQueueFailedStat,
            value: '${stats.failed}',
            color: AppColors.failedLight,
          ),
        ],
      ),
      // D01 de escritorio: tabla y ajustes lado a lado (`.two`, 1.25fr / 1fr).
      // Con el panel abierto (D05) los ajustes bajan bajo la tabla para que
      // tabla y panel se vean a la vez.
      if (isDesktop && selectedAccountId != null)
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: <Widget>[
                  accounts,
                  const SizedBox(height: 22),
                  settings,
                ],
              ),
            ),
            const SizedBox(width: 24),
            Container(
              key: const ValueKey<String>('queue-account-panel'),
              width: _accountPanelWidth,
              padding: const EdgeInsets.all(_accountPanelPadding),
              decoration: BoxDecoration(
                color: AppColors.desktopChrome,
                border: Border(left: BorderSide(color: AppColors.rowDivider)),
              ),
              child: AdminAccountQueueScreen(
                key: ValueKey<String>(selectedAccountId),
                accountId: selectedAccountId,
                initialName: _selectedAccountName,
                onClose: () => setState(() => _selectedAccountId = null),
              ),
            ),
          ],
        )
      else if (isDesktop)
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Expanded(flex: 5, child: accounts),
            const SizedBox(width: 22),
            Expanded(flex: 4, child: settings),
          ],
        )
      else ...<Widget>[accounts, settings],
    ];
  }

  /// Quién y cuándo pausó solo se dice si el servidor ya confirmó la pausa: en
  /// el optimista aún no hay autor ni hora y se queda el texto de siempre.
  static String _pauseSubtitle(bool isPausedShown, AdminQueuePause server) {
    final DateTime? pausedAt = server.pausedAt?.toLocal();
    if (!isPausedShown || !server.isPaused || pausedAt == null) {
      return AppStrings.adminPauseQueueSub;
    }
    final String time = _localClock(pausedAt);
    return switch (server.pausedBy) {
      AdminQueuePauseAuthorAccount(:final String displayName) =>
        AppStrings.adminPauseQueueSubPausedBy(time, displayName),
      AdminQueuePauseAuthorDeleted() => AppStrings.adminPauseQueueSubPausedBy(
        time,
        null,
      ),
      null => AppStrings.adminPauseQueueSubPausedAt(time),
    };
  }

  static String _pauseErrorText(AdminQueuePauseError error) => switch (error) {
    AdminQueuePauseError.forbidden => AppStrings.adminQueueForbidden,
    AdminQueuePauseError.unavailable => AppStrings.adminQueueUnavailable,
    AdminQueuePauseError.failed => AppStrings.adminPauseFailed,
  };

  static String _retryErrorText(AdminQueueRetryError error) => switch (error) {
    AdminQueueRetryError.tooMany => AppStrings.adminRetryTooMany,
    AdminQueueRetryError.forbidden => AppStrings.adminQueueForbidden,
    AdminQueueRetryError.unavailable => AppStrings.adminQueueUnavailable,
    AdminQueueRetryError.failed => AppStrings.adminRetryFailed,
    AdminQueueRetryError.nothingLeft => AppStrings.adminRetryNothingLeft,
  };

  /// Anuncia el error del reintento cuando aparece.
  void _announceRetryChange(
    AdminQueueRetryState? previous,
    AdminQueueRetryState next,
  ) {
    final AdminQueueRetryError? error = next.error;
    if (error == null || error == previous?.error) {
      return;
    }
    unawaited(
      SemanticsService.sendAnnouncement(
        View.of(context),
        _retryErrorText(error),
        Directionality.of(context),
      ),
    );
  }

  static String _parallelErrorText(AdminQueueParallelError error) =>
      switch (error) {
        AdminQueueParallelError.forbidden => AppStrings.adminQueueForbidden,
        AdminQueueParallelError.unavailable => AppStrings.adminQueueUnavailable,
        AdminQueueParallelError.outOfRange ||
        AdminQueueParallelError.failed => AppStrings.adminParallelFailed,
      };

  /// Anuncia el error que aparece y la confirmación del servidor; la fila ya
  /// cambió antes (optimista).
  void _announceParallelChange(
    AdminQueueParallelState? previous,
    AdminQueueParallelState next,
  ) {
    final String? message;
    if (next.error != null && next.error != previous?.error) {
      message = _parallelErrorText(next.error!);
    } else if (next.confirmed != null &&
        !identical(next.confirmed, previous?.confirmed)) {
      message = AppStrings.adminParallelAnnouncement(
        next.confirmed!.maxParallelJobs,
      );
    } else {
      return;
    }
    unawaited(
      SemanticsService.sendAnnouncement(
        View.of(context),
        message,
        Directionality.of(context),
      ),
    );
  }

  /// Anuncia lo que la vista no dice sola: el error que aparece y la
  /// confirmación del servidor. El interruptor ya cambió antes (optimista).
  void _announcePauseChange(
    AdminQueuePauseState? previous,
    AdminQueuePauseState next,
  ) {
    final String? message;
    if (next.error != null && next.error != previous?.error) {
      message = _pauseErrorText(next.error!);
    } else if (next.confirmed != null &&
        !identical(next.confirmed, previous?.confirmed)) {
      message = next.confirmed!.isPaused
          ? AppStrings.adminPausedAnnouncement
          : AppStrings.adminResumedAnnouncement;
    } else {
      return;
    }
    unawaited(
      SemanticsService.sendAnnouncement(
        View.of(context),
        message,
        Directionality.of(context),
      ),
    );
  }

  Uint8List? _photoOf(AdminQueueAccount account) {
    final String? version = account.avatarVersion;
    return version == null
        ? null
        : ref
              .watch(
                otherUserAvatarBytesProvider((
                  userId: account.userId,
                  version: version,
                )),
              )
              .value;
  }

  SettingsRow _accountRow(AdminQueueAccount account) {
    final Uint8List? photo = _photoOf(account);
    return SettingsRow.label(
      label: account.displayName,
      subtitle: AppStrings.adminJobCount(account.jobs),
      leadingInitials: adminInitialsOf(account.displayName),
      leadingGradient: adminAvatarGradient(account.userId),
      leadingImageBytes: photo,
      showChevron: true,
      // Móvil: ruta empujada (05). En escritorio la tabla aún no navega.
      onTap: () => unawaited(
        context.push(
          Routes.adminAccountQueue(account.userId),
          extra: account.displayName,
        ),
      ),
      tag: account.isActive
          ? AppStrings.adminJobActive
          : AppStrings.adminJobQueued,
      tagColor: account.isActive ? AppColors.blueLight : AppColors.warningLight,
    );
  }
}

/// D01 de escritorio: tabla «Account · Jobs · State · ›». Tocar una fila abre
/// su ficha en el panel de la derecha (D05) y la deja resaltada (`.tr.sel`).
class _AccountsTable extends StatelessWidget {
  const _AccountsTable({
    required this.accounts,
    required this.avatars,
    required this.selectedAccountId,
    required this.onSelect,
  });

  final List<AdminQueueAccount> accounts;
  final List<Uint8List?> avatars;
  final String? selectedAccountId;
  final ValueChanged<AdminQueueAccount> onSelect;

  // `.cq`: `2.4fr 1fr 1fr 28px`, gap 14 (`m24c-desktop.html`).
  static const int _accountFlex = 24;
  static const int _jobsFlex = 10;
  static const int _stateFlex = 10;
  static const double _chevronWidth = 28;
  static const double _columnGap = 14;
  static const double _cardRadius = 16;

  @override
  Widget build(BuildContext context) {
    Widget header(String text, int flex) => Expanded(
      flex: flex,
      child: Text(
        text.toUpperCase(),
        style: AppTypography.overline.copyWith(
          fontSize: 10.5,
          color: AppColors.textFaint,
        ),
      ),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text(
          AppStrings.adminJobsByAccount.toUpperCase(),
          style: AppTypography.overline.copyWith(color: AppColors.textFaint),
        ),
        const SizedBox(height: 9),
        ClipRRect(
          borderRadius: BorderRadius.circular(_cardRadius),
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: AppColors.surface,
              borderRadius: BorderRadius.circular(_cardRadius),
              border: Border.all(color: AppColors.cardBorder),
            ),
            child: Column(
              children: <Widget>[
                Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 18,
                    vertical: 10,
                  ),
                  child: Row(
                    children: <Widget>[
                      header(AppStrings.adminQueueColumnAccount, _accountFlex),
                      const SizedBox(width: _columnGap),
                      header(AppStrings.adminQueueColumnJobs, _jobsFlex),
                      const SizedBox(width: _columnGap),
                      header(AppStrings.adminQueueColumnState, _stateFlex),
                      const SizedBox(width: _columnGap),
                      const SizedBox(width: _chevronWidth),
                    ],
                  ),
                ),
                for (int i = 0; i < accounts.length; i++) _row(accounts[i], i),
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _row(AdminQueueAccount account, int index) {
    final Color tagColor = account.isActive
        ? AppColors.blueLight
        : AppColors.warningLight;
    final bool isSelected = account.userId == selectedAccountId;
    return Semantics(
      button: true,
      selected: isSelected,
      child: MouseRegion(
        cursor: SystemMouseCursors.click,
        child: GestureDetector(
          key: ValueKey<String>('queue-account-row-${account.userId}'),
          behavior: HitTestBehavior.opaque,
          onTap: () => onSelect(account),
          child: Container(
            constraints: const BoxConstraints(minHeight: 58),
            padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 8),
            decoration: BoxDecoration(
              color: isSelected
                  ? AppColors.tint(AppColors.textPrimary, 0.05)
                  : null,
              border: Border(
                top: BorderSide(color: AppColors.rowDivider),
                // `inset 3px 0 0 #2E7BFF`: la marca no depende solo del fondo.
                left: isSelected
                    ? BorderSide(color: AppColors.blue, width: 3)
                    : BorderSide.none,
              ),
            ),
            child: _rowContent(account, index, tagColor),
          ),
        ),
      ),
    );
  }

  Widget _rowContent(AdminQueueAccount account, int index, Color tagColor) {
    return Row(
      children: <Widget>[
        Expanded(
          flex: _accountFlex,
          child: Row(
            children: <Widget>[
              AccountTile(
                initials: adminInitialsOf(account.displayName),
                gradient: adminAvatarGradient(account.userId),
                imageBytes: avatars[index],
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Text(
                  account.displayName,
                  style: AppTypography.listTitle,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ],
          ),
        ),
        const SizedBox(width: _columnGap),
        Expanded(
          flex: _jobsFlex,
          child: Text(
            AppStrings.adminJobCount(account.jobs),
            style: AppTypography.caption.copyWith(
              fontSize: 13,
              color: AppColors.textSecondary,
            ),
          ),
        ),
        const SizedBox(width: _columnGap),
        Expanded(
          flex: _stateFlex,
          child: Align(
            alignment: Alignment.centerLeft,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
              decoration: BoxDecoration(
                color: AppColors.tint(tagColor, 0.16),
                borderRadius: BorderRadius.circular(99),
              ),
              child: Text(
                account.isActive
                    ? AppStrings.adminJobActive
                    : AppStrings.adminJobQueued,
                style: AppTypography.badge.copyWith(
                  fontSize: 10.5,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 0,
                  color: tagColor,
                ),
              ),
            ),
          ),
        ),
        const SizedBox(width: _columnGap),
        const SizedBox(
          width: _chevronWidth,
          child: Align(
            alignment: Alignment.centerRight,
            child: AccountChevron(),
          ),
        ),
      ],
    );
  }
}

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

  static String _clock(DateTime local) => _localClock(local);
}

/// Hora local «HH:mm» de la nota del freno y del subtítulo de la pausa.
String _localClock(DateTime local) =>
    '${local.hour.toString().padLeft(2, '0')}:'
    '${local.minute.toString().padLeft(2, '0')}';

/// `.note.info` del marco 04: la cola está pausada para todas las cuentas.
/// Sin región en vivo: el anuncio lo da `_announcePauseChange`, y una región
/// se anunciaría también al abrir la pantalla con la cola ya en pausa.
class _PausedNote extends StatelessWidget {
  const _PausedNote({required this.isDesktop});

  final bool isDesktop;

  @override
  Widget build(BuildContext context) {
    final TextStyle style = AppTypography.caption.copyWith(
      fontSize: 12.5,
      height: 1.5,
      color: AppColors.blueNote,
    );
    // Móvil separa las dos frases con salto de línea; escritorio las une.
    return Semantics(
      container: true,
      child: Container(
        key: const ValueKey<String>('paused-note'),
        padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
        decoration: BoxDecoration(
          color: AppColors.tint(AppColors.blue, 0.10),
          borderRadius: BorderRadius.circular(isDesktop ? 12 : 14),
          border: Border.all(color: AppColors.tint(AppColors.blue, 0.30)),
        ),
        child: Text.rich(
          TextSpan(
            style: style,
            children: <InlineSpan>[
              TextSpan(
                text: AppStrings.adminQueuePausedNoteTitle,
                style: style.copyWith(fontWeight: FontWeight.w700),
              ),
              TextSpan(
                text:
                    '${isDesktop ? ' ' : '\n'}'
                    '${AppStrings.adminQueuePausedNoteBody}',
              ),
            ],
          ),
        ),
      ),
    );
  }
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
            Expanded(
              child: Text(
                AppStrings.adminQueueLoading,
                style: AppTypography.body,
              ),
            ),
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
