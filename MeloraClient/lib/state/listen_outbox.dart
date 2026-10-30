/// Cola de envío de escuchas (M8 C4, `m8-library.md` §2.3.3).
///
/// Recibe las [CompletedListen] del acumulador (C3), las guarda en
/// `flutter_secure_storage` (vía `ListenOutboxStore`) **por usuario** y las manda a `POST /me/listens`
/// en lotes. Una escucha solo sale de la cola cuando el servidor contestó algo
/// sobre ella (`recorded`, `duplicate`, `not_counted`, `rejected`...); un
/// fallo de transporte, `429` o `5xx` la deja y se reintenta con espera
/// creciente. Son datos privados: nada de la escucha va al log.
///
/// Todas las operaciones que tocan la cola o la red van en una cadena
/// ([_serial]) para que dos envíos no manden el mismo lote y un encolado no
/// pise una carga a medias.
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/listens_repository.dart';
import '../data/auth/token_store.dart';
import '../domain/session.dart';
import 'listen_accumulator.dart';
import 'session_controller.dart';

/// Tope de escuchas guardadas; al pasarlo se descarta la más antigua.
const int maxPendingListens = 500;

/// El servidor rechaza lo más viejo de esto (`too_old`), así que no se envía.
const Duration maxPendingListenAge = Duration(days: 30);

/// Espera antes del reintento número [attempt] (1, 2, 3...): 30 s, 1 min,
/// 2 min... con tope de 15 min.
Duration defaultListenRetryDelay(int attempt) {
  const int baseSeconds = 30;
  const int maxSeconds = 900;
  final int exponent = (attempt - 1).clamp(0, 10);
  final int seconds = baseSeconds * (1 << exponent);
  return Duration(seconds: seconds > maxSeconds ? maxSeconds : seconds);
}

final Provider<Duration Function(int attempt)> listenRetryDelayProvider =
    Provider<Duration Function(int attempt)>(
      (Ref ref) => defaultListenRetryDelay,
    );

/// Cuánto espera [ListenOutbox.forgetStored] a una escritura ya lanzada.
const Duration forgetStoredWriteWait = Duration(seconds: 2);

/// Estado con el que el servidor confirma que contó la escucha.
const String recordedListenStatus = 'recorded';

/// Una escucha en la cola: tiene exactamente la forma del cuerpo de §2.3.2.
class PendingListen {
  const PendingListen({
    required this.clientListenId,
    required this.trackId,
    required this.startedAt,
    required this.playedMs,
    required this.durationMs,
    required this.contextKind,
    this.contextId,
    this.contextTitle,
  });

  factory PendingListen.fromCompleted(CompletedListen listen) => PendingListen(
    clientListenId: listen.clientListenId,
    trackId: listen.trackId,
    startedAt: listen.startedAt.toUtc(),
    playedMs: listen.playedMs,
    durationMs: listen.durationMs,
    contextKind: listen.context.kind.wireName,
    contextId: listen.context.id,
    contextTitle: listen.context.title,
  );

  /// Lanza si falta algo o el tipo no encaja; quien carga descarta esa entrada.
  factory PendingListen.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> context =
        json['context'] as Map<String, dynamic>;
    return PendingListen(
      clientListenId: json['client_listen_id'] as String,
      trackId: json['track_id'] as String,
      startedAt: DateTime.parse(json['started_at'] as String).toUtc(),
      playedMs: json['played_ms'] as int,
      durationMs: json['duration_ms'] as int,
      contextKind: context['kind'] as String,
      contextId: context['id'] as String?,
      contextTitle: context['title'] as String?,
    );
  }

  final String clientListenId;
  final String trackId;
  final DateTime startedAt;
  final int playedMs;
  final int durationMs;
  final String contextKind;
  final String? contextId;
  final String? contextTitle;

  Map<String, Object?> toJson() => <String, Object?>{
    'client_listen_id': clientListenId,
    'track_id': trackId,
    'started_at': startedAt.toIso8601String(),
    'played_ms': playedMs,
    'duration_ms': durationMs,
    'context': <String, Object?>{
      'kind': contextKind,
      if (contextId != null) 'id': contextId,
      if (contextTitle != null) 'title': contextTitle,
    },
  };
}

/// Identidad de quien está dentro; `null` si no hay sesión iniciada.
String? _signedInUserId(SessionState session) =>
    session.phase == ConnectionPhase.authenticated ? session.user?.id : null;

class ListenOutbox extends Notifier<void> {
  List<PendingListen> _items = <PendingListen>[];
  String? _loadedUserId;

  /// Cambia cada vez que la cola en memoria deja de ser de quien era. Una
  /// operación que esperó red o disco compara y, si cambió, no escribe nada.
  int _generation = 0;
  int _failedAttempts = 0;
  Timer? _retryTimer;
  bool _isDisposed = false;
  Future<void> _tail = Future<void>.value();

  /// La última escritura al almacén ya lanzada; nunca lanza (ver [_writeStore]).
  Future<void>? _writeInFlight;

  /// Cuántas escuchas hay pendientes de quien está cargado (para pruebas).
  int get pendingCount => _items.length;

  @override
  void build() {
    // Riverpod reutiliza esta instancia al reconstruir el proveedor.
    _isDisposed = false;
    ref.onDispose(() {
      _isDisposed = true;
      _retryTimer?.cancel();
    });
    // Dos cosas distintas: de quién es la cola (`user`, que sobrevive a las
    // fases transitorias como `checking`) y si se puede enviar ahora
    // (`authenticated`). Borrar la cola por perder lo segundo perdería
    // escuchas hechas sin conexión de quien sigue siendo el mismo usuario.
    ref.listen<(String?, String?)>(
      sessionControllerProvider.select(
        (SessionState session) => (session.user?.id, _signedInUserId(session)),
      ),
      (previous, next) {
        final String? previousOwner = previous?.$1;
        final String? nextOwner = next.$1;
        if (previousOwner != nextOwner) {
          _resetMemory();
          // Sólo si lo sustituye otro usuario sin pasar por «sin sesión». Quedarse
          // sin usuario NO borra (D-301): una sesión terminada por el servidor no
          // la pidió el usuario y puede volver a entrar. El cierre pedido por el
          // usuario borra con [forgetStored], llamado desde `SessionController`.
          if (previousOwner != null && nextOwner != null) {
            unawaited(_deleteStored(previousOwner));
          }
        }
        if (next.$2 != null) {
          unawaited(flush());
        }
      },
      fireImmediately: true,
    );
  }

  /// Punto de entrada del sumidero del acumulador.
  void enqueue(CompletedListen listen) {
    final String? userId = _signedInUserId(ref.read(sessionControllerProvider));
    if (userId == null) {
      return;
    }
    unawaited(
      _serial(
        () => _enqueueOperation(userId, PendingListen.fromCompleted(listen)),
      ),
    );
  }

  /// Borra del aparato la cola de [userId] (D-301: cerrar sesión o cambiar de
  /// servidor por acción del usuario). Se llama con el usuario ya fuera de la
  /// sesión, así que [_resetMemory] dejó obsoleta cualquier operación en vuelo y
  /// ninguna reescribe la cola tras el borrado. **No** va en la cadena
  /// [_serial]: un envío colgado esperando a un servidor caído retrasaría el
  /// cierre de sesión hasta que acabara. Nunca lanza.
  ///
  /// Sí espera, con tope, a una escritura que ya salió hacia el almacén: sin
  /// eso, el borrado podía llegar antes y la escritura recrear la cola.
  Future<void> forgetStored(String userId) async {
    final Future<void>? writeInFlight = _writeInFlight;
    if (writeInFlight != null) {
      await writeInFlight.timeout(
        forgetStoredWriteWait,
        onTimeout: () => debugPrint('listen outbox: write still pending'),
      );
    }
    await _deleteStored(userId);
  }

  /// Intenta enviar todo lo pendiente del usuario de la sesión actual.
  Future<void> flush() => _serial(_flushOperation);

  void _resetMemory() {
    _generation++;
    _items = <PendingListen>[];
    _loadedUserId = null;
    _failedAttempts = 0;
    _retryTimer?.cancel();
  }

  Future<void> _serial(Future<void> Function() operation) {
    final Future<void> next = _tail.then((_) => operation()).catchError((
      Object error,
    ) {
      // Solo el tipo: el mensaje podría arrastrar datos de la escucha.
      debugPrint('listen outbox: operation failed (${error.runtimeType})');
    });
    _tail = next;
    return next;
  }

  bool _isStale(int generation) => _isDisposed || generation != _generation;

  Future<void> _enqueueOperation(String userId, PendingListen listen) async {
    if (_isDisposed ||
        _signedInUserId(ref.read(sessionControllerProvider)) != userId) {
      return;
    }
    final int generation = _generation;
    await _ensureLoaded(userId, generation);
    if (_isStale(generation)) {
      return;
    }
    _items.add(listen);
    final int overflow = _items.length - maxPendingListens;
    if (overflow > 0) {
      _items.removeRange(0, overflow);
      debugPrint('listen outbox: full, dropped $overflow oldest');
    }
    await _persist(userId, generation);
    unawaited(flush());
  }

  Future<void> _flushOperation() async {
    if (_isDisposed) {
      return;
    }
    final SessionState session = ref.read(sessionControllerProvider);
    final String? userId = _signedInUserId(session);
    final String? baseUrl = session.server?.url;
    if (userId == null || baseUrl == null) {
      return;
    }
    final int generation = _generation;
    final bool isLoaded = await _ensureLoaded(userId, generation);
    if (_isStale(generation)) {
      return;
    }
    if (!isLoaded) {
      // Lo encolado sin poder leer lo guardado se envía igual (el servidor
      // deduplica por `client_listen_id`), pero [_persist] no escribe hasta
      // que una lectura funcione; esta se reintenta.
      _scheduleRetry();
    }
    while (_items.isNotEmpty) {
      if (_removeExpired()) {
        await _persist(userId, generation);
        continue;
      }
      final List<PendingListen> batch = _items
          .take(maxListensPerRequest)
          .toList();
      final ListensSendResult result = await ref
          .read(listensRepositoryProvider)
          .sendListens(
            baseUrl: baseUrl,
            items: <Map<String, Object?>>[
              for (final PendingListen listen in batch) listen.toJson(),
            ],
          );
      if (_isStale(generation)) {
        return;
      }
      switch (result) {
        case ListensRetryLater():
          _scheduleRetry();
          return;
        case ListensBatchRefused():
          _items.removeWhere(batch.contains);
        case ListensDelivered(:final Map<String, String> statusByListenId):
          if (statusByListenId.containsValue(recordedListenStatus)) {
            ref.read(listenRecordedCountProvider.notifier).increment();
          }
          _items.removeWhere(
            (PendingListen listen) =>
                batch.contains(listen) &&
                statusByListenId.containsKey(listen.clientListenId),
          );
      }
      await _persist(userId, generation);
      if (_isStale(generation)) {
        return;
      }
      // El servidor contestó pero se dejó escuchas del lote sin estado: no
      // se dan por entregadas, y reenviarlas ya mismo sería un bucle.
      if (batch.any(_items.contains)) {
        _scheduleRetry();
        return;
      }
    }
    _failedAttempts = 0;
  }

  bool _removeExpired() {
    final DateTime oldestAllowed = ref
        .read(listenClockProvider)()
        .subtract(maxPendingListenAge);
    final int before = _items.length;
    _items.removeWhere(
      (PendingListen listen) => listen.startedAt.isBefore(oldestAllowed),
    );
    final int removed = before - _items.length;
    if (removed > 0) {
      debugPrint('listen outbox: dropped $removed older than 30 days');
    }
    return removed > 0;
  }

  void _scheduleRetry() {
    _failedAttempts++;
    _retryTimer?.cancel();
    final Duration delay = ref.read(listenRetryDelayProvider)(_failedAttempts);
    _retryTimer = Timer(delay, () => unawaited(flush()));
  }

  /// Carga la cola de [userId] si la memoria no es suya. `false` si la lectura
  /// falló (la cola sigue sin cargada y no se escribe encima) o si mientras
  /// tanto dejó de ser de quien la pidió; [_isStale] las distingue.
  ///
  /// Lo encolado en memoria antes de poder leer se fusiona tras lo guardado,
  /// sin duplicar por `client_listen_id`.
  Future<bool> _ensureLoaded(String userId, int generation) async {
    if (_loadedUserId == userId) {
      return true;
    }
    final List<PendingListen>? stored = await _readStored(userId);
    if (_isStale(generation) || stored == null) {
      return false;
    }
    final Set<String> storedIds = <String>{
      for (final PendingListen listen in stored) listen.clientListenId,
    };
    final List<PendingListen> memoryOnly = _items
        .where(
          (PendingListen listen) => !storedIds.contains(listen.clientListenId),
        )
        .toList();
    _items = <PendingListen>[...stored, ...memoryOnly];
    _loadedUserId = userId;
    if (memoryOnly.isNotEmpty) {
      await _persist(userId, generation);
    }
    return true;
  }

  Future<List<PendingListen>?> _readStored(String userId) async {
    try {
      final String? raw = await ref
          .read(listenOutboxStoreProvider)
          .readListenOutbox(userId);
      if (raw == null) {
        return <PendingListen>[];
      }
      final List<PendingListen> loaded = <PendingListen>[];
      for (final Object? entry in jsonDecode(raw) as List<dynamic>) {
        try {
          loaded.add(PendingListen.fromJson(entry! as Map<String, dynamic>));
        } on Object {
          debugPrint('listen outbox: skipped an unreadable entry');
        }
      }
      return loaded;
    } catch (error) {
      debugPrint('listen outbox: could not read store (${error.runtimeType})');
      return null;
    }
  }

  Future<void> _persist(String userId, int generation) async {
    if (_isStale(generation) || _loadedUserId != userId) {
      return;
    }
    final Future<void> write = _writeStore(userId);
    _writeInFlight = write;
    await write;
    if (identical(_writeInFlight, write)) {
      _writeInFlight = null;
    }
  }

  Future<void> _writeStore(String userId) async {
    try {
      final ListenOutboxStore store = ref.read(listenOutboxStoreProvider);
      if (_items.isEmpty) {
        await store.deleteListenOutbox(userId);
        return;
      }
      await store.writeListenOutbox(
        userId,
        jsonEncode(<Object?>[
          for (final PendingListen listen in _items) listen.toJson(),
        ]),
      );
    } catch (error) {
      // La cola sigue en memoria; se reintentará al siguiente cambio.
      debugPrint('listen outbox: could not write store (${error.runtimeType})');
    }
  }

  Future<void> _deleteStored(String userId) async {
    try {
      await ref.read(listenOutboxStoreProvider).deleteListenOutbox(userId);
    } catch (error) {
      debugPrint('listen outbox: could not clear store (${error.runtimeType})');
    }
  }
}

final NotifierProvider<ListenOutbox, void> listenOutboxProvider =
    NotifierProvider<ListenOutbox, void>(ListenOutbox.new);

/// Cuenta las entregas en las que el servidor contestó `recorded` al menos
/// una vez: el historial y «Recently played» la escuchan para recargarse una
/// vez, como `externalDownloadCompletionsProvider` con las descargas.
class ListenRecordedCount extends Notifier<int> {
  @override
  int build() => 0;

  void increment() => state++;
}

final NotifierProvider<ListenRecordedCount, int> listenRecordedCountProvider =
    NotifierProvider<ListenRecordedCount, int>(ListenRecordedCount.new);
