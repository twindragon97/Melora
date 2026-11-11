/// Canal de eventos en tiempo real: `GET /api/v1/events` (SSE), ADR-0027 §1 y
/// `docs/specifications/m19-realtime.md` §1.6 y §3.
///
/// Vive en `lib/data/api/` porque es el único directorio que puede tocar
/// `dio` (`test/architecture/dio_confinement_test.dart`), y por la misma razón
/// no conoce Riverpod ni el ciclo de vida de la app: quien lo posee
/// (`lib/state/realtime_channel_controller.dart`) lo arranca, lo pausa y lo
/// cierra.
///
/// **Token.** Va en `Authorization: Bearer`, que adjunta `SessionInterceptor`;
/// nunca en la URL. Un `401` lo resuelve ese mismo interceptor (un refresco y
/// un reintento) y este canal solo ve el resultado final.
///
/// **Reconexión.** Backoff 1, 2, 4, 8, 10 s (con tope) y un poco de jitter
/// hacia abajo, para que nunca supere el tope. Se reinicia solo tras
/// [kRealtimeHealthyAfter] de canal abierto sin interrupción, no al abrir el
/// socket ni al recibir `hello`: un servidor que acepta, saluda y cierra en
/// bucle no debe poner el contador a cero.
library;

import 'dart:async';
import 'dart:math';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';

import 'realtime_events.dart';
import 'refresh_result.dart';
import 'session_interceptor.dart';
import 'sse_parser.dart';

/// Pasado este tiempo sin un solo byte (ni latido) la conexión se da por muerta.
const Duration kRealtimeSilenceTimeout = Duration(seconds: 45);

const List<Duration> kRealtimeBackoff = <Duration>[
  Duration(seconds: 1),
  Duration(seconds: 2),
  Duration(seconds: 4),
  Duration(seconds: 8),
  Duration(seconds: 10),
];

/// Cuánto antes de que caduque el token se renueva y se reabre el canal.
const Duration kRealtimeTokenMargin = Duration(seconds: 30);

/// Suelo de ese adelanto: con un `stream_ttl_s` diminuto no se renueva en
/// bucle cerrado.
const Duration kRealtimeMinimumTokenWait = Duration(seconds: 5);

/// Un canal que cae antes de esto tras su `hello` no cuenta como sano: la
/// reautorización siguiente espera el backoff en vez de reintentar en el acto.
const Duration kRealtimeHealthyAfter = Duration(seconds: 10);

/// Tope de un `Retry-After`: un servidor (o un intermediario) no puede dejar
/// el canal dormido horas.
const Duration kRealtimeMaxRetryAfter = Duration(seconds: 300);

/// Eventos seguidos por encima del tope tras los que el canal se da por no
/// disponible: el servidor reenvía la misma foto en cada reconexión.
const int kRealtimeMaxConsecutiveOversized = 3;

/// `401` ilegibles seguidos tras los que el canal se da por no disponible: el
/// 1.º espera el backoff, el 2.º renueva el token y el 3.º ya no reintenta.
const int kRealtimeUnreadable401Rejections = 3;

/// Estado que lleva [RealtimeUnavailable] cuando la causa es el tamaño de los
/// eventos y no una respuesta HTTP (413, contenido demasiado grande).
const int kRealtimeOversizedStatus = 413;

const String kRealtimeEventsPath = '/api/v1/events';

typedef RealtimeCancel = void Function();

/// Programa [onElapsed] tras [delay] y devuelve cómo cancelarlo. Inyectable
/// para que las pruebas gobiernen el tiempo.
typedef RealtimeScheduler =
    RealtimeCancel Function(Duration delay, void Function() onElapsed);

RealtimeCancel realRealtimeScheduler(
  Duration delay,
  void Function() onElapsed,
) {
  return Timer(delay, onElapsed).cancel;
}

sealed class RealtimeConnectionState {
  const RealtimeConnectionState();
}

/// Sin conexión y sin intención de reintentar por su cuenta (no iniciado,
/// pausado en segundo plano o cerrado).
class RealtimeStopped extends RealtimeConnectionState {
  const RealtimeStopped();
}

class RealtimeConnecting extends RealtimeConnectionState {
  const RealtimeConnecting();
}

class RealtimeOpen extends RealtimeConnectionState {
  const RealtimeOpen();
}

class RealtimeRetrying extends RealtimeConnectionState {
  const RealtimeRetrying({required this.attempt, required this.nextDelay});

  final int attempt;
  final Duration nextDelay;

  @override
  bool operator ==(Object other) =>
      other is RealtimeRetrying &&
      other.attempt == attempt &&
      other.nextDelay == nextDelay;

  @override
  int get hashCode => Object.hash(attempt, nextDelay);
}

/// El servidor rechaza el canal de forma que reintentar no ayuda: `404` (servidor
/// sin `/events`), `403` (sin permiso de descargas) u otro `4xx` de cliente.
/// No hay temporizadores; solo [RealtimeChannel.start] (primer plano o sesion
/// nueva) lo vuelve a intentar.
class RealtimeUnavailable extends RealtimeConnectionState {
  const RealtimeUnavailable(this.statusCode);

  final int statusCode;

  @override
  bool operator ==(Object other) =>
      other is RealtimeUnavailable && other.statusCode == statusCode;

  @override
  int get hashCode => statusCode.hashCode;
}

/// Otro cliente de la misma sesión ocupó el canal (`superseded`). No es una
/// avería: no se reconecta hasta [RealtimeChannel.start] (primer plano).
class RealtimeDisplaced extends RealtimeConnectionState {
  const RealtimeDisplaced();
}

class RealtimeChannel {
  RealtimeChannel({
    required Dio dio,
    required String? Function() baseUrl,
    required Future<bool> Function() refreshTokens,
    RealtimeScheduler scheduler = realRealtimeScheduler,
    double Function()? random,
    DateTime Function() now = DateTime.now,
  }) : _dio = dio,
       _baseUrl = baseUrl,
       _refreshTokens = refreshTokens,
       _scheduler = scheduler,
       _random = random ?? Random().nextDouble,
       _now = now;

  final Dio _dio;
  final String? Function() _baseUrl;
  final Future<bool> Function() _refreshTokens;
  final RealtimeScheduler _scheduler;
  final double Function() _random;
  final DateTime Function() _now;

  final StreamController<RealtimeEvent> _events =
      StreamController<RealtimeEvent>.broadcast();
  final StreamController<RealtimeConnectionState> _states =
      StreamController<RealtimeConnectionState>.broadcast();

  RealtimeConnectionState _state = const RealtimeStopped();
  bool _isClosed = false;

  /// Cada conexión (y cada parada) lo incrementa: todo lo asíncrono que ya no
  /// pertenece a la conexión vigente lo compara y se retira.
  int _generation = 0;
  int _attempt = 0;
  int _consecutiveOversized = 0;
  int _consecutiveUnreadable401 = 0;

  /// Estado del ultimo [RealtimeUnavailable]. Solo lo limpian un `hello` (el
  /// canal funcionó) y [close]; [pause] no, para que el "unico intento" tras
  /// un 401 o un 413 sobreviva a una pausa.
  int? _lastUnavailableStatus;
  DateTime? _helloAt;
  CancelToken? _cancelToken;
  RealtimeCancel? _cancelSilence;
  RealtimeCancel? _cancelTokenWait;
  RealtimeCancel? _cancelRetry;

  Stream<RealtimeEvent> get events => _events.stream;
  Stream<RealtimeConnectionState> get stateChanges => _states.stream;
  RealtimeConnectionState get state => _state;

  /// Abre el canal si está parado o desplazado. También es "volver a primer
  /// plano" y "sesión nueva": en ambos casos se intenta de nuevo desde cero.
  void start() {
    if (_isClosed ||
        (_state is! RealtimeStopped &&
            _state is! RealtimeDisplaced &&
            _state is! RealtimeUnavailable)) {
      return;
    }
    _attempt = 0;
    // Un canal en 413 deja un unico intento al volver a primer plano: sin esto,
    // cada alt-tab volveria a descargar hasta 3 eventos del tope.
    // Se mira el ultimo "no disponible" y no el estado actual: `pause()` pone
    // `RealtimeStopped` y, sin esto, minimizar o pasar a segundo plano devolveria
    // las cuentas a cero.
    final int? previous = _lastUnavailableStatus;
    _consecutiveOversized = previous == kRealtimeOversizedStatus
        ? kRealtimeMaxConsecutiveOversized - 1
        : 0;
    // Igual que con 413: desde un 401 ilegible final queda un unico intento, y
    // el siguiente 401 ilegible pasa a no disponible sin renovar otra vez.
    _consecutiveUnreadable401 = previous == 401
        ? kRealtimeUnreadable401Rejections - 1
        : 0;
    _connect();
  }

  /// Cierra la conexión (segundo plano en móvil). [start] la reabre.
  void pause() {
    if (_isClosed) {
      return;
    }
    _teardown();
    _setState(const RealtimeStopped());
  }

  /// Definitivo: cambio de usuario o destrucción del proveedor.
  void close() {
    if (_isClosed) {
      return;
    }
    _teardown();
    _lastUnavailableStatus = null;
    _setState(const RealtimeStopped());
    _isClosed = true;
    unawaited(_events.close());
    unawaited(_states.close());
  }

  void _connect() {
    _teardown();
    _helloAt = null;
    final String? baseUrl = _baseUrl();
    if (baseUrl == null) {
      _setState(const RealtimeStopped());
      return;
    }
    final int generation = _generation;
    final CancelToken cancelToken = CancelToken();
    _cancelToken = cancelToken;
    _setState(const RealtimeConnecting());
    _armSilence(generation);
    unawaited(_run(generation, baseUrl, cancelToken));
  }

  Future<void> _run(
    int generation,
    String baseUrl,
    CancelToken cancelToken,
  ) async {
    final Response<ResponseBody> response;
    try {
      response = await _dio.get<ResponseBody>(
        '$baseUrl$kRealtimeEventsPath',
        cancelToken: cancelToken,
        options: Options(
          responseType: ResponseType.stream,
          // El cliente ya limita con su propio vigilante de 45 s; el plazo por
          // defecto de `Dio` (8 s) cortaría una conexión sana entre latidos.
          receiveTimeout: Duration.zero,
          extra: const <String, Object?>{unreadable401IsTransientKey: true},
          headers: const <String, String>{
            'Accept': 'text/event-stream',
            'Cache-Control': 'no-cache',
          },
        ),
      );
    } on DioException catch (error) {
      if (generation == _generation) {
        _onConnectFailed(error);
      }
      return;
    }
    if (generation != _generation) {
      return;
    }

    try {
      await for (final SseMessage message in parseSse(
        response.data!.stream,
        onActivity: () => _armSilence(generation),
      )) {
        if (generation != _generation) {
          return;
        }
        final bool wasRead = _handle(message);
        if (generation != _generation) {
          return;
        }
        // El `hello` no reinicia la cuenta: el servidor lo manda antes de la
        // foto en cada conexión y la pondría a cero siempre. Un evento que no
        // se puede leer tampoco: uno grande e ilegible cuenta como exceso.
        if (wasRead && message.event != 'hello') {
          _consecutiveOversized = 0;
        } else if (!wasRead && message.data.length > kSseMaxSmallEventLength) {
          if (_giveUpIfOversizedTooOften()) {
            return;
          }
          break;
        }
      }
    } on SseLimitExceeded catch (error) {
      if (generation != _generation) {
        return;
      }
      debugPrint('RealtimeChannel: evento por encima del tope: $error');
      if (_giveUpIfOversizedTooOften()) {
        return;
      }
    } on Object catch (error) {
      if (generation != _generation) {
        return;
      }
      debugPrint('RealtimeChannel: la conexión falló: $error');
      _consecutiveOversized = 0;
      _consecutiveUnreadable401 = 0;
    }
    if (generation == _generation) {
      _scheduleRetry();
    }
  }

  void _onConnectFailed(DioException error) {
    if (error.error is RefreshSessionEnded) {
      // La sesión murió mientras se pedía: quien posee la sesión ya lo sabe y
      // el cambio de usuario cierra este canal. Reintentar sería inútil.
      _teardown();
      _setState(const RealtimeStopped());
      return;
    }
    final int? status = error.response?.statusCode;
    // "Seguidos" es literal: cualquier otro fallo interrumpe ambas rachas.
    _consecutiveOversized = 0;
    if (error.requestOptions.extra[unreadable401ObservedKey] == true) {
      _onUnreadable401();
      return;
    }
    _consecutiveUnreadable401 = 0;
    if (_isFinalRejection(status)) {
      _teardown();
      _setState(RealtimeUnavailable(status!));
      return;
    }
    Duration minimum = Duration.zero;
    if (error.response?.statusCode == 503) {
      final int? seconds = int.tryParse(
        error.response?.headers.value('retry-after') ?? '',
      );
      if (seconds != null) {
        final Duration requested = Duration(seconds: max(seconds, 0));
        minimum = requested > kRealtimeMaxRetryAfter
            ? kRealtimeMaxRetryAfter
            : requested;
      }
    }
    _scheduleRetry(minimum: minimum);
  }

  /// `401` sin código legible, que el interceptor deja pasar como transitorio.
  /// El primero espera el backoff; el segundo seguido renueva el token y
  /// reintenta una vez; el tercero deja el canal no disponible, sin cerrar la
  /// sesión (eso solo lo decide un `401` con código).
  void _onUnreadable401() {
    _consecutiveUnreadable401++;
    if (_consecutiveUnreadable401 == 1) {
      _scheduleRetry();
    } else if (_consecutiveUnreadable401 == 2) {
      unawaited(_refreshThenRetryNow());
    } else {
      _teardown();
      _setState(const RealtimeUnavailable(401));
    }
  }

  Future<void> _refreshThenRetryNow() async {
    _teardown();
    final int generation = _generation;
    _setState(const RealtimeConnecting());
    bool refreshed = false;
    try {
      refreshed = await _refreshTokens();
    } on Object catch (error) {
      debugPrint('RealtimeChannel: no se pudo renovar el token: $error');
    }
    if (generation != _generation) {
      return;
    }
    if (refreshed) {
      _connect();
    } else {
      _scheduleRetry();
    }
  }

  /// Un 4xx de cliente no se arregla esperando. Se excluyen `401` (auth: lo
  /// decide el interceptor), `408` y `429`, que son transitorios por definicion.
  bool _isFinalRejection(int? status) =>
      status != null &&
      status >= 400 &&
      status < 500 &&
      status != 401 &&
      status != 408 &&
      status != 429;

  /// Cuenta un exceso y, si ya son demasiados seguidos, deja el canal no
  /// disponible. Devuelve `true` si lo ha dejado.
  bool _giveUpIfOversizedTooOften() {
    _consecutiveOversized++;
    if (_consecutiveOversized < kRealtimeMaxConsecutiveOversized) {
      return false;
    }
    // El servidor reenviaría el mismo evento en cada reconexión: se deja el
    // canal y el sondeo de respaldo toma el relevo.
    _teardown();
    _setState(const RealtimeUnavailable(kRealtimeOversizedStatus));
    return true;
  }

  /// Devuelve `false` si el evento no se pudo leer (roto o desconocido).
  bool _handle(SseMessage message) {
    final RealtimeEvent? event = parseRealtimeEvent(
      message.event,
      message.data,
    );
    if (event == null) {
      return false;
    }
    switch (event) {
      case RealtimeHello():
        _consecutiveUnreadable401 = 0;
        _lastUnavailableStatus = null;
        _helloAt = _now();
        _setState(const RealtimeOpen());
        _armTokenWait(event.streamTtlSeconds);
        _events.add(event);
      case ReauthorizeRequiredEvent():
        _events.add(event);
        unawaited(_refreshThenReconnect());
      case StreamClosingEvent():
        _events.add(event);
        if (event.retryable) {
          _scheduleRetry();
        } else {
          _teardown();
          _setState(
            event.isSuperseded
                ? const RealtimeDisplaced()
                : const RealtimeStopped(),
          );
        }
      case DownloadsSnapshotEvent():
      case DownloadsChangedEvent():
      case DownloadProgressEvent():
      case AdminDownloadsQueueChangedEvent():
      case AdminDownloadsAccountChangedEvent():
      case AdminDownloadProgressEvent():
      case ArtworkChangedEvent():
      case PlaylistImportChangedEvent():
      case AccountLinkChangedEvent():
      case LastFmScrobblingChangedEvent():
      case LovedSyncChangedEvent():
      case PersonalizationStatusChangedEvent():
      case PersonalizationInvalidatedEvent():
      case AccountStatusChangedEvent():
      case AccountPermissionsChangedEvent():
      case SessionRevokedEvent():
        _events.add(event);
    }
    return true;
  }

  /// `reauthorize_required` y la caducidad anunciada por `stream_ttl_s`: se
  /// renueva el token por el camino compartido y se reabre. Si el canal cayó
  /// nada más abrirse, espera el backoff para no martillear al servidor.
  Future<void> _refreshThenReconnect() async {
    final DateTime? helloAt = _helloAt;
    final bool wasHealthy =
        helloAt != null && _now().difference(helloAt) >= kRealtimeHealthyAfter;
    _teardown();
    final int generation = _generation;
    _setState(const RealtimeConnecting());

    bool refreshed = false;
    try {
      refreshed = await _refreshTokens();
    } on Object catch (error) {
      debugPrint('RealtimeChannel: no se pudo renovar el token: $error');
    }
    if (generation != _generation) {
      return;
    }
    if (refreshed && wasHealthy) {
      _attempt = 0;
      _connect();
    } else {
      _scheduleRetry();
    }
  }

  void _scheduleRetry({Duration minimum = Duration.zero}) {
    _teardown();
    final int generation = _generation;
    _resetBackoffIfWasHealthy();
    _attempt++;
    final Duration delay = _backoffFor(_attempt, minimum);
    _setState(RealtimeRetrying(attempt: _attempt, nextDelay: delay));
    _cancelRetry = _scheduler(delay, () {
      if (generation == _generation) {
        _connect();
      }
    });
  }

  /// Reinicia el backoff si la conexión que acaba de terminar estuvo sana
  /// ([kRealtimeHealthyAfter] desde su `hello`), y olvida ese `hello` para que
  /// no cuente dos veces.
  void _resetBackoffIfWasHealthy() {
    final DateTime? helloAt = _helloAt;
    if (helloAt != null &&
        _now().difference(helloAt) >= kRealtimeHealthyAfter) {
      _attempt = 0;
    }
    _helloAt = null;
  }

  Duration _backoffFor(int attempt, Duration minimum) {
    final Duration base =
        kRealtimeBackoff[min(attempt, kRealtimeBackoff.length) - 1];
    final Duration jittered = Duration(
      microseconds: (base.inMicroseconds * (1 - 0.2 * _random())).round(),
    );
    return jittered < minimum ? minimum : jittered;
  }

  void _armSilence(int generation) {
    _cancelSilence?.call();
    _cancelSilence = _scheduler(kRealtimeSilenceTimeout, () {
      if (generation == _generation) {
        debugPrint('RealtimeChannel: 45 s sin señal, se reconecta');
        _scheduleRetry();
      }
    });
  }

  void _armTokenWait(int streamTtlSeconds) {
    final int generation = _generation;
    Duration wait = Duration(seconds: streamTtlSeconds) - kRealtimeTokenMargin;
    if (wait < kRealtimeMinimumTokenWait) {
      wait = kRealtimeMinimumTokenWait;
    }
    _cancelTokenWait?.call();
    _cancelTokenWait = _scheduler(wait, () {
      if (generation == _generation) {
        unawaited(_refreshThenReconnect());
      }
    });
  }

  void _teardown() {
    _generation++;
    _cancelSilence?.call();
    _cancelTokenWait?.call();
    _cancelRetry?.call();
    _cancelSilence = null;
    _cancelTokenWait = null;
    _cancelRetry = null;
    _cancelToken?.cancel('RealtimeChannel: conexión cerrada');
    _cancelToken = null;
  }

  void _setState(RealtimeConnectionState next) {
    _state = next;
    if (next is RealtimeUnavailable) {
      _lastUnavailableStatus = next.statusCode;
    }
    if (!_states.isClosed) {
      _states.add(next);
    }
  }
}
