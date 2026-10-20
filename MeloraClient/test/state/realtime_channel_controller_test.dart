// Dueño del canal de eventos (M19 C1): ciclo de vida móvil/escritorio y
// alcance por usuario.

import 'package:dio/dio.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';
import '../support/realtime_fakes.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late SseAdapter adapter;
  late ManualRealtimeScheduler scheduler;

  ProviderContainer build(MeloraShell shell) {
    FakeSignedInSession.userId = 'user-a';
    adapter = SseAdapter();
    scheduler = ManualRealtimeScheduler();
    final Dio dio = Dio()..httpClientAdapter = adapter;
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        sessionDioProvider.overrideWithValue(dio),
        realtimeSchedulerProvider.overrideWithValue(scheduler.call),
        platformOverrideProvider.overrideWithValue(shell),
      ],
    );
    addTearDown(container.dispose);
    container.listen(realtimeChannelControllerProvider, (_, _) {});
    return container;
  }

  RealtimeChannelController controllerOf(ProviderContainer c) =>
      c.read(realtimeChannelControllerProvider.notifier);

  test(
    'con sesión abre el canal; la URL del servidor y sin token en la URL',
    () async {
      build(MeloraShell.mobile);
      await pumpEventQueue();
      expect(adapter.opened, 1);
      expect(
        adapter.requests.single.uri.toString(),
        'http://melora.test/api/v1/events',
      );
    },
  );

  test(
    'móvil: paused cierra, resumed reabre; inactive también cierra',
    () async {
      final ProviderContainer c = build(MeloraShell.mobile);
      await pumpEventQueue();

      controllerOf(c).onLifecycleChanged(AppLifecycleState.inactive);
      await pumpEventQueue();
      expect(adapter.connections.single.wasCancelled, isTrue);
      expect(c.read(realtimeChannelControllerProvider), isA<RealtimeStopped>());

      controllerOf(c).onLifecycleChanged(AppLifecycleState.resumed);
      await pumpEventQueue();
      expect(adapter.opened, 2);
    },
  );

  test('escritorio: inactive NO cierra; hidden sí', () async {
    final ProviderContainer c = build(MeloraShell.desktop);
    await pumpEventQueue();

    controllerOf(c).onLifecycleChanged(AppLifecycleState.inactive);
    await pumpEventQueue();
    expect(adapter.connections.single.wasCancelled, isFalse);

    controllerOf(c).onLifecycleChanged(AppLifecycleState.hidden);
    await pumpEventQueue();
    expect(adapter.connections.single.wasCancelled, isTrue);
  });

  test('cambio de usuario cierra el canal del anterior y abre uno nuevo; '
      'sin usuario no hay canal', () async {
    final ProviderContainer c = build(MeloraShell.desktop);
    await pumpEventQueue();
    final FakeSignedInSession session =
        c.read(sessionControllerProvider.notifier) as FakeSignedInSession;

    session.signInAs('user-b');
    await pumpEventQueue();
    expect(adapter.connections.first.wasCancelled, isTrue);
    expect(adapter.opened, 2);

    session.signInAs(null);
    await pumpEventQueue();
    expect(adapter.connections.last.wasCancelled, isTrue);
    expect(adapter.opened, 2);
    expect(c.read(realtimeChannelControllerProvider), isA<RealtimeStopped>());
  });

  test('un superseded no se reintenta hasta volver a primer plano', () async {
    final ProviderContainer c = build(MeloraShell.mobile);
    await pumpEventQueue();
    adapter.connections.single.send(
      sseEvent('stream_closing', <String, Object?>{
        'reason': 'superseded',
        'retryable': false,
      }),
    );
    await pumpEventQueue();
    expect(c.read(realtimeChannelControllerProvider), isA<RealtimeDisplaced>());

    scheduler.fireAllPending();
    await pumpEventQueue();
    expect(adapter.opened, 1);

    controllerOf(c).onLifecycleChanged(AppLifecycleState.resumed);
    await pumpEventQueue();
    expect(adapter.opened, 2);
  });
}
