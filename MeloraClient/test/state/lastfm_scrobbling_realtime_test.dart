// `lastfm.scrobbling_changed` relee el estado de Last.fm y los scrobbles
// recientes, junto con `hello` y el primer plano; el fallo de lectura
// deja una señal sin perder lo último; y la cifra de «queued to retry» resta lo
// que caducó. Las respuestas salen de `parseLastFmStatus`.

import 'dart:async';
import 'dart:convert';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/lastfm_status_response.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/lastfm_sync.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_lastfm_repository.dart';
import '../support/fake_signed_in_session.dart';

class _FakeChannelController extends RealtimeChannelController {
  static final StreamController<RealtimeEvent> controller =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => controller.stream;

  @override
  RealtimeConnectionState build() => const RealtimeOpen();
}

/// Cuerpo del estado de Last.fm tal como lo emite el servidor;
/// `scrobbling` nulo = clave a `null`.
Map<String, dynamic> _body({
  String state = 'linked',
  int? unconfirmed = 3,
  int discarded = 1,
}) => <String, dynamic>{
  'state': state,
  'username': 'joel_rocks',
  'linked_at': '2026-10-30T10:00:00Z',
  'pending': null,
  'last_failure': null,
  'instance': <String, dynamic>{
    'state': 'configured',
    'missing_settings': null,
  },
  'manage_apps_url': 'https://www.last.fm/settings/applications',
  'scrobbling': unconfirmed == null
      ? null
      : <String, dynamic>{
          'unconfirmed': unconfirmed,
          'discarded': discarded,
          'undelivered': 0,
        },
};

LastFmResult<LastFmStatus> _ok(Map<String, dynamic> body) =>
    LastFmSuccess<LastFmStatus>(parseLastFmStatus(body));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late ProviderContainer container;
  late FakeLastFmRepository repository;

  int calls(String name) =>
      repository.calls.where((String c) => c == name).length;

  Future<void> emit(RealtimeEvent event) async {
    _FakeChannelController.controller.add(event);
    await pumpEventQueue();
  }

  Future<void> start(Map<String, dynamic> initial) async {
    repository.onStatus = () async => _ok(initial);
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        realtimeChannelControllerProvider.overrideWith(
          _FakeChannelController.new,
        ),
        lastFmRepositoryProvider.overrideWithValue(repository),
        lastFmBackupSchedulerProvider.overrideWithValue((_, _) {}),
      ],
    );
    addTearDown(container.dispose);
    container.listen(lastFmSyncProvider, (_, _) {});
    container.listen(lastFmReadFailedProvider, (_, _) {});
    await pumpEventQueue();
    repository.calls.clear();
  }

  LastFmScrobbling? scrobbling() =>
      container.read(lastFmControllerProvider).scrobbling;

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    repository = FakeLastFmRepository();
  });

  test('lastfm.scrobbling_changed con data {} se interpreta', () {
    final RealtimeEvent? event = parseRealtimeEvent(
      'lastfm.scrobbling_changed',
      jsonEncode(<String, Object?>{'data': <String, Object?>{}}),
    );
    expect(event, isA<LastFmScrobblingChangedEvent>());
  });

  test('un tipo desconocido sigue descartado', () {
    expect(
      parseRealtimeEvent(
        'lastfm.something_else',
        jsonEncode(<String, Object?>{'data': <String, Object?>{}}),
      ),
      isNull,
    );
  });

  test('el evento relee el estado y los scrobbles recientes', () async {
    await start(_body());
    repository.onStatus = () async => _ok(_body(unconfirmed: 5));

    await emit(const LastFmScrobblingChangedEvent());

    expect(calls('status'), 1);
    expect(calls('recentScrobbles'), 1);
    expect(scrobbling()?.unconfirmed, 5);
  });

  test('hello relee el estado y los scrobbles recientes', () async {
    await start(_body());
    await emit(
      const RealtimeHello(
        sessionId: 's',
        heartbeatSeconds: 15,
        streamTtlSeconds: 3600,
      ),
    );
    expect(calls('status'), 1);
    expect(calls('recentScrobbles'), 1);
  });

  test('volver a primer plano con vínculo relee', () async {
    await start(_body());
    WidgetsBinding.instance.handleAppLifecycleStateChanged(
      AppLifecycleState.resumed,
    );
    await pumpEventQueue();
    expect(calls('status'), 1);
    expect(calls('recentScrobbles'), 1);
  });

  test('sin vínculo no se leen las recientes', () async {
    await start(_body(state: 'not_linked', unconfirmed: null));
    await emit(const LastFmScrobblingChangedEvent());
    expect(calls('status'), 1);
    expect(calls('recentScrobbles'), 0);
  });

  test('una ráfaga no solapa lecturas: una en vuelo y una pendiente', () async {
    await start(_body());
    final List<Completer<LastFmResult<LastFmStatus>>> reads =
        <Completer<LastFmResult<LastFmStatus>>>[];
    repository.onStatus = () {
      final Completer<LastFmResult<LastFmStatus>> reply =
          Completer<LastFmResult<LastFmStatus>>();
      reads.add(reply);
      return reply.future;
    };
    for (int i = 0; i < 6; i++) {
      await emit(const LastFmScrobblingChangedEvent());
    }
    expect(calls('status'), 1);

    reads.first.complete(_ok(_body()));
    await pumpEventQueue();
    expect(calls('status'), 2);
    reads.last.complete(_ok(_body()));
    await pumpEventQueue();
    expect(calls('status'), 2);
    expect(calls('recentScrobbles'), 2);
  });

  group('fallo de lectura', () {
    test('con el estado ya cargado: señal y se conserva lo último', () async {
      await start(_body());
      repository.onStatus = () async =>
          const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);

      await emit(const LastFmScrobblingChangedEvent());

      expect(container.read(lastFmReadFailedProvider), isTrue);
      expect(scrobbling()?.unconfirmed, 3);
      expect(
        container.read(lastFmControllerProvider).linkState,
        LastFmLinkState.linked,
      );

      repository.onStatus = () async => _ok(_body(unconfirmed: 2));
      await emit(const LastFmScrobblingChangedEvent());
      expect(container.read(lastFmReadFailedProvider), isFalse);
    });

    test('scrobbling nulo tras lectura correcta: sin señal', () async {
      await start(_body());
      repository.onStatus = () async => _ok(_body(unconfirmed: null));

      await emit(const LastFmScrobblingChangedEvent());

      expect(container.read(lastFmReadFailedProvider), isFalse);
      expect(scrobbling(), isNull);
    });
  });

  group('cifra de «queued to retry»', () {
    Future<LastFmActionResult> retry({required int discardedAfter}) async {
      await start(_body(unconfirmed: 5, discarded: 1));
      repository.onRetryScrobbles = () async =>
          _ok(_body(unconfirmed: 0, discarded: discardedAfter));
      return container.read(lastFmControllerProvider.notifier).retryScrobbles();
    }

    test('sin caducadas: todas se reintentan', () async {
      expect((await retry(discardedAfter: 1)).queuedCount, 5);
    });

    test('con filas caducadas se restan', () async {
      expect((await retry(discardedAfter: 3)).queuedCount, 3);
    });

    test('todas caducadas: 0, sin pasar de cero', () async {
      expect((await retry(discardedAfter: 9)).queuedCount, 0);
    });
  });
}
