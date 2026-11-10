// Piezas comunes de las pruebas de «Server download queue» (móvil y
// escritorio): el cuerpo con la forma que emite el servidor
// (`admin_downloads_queue.py`), un adaptador HTTP y una sesión con permiso.
// Estaban copiadas en cada prueba y una se quedó atrás con formas irreales.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:melora_client/data/api/realtime_channel.dart'
    show RealtimeConnectionState, RealtimeStopped;
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/session_controller.dart';

Map<String, Object?> queueBody({
  int downloading = 2,
  int queued = 4,
  int failed = 9,
  int retryable = 7,
  List<Map<String, Object?>>? accounts,
  bool paused = false,
  Map<String, Object?>? pausedBy,
  Map<String, Object?>? brake,
  int maxParallel = 2,
}) => <String, Object?>{
  'stats': <String, Object?>{
    'downloading': downloading,
    'queued': queued,
    'failed': failed,
    'retryable_failed': retryable,
  },
  'accounts':
      accounts ??
      <Map<String, Object?>>[
        queueAccount('u-joel', 'Joel', 'joel', 3, 'active'),
        queueAccount('u-marta', 'Marta', 'marta', 2, 'active'),
        queueAccount('u-luis', 'Luis', 'luis', 1, 'queued'),
      ],
  'pause': <String, Object?>{
    'paused': paused,
    'paused_at': paused ? '2026-11-09T13:20:00+00:00' : null,
    'paused_by': paused ? pausedBy : null,
  },
  'brake':
      brake ??
      <String, Object?>{'state': 'none', 'reason': null, 'until': null},
  'max_parallel_jobs': maxParallel,
  'max_parallel_jobs_limit': 4,
  // Con microsegundos, como los emite Python.
  'generated_at': '2026-11-09T13:20:00.123456+00:00',
};

Map<String, Object?> queueAccount(
  String id,
  String displayName,
  String username,
  int jobs,
  String tag, {
  String? avatarVersion,
}) => <String, Object?>{
  'user_id': id,
  'display_name': displayName,
  'username': username,
  'avatar_version': avatarVersion,
  'jobs': jobs,
  'tag': tag,
};

final Uint8List queueTinyPng = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
);

typedef QueueHandler = FutureOr<ResponseBody> Function(RequestOptions options);

class QueueAdapter implements HttpClientAdapter {
  QueueAdapter(this.handler);

  final QueueHandler handler;
  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    return handler(options);
  }
}

ResponseBody queueJson(Object body, [int status = 200]) =>
    ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/json'],
      },
    );

/// Canal de mentira: la prueba empuja los eventos a mano y el canal real no
/// abre ningún stream (que contaría como petición del adaptador).
class QueueChannelController extends RealtimeChannelController {
  static StreamController<RealtimeEvent> controller =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => controller.stream;

  @override
  RealtimeConnectionState build() => const RealtimeStopped();
}

class QueueSession extends SessionController {
  @override
  SessionState build() => SessionState(
    phase: ConnectionPhase.authenticated,
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    user: User(
      id: 'u-joel',
      username: 'joel',
      displayName: 'Joel',
      email: 'joel@melora.test',
      role: Role.owner,
      permissions: permissions,
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: permissions,
    rememberDevice: false,
    activeSessions: const [],
  );

  /// Lo que la sesión tiene concedido; por defecto leer y gestionar la cola.
  Set<Permission> get permissions => const <Permission>{
    Permission.downloadsQueueRead,
    Permission.downloadsQueueManage,
  };

  @override
  Future<void> refreshActiveSessions() async {}

  /// Para probar qué pasa cuando la sesión cambia con la pantalla abierta.
  void replaceState(SessionState next) => state = next;
}

/// Sesión que solo puede mirar la cola, no pausarla.
class QueueReadOnlySession extends QueueSession {
  @override
  Set<Permission> get permissions => const <Permission>{
    Permission.downloadsQueueRead,
  };
}
