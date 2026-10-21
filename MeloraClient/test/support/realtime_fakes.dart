// Dobles del canal de eventos (M19 C1): un transporte SSE que la prueba
// gobierna trozo a trozo y un planificador manual con cancelación.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';

Uint8List bytes(String text) => Uint8List.fromList(utf8.encode(text));

/// Un evento SSE completo con el sobre de la especificación §2.
String sseEvent(String name, Map<String, Object?> data) {
  final String envelope = jsonEncode(<String, Object?>{
    'v': 1,
    'type': name,
    'ts': '2026-10-20T18:00:00.250Z',
    'data': data,
  });
  return 'event: $name\ndata: $envelope\n\n';
}

String helloEvent({int ttl = 840}) => sseEvent('hello', <String, Object?>{
  'session_id': 's1',
  'server_time': '2026-10-20T18:00:00Z',
  'event_schema_version': 1,
  'heartbeat_s': 15,
  'stream_ttl_s': ttl,
});

/// Una conexión abierta: la prueba escribe en [controller] y puede cerrarla.
class SseConnection {
  final StreamController<Uint8List> controller = StreamController<Uint8List>();
  bool wasCancelled = false;

  void send(String text) => controller.add(bytes(text));

  Future<void> drop() => controller.close();
}

class SseAdapter implements HttpClientAdapter {
  final List<RequestOptions> requests = <RequestOptions>[];
  final List<String?> authorizationHeaders = <String?>[];
  final List<SseConnection> connections = <SseConnection>[];

  /// Si devuelve algo, esa respuesta sustituye a abrir un flujo.
  FutureOr<ResponseBody?> Function(RequestOptions options)? respondWith;

  int get opened => connections.length;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    authorizationHeaders.add(options.headers['Authorization'] as String?);
    final ResponseBody? replaced = await respondWith?.call(options);
    if (replaced != null) {
      return replaced;
    }
    final SseConnection connection = SseConnection();
    connections.add(connection);
    cancelFuture?.then((_) {
      connection.wasCancelled = true;
      connection.controller.close();
    });
    return ResponseBody(
      connection.controller.stream,
      200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['text/event-stream'],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

class _Timer {
  _Timer(this.delay, this._action);

  final Duration delay;
  final void Function() _action;
  bool cancelled = false;
  bool fired = false;

  bool get isPending => !cancelled && !fired;
}

class ManualRealtimeScheduler {
  final List<_Timer> _all = <_Timer>[];

  RealtimeCancel call(Duration delay, void Function() onElapsed) {
    final _Timer timer = _Timer(delay, onElapsed);
    _all.add(timer);
    return () => timer.cancelled = true;
  }

  List<Duration> get pendingDelays => <Duration>[
    for (final _Timer t in _all)
      if (t.isPending) t.delay,
  ];

  int pendingCount(Duration delay) =>
      _all.where((_Timer t) => t.isPending && t.delay == delay).length;

  /// Dispara el último temporizador vigente con ese plazo.
  void fire(Duration delay) {
    final _Timer timer = _all.lastWhere(
      (_Timer t) => t.isPending && t.delay == delay,
    );
    timer.fired = true;
    timer._action();
  }

  /// Dispara todo lo vigente: ningún temporizador de una conexión vieja debe
  /// provocar red.
  void fireAllPending() {
    for (final _Timer t in List<_Timer>.of(_all)) {
      if (t.isPending) {
        t.fired = true;
        t._action();
      }
    }
  }
}

/// Canal que se queda parado: para pruebas de pantalla que montan algo que
/// observa el canal pero no quieren abrir una conexión real.
class StoppedRealtimeChannel extends RealtimeChannelController {
  @override
  RealtimeConnectionState build() => const RealtimeStopped();

  void set(RealtimeConnectionState next) => state = next;
}

/// Canal que consta como abierto, sin conexión real: el almacén de descargas
/// sólo manda sobre las listas con el canal abierto (R10-M4).
class OpenRealtimeChannel extends StoppedRealtimeChannel {
  @override
  RealtimeConnectionState build() => const RealtimeOpen();
}

/// Almacén que ya recibió una foto (sin filas ni suelo): junto con
/// [OpenRealtimeChannel] da al almacén autoridad sobre las listas (R10-M4).
class SnapshotReceivedStore extends DownloadSyncStore {
  @override
  DownloadSyncState build() => super.build().copyWith(hasRowsSnapshot: true);
}

/// Overrides para pruebas de pantalla que comprueban la superposición del
/// almacén: canal abierto y foto recibida.
final List<Override> storeHasAuthority = <Override>[
  realtimeChannelControllerProvider.overrideWith(OpenRealtimeChannel.new),
  downloadSyncStoreProvider.overrideWith(SnapshotReceivedStore.new),
];
