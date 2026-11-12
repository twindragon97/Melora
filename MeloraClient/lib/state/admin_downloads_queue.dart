import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/admin_downloads_queue_repository.dart';
import '../domain/server_artwork.dart';
import '../domain/user.dart';
import 'artwork_store.dart';
import 'session_controller.dart';

/// Resultado de una lectura de la cola junto con la sesión con que se pidió.
/// Riverpod conserva el valor anterior mientras recarga; con el sello la vista
/// sabe si ese valor es de la sesión actual sin llevar estado propio.
class AdminQueueReading {
  const AdminQueueReading({
    required this.serverUrl,
    required this.userId,
    required this.result,
    this.confirmationSeqAtRequest = 0,
    this.parallelConfirmationSeqAtRequest = 0,
  });

  final String? serverUrl;
  final String? userId;
  final AdminDownloadsQueueResult result;

  /// [AdminQueuePauseState.confirmationSeq] cuando se lanzó la lectura. Si es
  /// al menos el de una confirmación, la lectura se pidió después de ella.
  final int confirmationSeqAtRequest;

  /// Lo mismo para [AdminQueueParallelState.confirmationSeq]. Es un contador
  /// aparte del de la pausa: así una confirmación de una no suelta ni retiene
  /// la otra.
  final int parallelConfirmationSeqAtRequest;

  /// Si la lectura se hizo con esta sesión (servidor y usuario).
  bool isFor(String? serverUrl, String? userId) =>
      this.serverUrl == serverUrl && this.userId == userId;
}

/// Lectura de la entrada del perfil (`GET /admin/downloads/queue`): con
/// `register=false`, para que abrir el perfil no suscriba al tiempo real 90 s.
/// `autoDispose`. Los fallos son valores de [AdminDownloadsQueueResult], no
/// `AsyncError`: reintentar lo decide la persona. Invalidarla conserva el valor
/// anterior mientras recarga.
final adminDownloadsQueueProvider =
    FutureProvider.autoDispose<AdminQueueReading>(
      (Ref ref) => _readQueue(ref, register: false),
    );

/// Lectura de la pantalla de la cola: igual que la anterior pero con
/// `register=true`, que anota la sesión 90 s para recibir
/// `admin.downloads_queue.changed`. Cada lectura renueva la anotación.
final adminDownloadsQueueLiveProvider =
    FutureProvider.autoDispose<AdminQueueReading>(
      (Ref ref) => _readQueue(ref, register: true),
    );

/// Lectura de la ficha de una cuenta con la sesión con que se pidió (misma
/// idea que [AdminQueueReading]).
class AdminAccountReading {
  const AdminAccountReading({
    required this.serverUrl,
    required this.userId,
    required this.result,
  });

  final String? serverUrl;

  /// El usuario de la sesión, no la cuenta mirada.
  final String? userId;
  final AdminAccountQueueResult result;

  bool isFor(String? serverUrl, String? userId) =>
      this.serverUrl == serverUrl && this.userId == userId;
}

/// Ficha de la cuenta [accountId] (`GET .../queue/accounts/{id}`). Siempre con
/// `register=true`: la ficha abierta quiere el tiempo real de esa cuenta.
/// `autoDispose`; los fallos son valores, no `AsyncError`.
final adminAccountQueueProvider = FutureProvider.autoDispose
    .family<AdminAccountReading, String>(_readAccountQueue);

Future<AdminAccountReading> _readAccountQueue(Ref ref, String accountId) async {
  final String? baseUrl = ref.watch(
    sessionControllerProvider.select((s) => s.server?.url),
  );
  final String? userId = ref.watch(
    sessionControllerProvider.select((s) => s.user?.id),
  );
  final bool canRead = ref.watch(
    sessionControllerProvider.select(
      (s) => s.permissions.contains(Permission.downloadsQueueRead),
    ),
  );
  AdminAccountReading stamped(AdminAccountQueueResult result) =>
      AdminAccountReading(serverUrl: baseUrl, userId: userId, result: result);
  if (baseUrl == null) {
    return stamped(const AdminAccountQueueFailure());
  }
  if (!canRead) {
    return stamped(const AdminAccountQueueForbidden());
  }
  final AdminAccountQueueResult result = await ref
      .watch(adminDownloadsQueueRepositoryProvider)
      .fetchAccountQueue(baseUrl: baseUrl, userId: accountId, register: true);
  // Las filas pintan la carátula desde el almacén, no desde el trabajo.
  if (result is AdminAccountQueueLoaded && ref.mounted) {
    ref.read(artworkStoreProvider.notifier).mergeAll(<ServerArtwork>[
      for (final AdminAccountJob job in result.queue.jobs)
        if (job.artwork != null) job.artwork!,
    ]);
  }
  return stamped(result);
}

/// Por qué falló el último intento de pausar o reanudar. Es la marca de error
/// persistente de la guía de feedback: sigue hasta el siguiente intento o hasta
/// que se cierra la pantalla.
enum AdminQueuePauseError {
  /// `403`: puede que la sesión ya no tenga permiso.
  forbidden,

  /// `503 unavailable`.
  unavailable,

  /// Red, cuerpo ilegible o código desconocido.
  failed,
}

/// Estado del interruptor de la pausa global (M24c-2). Es una capa sobre la
/// lectura de la cola, no una copia de ella.
class AdminQueuePauseState {
  const AdminQueuePauseState({
    this.pendingTarget,
    this.confirmed,
    this.error,
    this.confirmationSeq = 0,
  });

  /// Lo que la persona pidió mientras la petición vuela; `null` si no hay
  /// ninguna en vuelo.
  final bool? pendingTarget;

  /// Lo que contestó el servidor al último intento. Gana a la lectura de la
  /// cola hasta que [isSupersededBy] diga que algo más fiable lo alcanzó.
  final AdminQueuePause? confirmed;

  /// Número de la última confirmación recibida; nunca baja durante la vida del
  /// controlador. Las lecturas lo llevan sellado al pedirse (ver
  /// [AdminQueueReading.confirmationSeqAtRequest]).
  final int confirmationSeq;

  /// Si una lectura puede quitarle el mando a [confirmed]. Coincidir con la
  /// confirmación no arriesga nada. Discrepar solo cuenta si se pidió después
  /// de confirmar: una lectura anterior al `PUT` puede contestar tarde con el
  /// valor viejo, y el reloj no sirve para distinguirla.
  bool isSupersededBy({
    required bool isPaused,
    required int requestedAtConfirmationSeq,
  }) {
    final AdminQueuePause? pause = confirmed;
    if (pause == null) {
      return false;
    }
    return pause.isPaused == isPaused ||
        requestedAtConfirmationSeq >= confirmationSeq;
  }

  /// `null` si el último intento salió bien o no hay ninguno.
  final AdminQueuePauseError? error;

  bool get isInFlight => pendingTarget != null;

  /// Lo que pinta el interruptor: lo pedido mientras vuela (gana a cualquier
  /// evento en tiempo real), después lo confirmado y, si no hay nada, la
  /// lectura [fromReading]. Tras un fallo ya no hay pedido: vuelve al valor
  /// anterior.
  bool displayedPaused(bool fromReading) =>
      pendingTarget ?? confirmed?.isPaused ?? fromReading;
}

class AdminQueuePauseController extends Notifier<AdminQueuePauseState> {
  @override
  AdminQueuePauseState build() {
    // El interruptor es de la sesión: cambiar de servidor o de cuenta lo
    // reinicia (una respuesta en vuelo se descarta con el sello de abajo).
    ref.watch(sessionControllerProvider.select((s) => s.server?.url));
    ref.watch(sessionControllerProvider.select((s) => s.user?.id));
    return const AdminQueuePauseState();
  }

  /// Pausa (`true`) o reanuda (`false`). Un segundo toque con una petición en
  /// vuelo se ignora.
  Future<void> setPaused(bool paused) async {
    if (state.isInFlight) {
      return;
    }
    final SessionState session = ref.read(sessionControllerProvider);
    final String? serverUrl = session.server?.url;
    final String? userId = session.user?.id;
    state = AdminQueuePauseState(
      pendingTarget: paused,
      confirmed: state.confirmed,
      confirmationSeq: state.confirmationSeq,
    );
    final AdminQueuePauseResult result = serverUrl == null
        ? const AdminQueuePauseFailure()
        : await ref
              .read(adminDownloadsQueueRepositoryProvider)
              .setPaused(baseUrl: serverUrl, paused: paused);
    if (!ref.mounted) {
      return;
    }
    // Mismo sello que `AdminQueueReading.isFor`: la respuesta de otra sesión
    // no se pinta.
    final SessionState now = ref.read(sessionControllerProvider);
    final AdminQueueReading stamp = AdminQueueReading(
      serverUrl: serverUrl,
      userId: userId,
      result: const AdminDownloadsQueueFailure(),
    );
    if (!stamp.isFor(now.server?.url, now.user?.id)) {
      return;
    }
    switch (result) {
      case AdminQueuePauseApplied(:final AdminQueuePause pause):
        state = AdminQueuePauseState(
          confirmed: pause,
          confirmationSeq: state.confirmationSeq + 1,
        );
        // Una lectura en vuelo es anterior a esta confirmación: se relanza para
        // que haya pronto una posterior con la que reconciliar.
        ref.invalidate(adminDownloadsQueueLiveProvider);
      case AdminQueuePauseForbidden():
        state = AdminQueuePauseState(
          confirmed: state.confirmed,
          confirmationSeq: state.confirmationSeq,
          error: AdminQueuePauseError.forbidden,
        );
        // Que la cola relea: si de verdad se perdió el permiso, el `GET`
        // contesta 403 y la pantalla lo trata como siempre.
        ref
          ..invalidate(adminDownloadsQueueProvider)
          ..invalidate(adminDownloadsQueueLiveProvider);
      case AdminQueuePauseUnavailable():
        state = AdminQueuePauseState(
          confirmed: state.confirmed,
          confirmationSeq: state.confirmationSeq,
          error: AdminQueuePauseError.unavailable,
        );
      case AdminQueuePauseFailure():
        state = AdminQueuePauseState(
          confirmed: state.confirmed,
          confirmationSeq: state.confirmationSeq,
          error: AdminQueuePauseError.failed,
        );
    }
  }

  /// La pantalla ya muestra algo que supera a la confirmación número [seq]
  /// ([AdminQueuePauseState.isSupersededBy]). Si entretanto hubo otra
  /// confirmación, no se toca.
  void dropConfirmed(int seq) {
    if (state.confirmed == null || seq != state.confirmationSeq) {
      return;
    }
    state = AdminQueuePauseState(
      pendingTarget: state.pendingTarget,
      error: state.error,
      confirmationSeq: state.confirmationSeq,
    );
  }
}

/// `autoDispose`: vive lo que la pantalla de la cola. Si sobreviviera a ella,
/// una confirmación o una marca de error viejas reaparecerían al volver, y
/// podrían ganarle a una lectura fresca (otro admin pudo cambiar la pausa).
final NotifierProvider<AdminQueuePauseController, AdminQueuePauseState>
adminQueuePauseControllerProvider =
    NotifierProvider.autoDispose<
      AdminQueuePauseController,
      AdminQueuePauseState
    >(AdminQueuePauseController.new);

/// Por qué falló el último intento de cambiar «Maximum parallel jobs». Marca de
/// error persistente, como [AdminQueuePauseError].
enum AdminQueueParallelError {
  /// `422`: el valor se salió del rango del servidor.
  outOfRange,

  /// `403`: puede que la sesión ya no tenga permiso.
  forbidden,

  /// `503 unavailable`.
  unavailable,

  /// Red, `401`, cuerpo ilegible o código desconocido.
  failed,
}

/// Estado del selector «Maximum parallel jobs» (M24c-3): misma forma que
/// [AdminQueuePauseState], con su propio [confirmationSeq].
class AdminQueueParallelState {
  const AdminQueueParallelState({
    this.pendingTarget,
    this.confirmed,
    this.error,
    this.confirmationSeq = 0,
  });

  /// Lo que la persona pidió mientras la petición vuela.
  final int? pendingTarget;

  /// Lo que contestó el servidor al último intento.
  final AdminQueueParallelSetting? confirmed;

  /// Número de la última confirmación recibida; nunca baja.
  final int confirmationSeq;

  final AdminQueueParallelError? error;

  bool get isInFlight => pendingTarget != null;

  /// Igual que [AdminQueuePauseState.isSupersededBy]: coincidir suelta;
  /// discrepar solo si la lectura se pidió después de confirmar.
  bool isSupersededBy({
    required int maxParallelJobs,
    required int requestedAtConfirmationSeq,
  }) {
    final AdminQueueParallelSetting? setting = confirmed;
    if (setting == null) {
      return false;
    }
    return setting.maxParallelJobs == maxParallelJobs ||
        requestedAtConfirmationSeq >= confirmationSeq;
  }

  /// Lo pedido mientras vuela, después lo confirmado y, si no hay nada, la
  /// lectura [fromReading].
  int displayedMaxParallelJobs(int fromReading) =>
      pendingTarget ?? confirmed?.maxParallelJobs ?? fromReading;

  /// Tope que se muestra: el del servidor en su última confirmación, si no el
  /// de la lectura.
  int displayedLimit(int fromReading) => confirmed?.limit ?? fromReading;
}

class AdminQueueParallelController extends Notifier<AdminQueueParallelState> {
  @override
  AdminQueueParallelState build() {
    ref.watch(sessionControllerProvider.select((s) => s.server?.url));
    ref.watch(sessionControllerProvider.select((s) => s.user?.id));
    return const AdminQueueParallelState();
  }

  /// Un segundo toque con una petición en vuelo se ignora.
  Future<void> setMaxParallelJobs(int value) async {
    if (state.isInFlight) {
      return;
    }
    final SessionState session = ref.read(sessionControllerProvider);
    final String? serverUrl = session.server?.url;
    final String? userId = session.user?.id;
    state = AdminQueueParallelState(
      pendingTarget: value,
      confirmed: state.confirmed,
      confirmationSeq: state.confirmationSeq,
    );
    final AdminQueueParallelResult result = serverUrl == null
        ? const AdminQueueParallelFailure()
        : await ref
              .read(adminDownloadsQueueRepositoryProvider)
              .setMaxParallelJobs(baseUrl: serverUrl, value: value);
    if (!ref.mounted) {
      return;
    }
    final SessionState now = ref.read(sessionControllerProvider);
    final AdminQueueReading stamp = AdminQueueReading(
      serverUrl: serverUrl,
      userId: userId,
      result: const AdminDownloadsQueueFailure(),
    );
    if (!stamp.isFor(now.server?.url, now.user?.id)) {
      return;
    }
    AdminQueueParallelState failed(AdminQueueParallelError error) =>
        AdminQueueParallelState(
          confirmed: state.confirmed,
          confirmationSeq: state.confirmationSeq,
          error: error,
        );
    switch (result) {
      case AdminQueueParallelApplied(:final AdminQueueParallelSetting setting):
        state = AdminQueueParallelState(
          confirmed: setting,
          confirmationSeq: state.confirmationSeq + 1,
        );
        ref.invalidate(adminDownloadsQueueLiveProvider);
      case AdminQueueParallelForbidden():
        state = failed(AdminQueueParallelError.forbidden);
        ref
          ..invalidate(adminDownloadsQueueProvider)
          ..invalidate(adminDownloadsQueueLiveProvider);
      case AdminQueueParallelOutOfRange():
        state = failed(AdminQueueParallelError.outOfRange);
      case AdminQueueParallelUnavailable():
        state = failed(AdminQueueParallelError.unavailable);
      case AdminQueueParallelFailure():
        state = failed(AdminQueueParallelError.failed);
    }
  }

  /// La pantalla ya muestra algo que supera a la confirmación número [seq].
  void dropConfirmed(int seq) {
    if (state.confirmed == null || seq != state.confirmationSeq) {
      return;
    }
    state = AdminQueueParallelState(
      pendingTarget: state.pendingTarget,
      error: state.error,
      confirmationSeq: state.confirmationSeq,
    );
  }
}

/// `autoDispose`, por la misma razón que el de la pausa.
final NotifierProvider<AdminQueueParallelController, AdminQueueParallelState>
adminQueueParallelControllerProvider =
    NotifierProvider.autoDispose<
      AdminQueueParallelController,
      AdminQueueParallelState
    >(AdminQueueParallelController.new);

/// Por qué falló el último «Retry failed jobs». Marca de error persistente: sigue
/// hasta el siguiente intento o hasta que se cierra la pantalla.
enum AdminQueueRetryError {
  /// `422 downloads.retry_too_many`.
  tooMany,

  /// `403`: puede que la sesión ya no tenga permiso.
  forbidden,

  /// `503 unavailable`.
  unavailable,

  /// Red, `401`, cuerpo ilegible o código desconocido.
  failed,

  /// `409` con 0: otro admin ya los reintentó y no queda nada que reintentar.
  nothingLeft,
}

class AdminQueueRetryState {
  const AdminQueueRetryState({this.isInFlight = false, this.error});

  final bool isInFlight;
  final AdminQueueRetryError? error;
}

/// El reintento masivo (M24c-6). A diferencia de la pausa no hay valor
/// optimista que pintar: la hoja de confirmación muestra la espera y las cifras
/// de la cola cambian al releerla.
class AdminQueueRetryController extends Notifier<AdminQueueRetryState> {
  @override
  AdminQueueRetryState build() {
    ref.watch(sessionControllerProvider.select((s) => s.server?.url));
    ref.watch(sessionControllerProvider.select((s) => s.user?.id));
    return const AdminQueueRetryState();
  }

  /// Reintenta los [expected] jobs que la persona vio. Devuelve el resultado, o
  /// `null` si ya había uno en vuelo (un segundo toque no hace un segundo `POST`)
  /// o si la sesión cambió mientras tanto.
  Future<AdminRetryFailedResult?> retryFailed(int expected) async {
    if (state.isInFlight) {
      return null;
    }
    final SessionState session = ref.read(sessionControllerProvider);
    final String? serverUrl = session.server?.url;
    final String? userId = session.user?.id;
    state = const AdminQueueRetryState(isInFlight: true);
    final AdminRetryFailedResult result = serverUrl == null
        ? const AdminRetryFailedFailure()
        : await ref
              .read(adminDownloadsQueueRepositoryProvider)
              .retryFailedJobs(baseUrl: serverUrl, expected: expected);
    if (!ref.mounted) {
      return null;
    }
    final SessionState now = ref.read(sessionControllerProvider);
    if (now.server?.url != serverUrl || now.user?.id != userId) {
      return null;
    }
    AdminQueueRetryState failed(AdminQueueRetryError error) =>
        AdminQueueRetryState(error: error);
    switch (result) {
      case AdminRetryFailedCountChanged(retryableFailed: 0):
        // No se reabre confirmación: el aviso persistente es la única marca.
        state = failed(AdminQueueRetryError.nothingLeft);
        ref.invalidate(adminDownloadsQueueLiveProvider);
      case AdminRetryFailedApplied() || AdminRetryFailedCountChanged():
        state = const AdminQueueRetryState();
        // Las cifras cambiaron (o eran otras): que la cola se relea.
        ref.invalidate(adminDownloadsQueueLiveProvider);
      case AdminRetryFailedForbidden():
        state = failed(AdminQueueRetryError.forbidden);
        ref
          ..invalidate(adminDownloadsQueueProvider)
          ..invalidate(adminDownloadsQueueLiveProvider);
      case AdminRetryFailedTooMany():
        state = failed(AdminQueueRetryError.tooMany);
      case AdminRetryFailedUnavailable():
        state = failed(AdminQueueRetryError.unavailable);
      case AdminRetryFailedFailure():
        state = failed(AdminQueueRetryError.failed);
    }
    return result;
  }
}

/// `autoDispose`, por la misma razón que el de la pausa.
final NotifierProvider<AdminQueueRetryController, AdminQueueRetryState>
adminQueueRetryControllerProvider =
    NotifierProvider.autoDispose<
      AdminQueueRetryController,
      AdminQueueRetryState
    >(AdminQueueRetryController.new);

/// Por qué falló el último «Download next» / «Remove priority» de un job.
enum AdminJobPriorityError {
  /// `409`: el job ya empezó a descargarse.
  alreadyStarted,

  /// `404`: el job ya no existe.
  gone,

  /// `403`: puede que la sesión ya no tenga permiso.
  forbidden,

  /// `503`, red, cuerpo ilegible o código desconocido.
  failed,
}

class AdminJobPriorityState {
  const AdminJobPriorityState({
    this.busyJobIds = const <String>{},
    this.errors = const <String, AdminJobPriorityError>{},
    this.confirmed = const <String, bool>{},
  });

  /// Jobs con una petición de prioridad en vuelo.
  final Set<String> busyJobIds;

  /// Prioridad que el servidor confirmó por job y que la cola mostrada aún no
  /// refleja: la fila la pinta ya, para que entre el fin de la espera y la
  /// relectura no parezca que nada pasó. Se suelta con [settle].
  final Map<String, bool> confirmed;

  /// Marca persistente por job: sigue hasta el siguiente intento sobre ese job.
  final Map<String, AdminJobPriorityError> errors;
}

/// «Download next» y «Remove priority» de la ficha de una cuenta (M24c-7). Cada
/// job tiene su propia espera y su propio error; un segundo toque sobre un job
/// ocupado no hace otra petición.
class AdminJobPriorityController extends Notifier<AdminJobPriorityState> {
  /// `generatedAt` de la última cola mostrada que la pantalla comunicó.
  DateTime? _shownGeneratedAt;

  /// Por job confirmado: `generatedAt` de la cola mostrada cuando llegó el 200.
  /// Solo una cola estrictamente más nueva puede soltar lo confirmado.
  final Map<String, DateTime> _confirmedAfter = <String, DateTime>{};

  @override
  AdminJobPriorityState build() {
    ref.watch(sessionControllerProvider.select((s) => s.server?.url));
    ref.watch(sessionControllerProvider.select((s) => s.user?.id));
    _shownGeneratedAt = null;
    _confirmedAfter.clear();
    return const AdminJobPriorityState();
  }

  /// Suelta lo confirmado cuando la cola mostrada es posterior al 200 (sea cual
  /// sea su valor: otro admin pudo revertirlo) o el job ya no está: desde ahí
  /// manda el servidor. Un evento más antiguo que el 200 no lo suelta. [shown]
  /// es la prioridad por job de la cola que se pinta y [generatedAt] su
  /// `generatedAt`; se llama con cada cola mostrada para conocer la de
  /// referencia cuando llegue un 200.
  void settle(Map<String, bool> shown, DateTime generatedAt) {
    _shownGeneratedAt = generatedAt;
    final Map<String, bool> pending = <String, bool>{
      for (final MapEntry<String, bool> entry in state.confirmed.entries)
        if (shown.containsKey(entry.key) &&
            !generatedAt.isAfter(
              _confirmedAfter[entry.key] ??
                  DateTime.fromMillisecondsSinceEpoch(0, isUtc: true),
            ))
          entry.key: entry.value,
    };
    if (pending.length == state.confirmed.length) {
      return;
    }
    _confirmedAfter.removeWhere((String jobId, _) => !pending.containsKey(jobId));
    state = AdminJobPriorityState(
      busyJobIds: state.busyJobIds,
      errors: state.errors,
      confirmed: pending,
    );
  }

  Future<void> setPriority(String jobId) => _change(
    jobId,
    (String baseUrl) => ref
        .read(adminDownloadsQueueRepositoryProvider)
        .setJobPriority(baseUrl: baseUrl, jobId: jobId),
  );

  Future<void> clearPriority(String jobId) => _change(
    jobId,
    (String baseUrl) => ref
        .read(adminDownloadsQueueRepositoryProvider)
        .clearJobPriority(baseUrl: baseUrl, jobId: jobId),
  );

  Future<void> _change(
    String jobId,
    Future<AdminJobPriorityResult> Function(String baseUrl) send,
  ) async {
    if (state.busyJobIds.contains(jobId)) {
      return;
    }
    final SessionState session = ref.read(sessionControllerProvider);
    final String? serverUrl = session.server?.url;
    final String? userId = session.user?.id;
    state = AdminJobPriorityState(
      busyJobIds: <String>{...state.busyJobIds, jobId},
      errors: <String, AdminJobPriorityError>{...state.errors}..remove(jobId),
      confirmed: state.confirmed,
    );
    final AdminJobPriorityResult result = serverUrl == null
        ? const AdminJobPriorityFailure()
        : await send(serverUrl);
    if (!ref.mounted) {
      return;
    }
    final SessionState now = ref.read(sessionControllerProvider);
    if (now.server?.url != serverUrl || now.user?.id != userId) {
      return;
    }
    final AdminJobPriorityError? error = switch (result) {
      AdminJobPriorityApplied() => null,
      AdminJobPriorityNotQueued() => AdminJobPriorityError.alreadyStarted,
      AdminJobPriorityNotFound() => AdminJobPriorityError.gone,
      AdminJobPriorityForbidden() => AdminJobPriorityError.forbidden,
      AdminJobPriorityUnavailable() ||
      AdminJobPriorityFailure() => AdminJobPriorityError.failed,
    };
    final Map<String, AdminJobPriorityError> errors = <String, AdminJobPriorityError>{
      ...state.errors,
    };
    if (error != null) {
      errors[jobId] = error;
    }
    final Map<String, bool> confirmed = <String, bool>{...state.confirmed};
    if (result case AdminJobPriorityApplied(:final bool prioritised)) {
      // Lo confirmado sobrevive a un nuevo intento hasta que llega su
      // resultado: si falla, la fila sigue mostrando lo que el servidor tiene.
      confirmed[jobId] = prioritised;
      _confirmedAfter[jobId] =
          _shownGeneratedAt ??
          DateTime.fromMillisecondsSinceEpoch(0, isUtc: true);
    }
    state = AdminJobPriorityState(
      busyJobIds: <String>{...state.busyJobIds}..remove(jobId),
      errors: errors,
      confirmed: confirmed,
    );
    switch (result) {
      case AdminJobPriorityApplied() ||
          AdminJobPriorityNotQueued() ||
          AdminJobPriorityNotFound():
        // La fila debe mostrar lo que el servidor tiene ahora (orden, «Next» o
        // «Downloading») aunque el tiempo real no esté disponible.
        ref.invalidate(adminAccountQueueProvider);
      case AdminJobPriorityForbidden():
        ref
          ..invalidate(adminDownloadsQueueProvider)
          ..invalidate(adminDownloadsQueueLiveProvider)
          ..invalidate(adminAccountQueueProvider);
      case AdminJobPriorityUnavailable() || AdminJobPriorityFailure():
        break;
    }
  }
}

/// `autoDispose`, por la misma razón que el de la pausa.
final NotifierProvider<AdminJobPriorityController, AdminJobPriorityState>
adminJobPriorityControllerProvider =
    NotifierProvider.autoDispose<
      AdminJobPriorityController,
      AdminJobPriorityState
    >(AdminJobPriorityController.new);

Future<AdminQueueReading> _readQueue(Ref ref, {required bool register}) async {
  // Solo la URL y el permiso: vigilar el estado entero relanzaba la
  // petición en cada refresco de token.
  final String? baseUrl = ref.watch(
    sessionControllerProvider.select((s) => s.server?.url),
  );
  // La cola es de la cuenta: cambiar solo de usuario la reconstruye.
  final String? userId = ref.watch(
    sessionControllerProvider.select((s) => s.user?.id),
  );
  // Sin `downloads.queue.read` la petición daría 403: ni se hace.
  final bool canRead = ref.watch(
    sessionControllerProvider.select(
      (s) => s.permissions.contains(Permission.downloadsQueueRead),
    ),
  );
  // Antes del `await`: lo que cuenta es cuándo se pidió, no cuándo contestó.
  final int confirmationSeq = register
      ? ref.read(adminQueuePauseControllerProvider).confirmationSeq
      : 0;
  final int parallelConfirmationSeq = register
      ? ref.read(adminQueueParallelControllerProvider).confirmationSeq
      : 0;
  AdminQueueReading stamped(AdminDownloadsQueueResult result) =>
      AdminQueueReading(
        serverUrl: baseUrl,
        userId: userId,
        result: result,
        confirmationSeqAtRequest: confirmationSeq,
        parallelConfirmationSeqAtRequest: parallelConfirmationSeq,
      );
  if (baseUrl == null) {
    return stamped(const AdminDownloadsQueueFailure());
  }
  if (!canRead) {
    return stamped(const AdminDownloadsQueueForbidden());
  }
  return stamped(
    await ref
        .watch(adminDownloadsQueueRepositoryProvider)
        .fetchQueue(baseUrl: baseUrl, register: register),
  );
}
