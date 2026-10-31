// U-C2 (m21-lastfm-link.md §4.4, §5): el refresco del vínculo de Last.fm por
// `account.link_changed`, `hello`, primer plano y respaldo sin canal; y D-15.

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
  static RealtimeConnectionState connection = const RealtimeOpen();

  @override
  Stream<RealtimeEvent> get events => controller.stream;

  @override
  RealtimeConnectionState build() => connection;
}

const AccountLinkChangedEvent lastFmChanged = AccountLinkChangedEvent(
  provider: 'lastfm',
  state: 'linked',
);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late ProviderContainer container;
  late FakeLastFmRepository repository;
  late List<void Function()> ticks;
  late DateTime now;

  Future<void> emit(RealtimeEvent event) async {
    _FakeChannelController.controller.add(event);
    await pumpEventQueue();
  }

  int statusCalls() =>
      repository.calls.where((String c) => c == 'status').length;

  LastFmLinkState linkState() =>
      container.read(lastFmControllerProvider).linkState;

  Future<void> resume() async {
    WidgetsBinding.instance.handleAppLifecycleStateChanged(
      AppLifecycleState.resumed,
    );
    await pumpEventQueue();
  }

  /// Arranca con el estado inicial del servidor y descarta la lectura inicial.
  Future<void> start(LastFmStatus initial) async {
    repository.onStatus = () async => LastFmSuccess<LastFmStatus>(initial);
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        realtimeChannelControllerProvider.overrideWith(
          _FakeChannelController.new,
        ),
        lastFmRepositoryProvider.overrideWithValue(repository),
        lastFmSyncClockProvider.overrideWithValue(() => now),
        lastFmBackupSchedulerProvider.overrideWithValue((
          Duration _,
          void Function() onElapsed,
        ) {
          ticks.add(onElapsed);
        }),
      ],
    );
    addTearDown(container.dispose);
    container.listen(lastFmSyncProvider, (_, _) {});
    await pumpEventQueue();
    repository.calls.clear();
  }

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    _FakeChannelController.connection = const RealtimeOpen();
    repository = FakeLastFmRepository();
    ticks = <void Function()>[];
    now = DateTime.utc(2026, 10, 29, 12);
  });

  test('account.link_changed se interpreta con proveedor y estado', () {
    final RealtimeEvent? event = parseRealtimeEvent(
      'account.link_changed',
      jsonEncode(<String, Object?>{
        'data': <String, Object?>{'provider': 'lastfm', 'state': 'linked'},
      }),
    );
    expect(event, isA<AccountLinkChangedEvent>());
    expect((event! as AccountLinkChangedEvent).provider, 'lastfm');
  });

  test('un evento desconocido sigue descartado', () {
    expect(
      parseRealtimeEvent(
        'account.something_else',
        jsonEncode(<String, Object?>{'data': <String, Object?>{}}),
      ),
      isNull,
    );
  });

  test('un evento de Last.fm cuesta una relectura', () async {
    await start(lastFmNotLinkedStatus);
    await emit(lastFmChanged);
    expect(statusCalls(), 1);
  });

  test('un evento de otro proveedor no relee', () async {
    await start(lastFmNotLinkedStatus);
    await emit(
      const AccountLinkChangedEvent(provider: 'spotify', state: 'linked'),
    );
    expect(statusCalls(), 0);
  });

  test('una ráfaga cuesta como mucho dos relecturas', () async {
    await start(lastFmNotLinkedStatus);
    final List<Completer<LastFmResult<LastFmStatus>>> reads =
        <Completer<LastFmResult<LastFmStatus>>>[];
    repository.onStatus = () {
      final Completer<LastFmResult<LastFmStatus>> reply =
          Completer<LastFmResult<LastFmStatus>>();
      reads.add(reply);
      return reply.future;
    };
    for (int i = 0; i < 5; i++) {
      await emit(lastFmChanged);
    }
    expect(statusCalls(), 1, reason: 'una en vuelo; las demás se agrupan');
    reads.first.complete(
      const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus),
    );
    await pumpEventQueue();
    expect(statusCalls(), 2, reason: 'una pendiente tras la primera');
    reads.last.complete(
      const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus),
    );
    await pumpEventQueue();
    expect(statusCalls(), 2);
  });

  test('hello (reconexión) relee', () async {
    await start(lastFmNotLinkedStatus);
    await emit(
      const RealtimeHello(
        sessionId: 's',
        heartbeatSeconds: 15,
        streamTtlSeconds: 3600,
      ),
    );
    expect(statusCalls(), 1);
  });

  int confirmCalls() =>
      repository.calls.where((String c) => c == 'confirmLink').length;

  Future<void> startPending() async {
    await start(lastFmNotLinkedStatus);
    repository.onStatus = () async =>
        LastFmSuccess<LastFmStatus>(lastFmPendingStatus());
    await emit(lastFmChanged);
    expect(linkState(), LastFmLinkState.pending);
    repository.calls.clear();
  }

  test('primer plano sin pendiente no confirma ni relee', () async {
    await start(lastFmNotLinkedStatus);
    await resume();
    expect(confirmCalls(), 0);
    expect(statusCalls(), 0);
  });

  test(
    'primer plano con pendiente confirma una vez y vincula (D-290)',
    () async {
      await startPending();
      repository.onConfirm = () async =>
          const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus);

      await resume();

      expect(confirmCalls(), 1);
      expect(linkState(), LastFmLinkState.linked);
    },
  );

  test('primer plano con pendiente aun no autorizado: sigue pending', () async {
    await startPending();
    repository.onConfirm = () async =>
        LastFmSuccess<LastFmStatus>(lastFmPendingStatus());

    await resume();

    expect(confirmCalls(), 1);
    expect(linkState(), LastFmLinkState.pending);
  });

  test('dos primeros planos con la primera en curso: una llamada', () async {
    await startPending();
    final Completer<LastFmResult<LastFmStatus>> reply =
        Completer<LastFmResult<LastFmStatus>>();
    repository.onConfirm = () => reply.future;

    await resume();
    await resume();
    expect(confirmCalls(), 1);

    reply.complete(const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus));
    await pumpEventQueue();
    expect(linkState(), LastFmLinkState.linked);
  });

  test(
    'dos primeros planos separados menos de 5 s: una sola llamada',
    () async {
      await startPending();
      repository.onConfirm = () async =>
          LastFmSuccess<LastFmStatus>(lastFmPendingStatus());

      await resume();
      now = now.add(const Duration(seconds: 4));
      await resume();

      expect(confirmCalls(), 1);
    },
  );

  test('dos primeros planos separados 5 s o mas: dos llamadas', () async {
    await startPending();
    repository.onConfirm = () async =>
        LastFmSuccess<LastFmStatus>(lastFmPendingStatus());

    await resume();
    now = now.add(lastFmForegroundConfirmGap);
    await resume();

    expect(confirmCalls(), 2);
  });

  test('el respaldo sin canal se para al dejar de haber pendiente', () async {
    _FakeChannelController.connection = const RealtimeConnecting();
    await start(lastFmPendingStatus());
    expect(linkState(), LastFmLinkState.pending);
    expect(ticks, hasLength(1));

    ticks.removeLast()();
    await pumpEventQueue();
    expect(statusCalls(), 1, reason: 'sin canal el respaldo relee');
    expect(ticks, hasLength(1), reason: 'sigue pendiente: se reprograma');

    repository.onStatus = () async =>
        const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus);
    ticks.removeLast()();
    await pumpEventQueue();
    expect(linkState(), LastFmLinkState.linked);
    expect(ticks, isEmpty, reason: 'ya no hay pendiente: se para solo');
  });

  test('con el canal abierto el respaldo no relee', () async {
    await start(lastFmPendingStatus());
    ticks.removeLast()();
    await pumpEventQueue();
    expect(statusCalls(), 0);
  });

  test('al vincular se invalidan los providers dependientes (D-15)', () async {
    await start(lastFmNotLinkedStatus);
    expect(container.read(personalizedMixesProvider), isEmpty);

    // El servidor dice «vinculado» y «listo»: el evento relee y el estado
    // cambia sin reiniciar nada, pero M23a no enseña mixes (ni maqueta).
    repository.onStatus = () async => const LastFmSuccess<LastFmStatus>(
      LastFmStatus(
        linkState: LastFmLinkState.linked,
        username: 'joel',
        readiness: PersonalizationReadiness.ready,
      ),
    );
    await emit(lastFmChanged);
    expect(linkState(), LastFmLinkState.linked);
    expect(
      container.read(lastFmControllerProvider).readiness,
      PersonalizationReadiness.ready,
    );
    expect(container.read(personalizedMixesProvider), isEmpty);
    expect(container.read(recommendationsProvider), isEmpty);
  });

  test('personalization.status_changed se interpreta y cuesta una '
      'relectura que cambia el estado', () async {
    final RealtimeEvent? event = parseRealtimeEvent(
      'personalization.status_changed',
      jsonEncode(<String, Object?>{
        'data': <String, Object?>{
          'state': 'warming',
          'reason_code': 'generation_not_available',
        },
      }),
    );
    expect(event, isA<PersonalizationStatusChangedEvent>());

    await start(lastFmLinkedStatus);
    expect(
      container.read(lastFmControllerProvider).readiness,
      PersonalizationReadiness.insufficient,
    );
    repository.onStatus = () async => LastFmSuccess<LastFmStatus>(
      parseLastFmStatus(<String, dynamic>{
        'state': 'linked',
        'username': 'joel',
        'personalization': <String, dynamic>{
          'state': 'warming',
          'reason_code': 'generation_not_available',
          'evaluated_at': '2026-10-29T12:00:00.000000Z',
        },
      }),
    );
    await emit(event!);
    expect(statusCalls(), 1);
    expect(
      container.read(lastFmControllerProvider).readiness,
      PersonalizationReadiness.warming,
    );
  });

  test('el evento de la sesión anterior no pisa al usuario nuevo', () async {
    await start(lastFmLinkedStatus);
    final Completer<LastFmResult<LastFmStatus>> reply =
        Completer<LastFmResult<LastFmStatus>>();
    repository.onStatus = () => reply.future;
    await emit(const PersonalizationStatusChangedEvent());
    repository.onStatus = () async =>
        const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus);
    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs('user-b');
    reply.complete(
      LastFmSuccess<LastFmStatus>(
        parseLastFmStatus(<String, dynamic>{
          'state': 'linked',
          'personalization': <String, dynamic>{'state': 'warming'},
        }),
      ),
    );
    await pumpEventQueue();
    await pumpEventQueue();
    expect(linkState(), LastFmLinkState.notLinked);
    expect(
      container.read(lastFmControllerProvider).readiness,
      PersonalizationReadiness.insufficient,
    );
  });

  test('al reconectar el canal (hello) se relee, por si se perdió el '
      'aviso de personalización', () async {
    await start(lastFmLinkedStatus);
    await emit(
      const RealtimeHello(
        sessionId: 's',
        heartbeatSeconds: 20,
        streamTtlSeconds: 600,
      ),
    );
    expect(statusCalls(), 1);
  });

  test('reconstruido ya en pending, el respaldo se arma (C-6)', () async {
    _FakeChannelController.connection = const RealtimeConnecting();
    await start(lastFmNotLinkedStatus);
    repository.onStatus = () async =>
        LastFmSuccess<LastFmStatus>(lastFmPendingStatus());
    await emit(lastFmChanged);
    expect(linkState(), LastFmLinkState.pending);
    ticks.clear();

    container.invalidate(lastFmSyncProvider);
    await pumpEventQueue();

    expect(linkState(), LastFmLinkState.pending);
    expect(ticks, hasLength(1), reason: 'el cambio no vuelve a saltar');
  });

  test(
    'el respaldo se para tras expiresAt aunque siga pendiente (C-7)',
    () async {
      _FakeChannelController.connection = const RealtimeConnecting();
      final LastFmStatus expired = lastFmPendingStatus(
        expiresAt: DateTime.now().subtract(const Duration(minutes: 1)),
      );
      await start(expired);
      expect(ticks, hasLength(1));

      ticks.removeLast()();
      await pumpEventQueue();
      expect(statusCalls(), 1);
      expect(linkState(), LastFmLinkState.pending, reason: 'el servidor calla');
      expect(ticks, isEmpty, reason: 'caducado: no se reprograma');
    },
  );
}
