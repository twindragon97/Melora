// M24c-4 C5c: panel de escritorio D05, ficha de una cuenta junto a la tabla de
// la cola. Los cuerpos tienen la forma que emite el servidor y pasan por
// `fromJson` real.
library;

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

const String _accountsPath = '/api/v1/admin/downloads/queue/accounts/';

Map<String, Object?> _job(String id, String title, {String state = 'queued'}) =>
    <String, Object?>{
      'job_id': id,
      'track_id': 't-$id',
      'title': title,
      'artist': 'Artist of $title',
      'artwork': null,
      'state': state,
      'progress': <String, Object?>{'bytes_done': 0, 'bytes_total': null},
      'prioritised': false,
    };

Map<String, Object?> _ficha(
  String id,
  String name,
  List<Map<String, Object?>> jobs,
) => <String, Object?>{
  'account': <String, Object?>{
    'user_id': id,
    'display_name': name,
    'username': name.toLowerCase(),
  },
  'jobs': jobs,
  'generated_at': '2026-11-11T10:00:00.123456+00:00',
};

/// Qué contesta el servidor a cada ficha; la prueba lo cambia a mano.
class _Server {
  final Map<String, ResponseBody Function()> fichas =
      <String, ResponseBody Function()>{
        'u-joel': () => queueJson(
          _ficha('u-joel', 'Joel', <Map<String, Object?>>[
            _job('j1', 'Thunderstruck'),
          ]),
        ),
        'u-marta': () => queueJson(
          _ficha('u-marta', 'Marta', <Map<String, Object?>>[
            _job('m1', 'Bohemian Rhapsody'),
          ]),
        ),
      };
}

final Finder _panel = find.byKey(const ValueKey<String>('queue-account-panel'));
Finder _row(String id) => find.byKey(ValueKey<String>('queue-account-row-$id'));

bool _isHighlighted(WidgetTester tester, String id) {
  final Container container = tester.widget<Container>(
    find.descendant(of: _row(id), matching: find.byType(Container)).first,
  );
  return (container.decoration! as BoxDecoration).color != null;
}

Future<ProviderContainer> _pump(WidgetTester tester, _Server server) async {
  tester.view.physicalSize = const Size(1600, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final QueueAdapter adapter = QueueAdapter((RequestOptions o) {
    final String path = o.uri.path;
    if (path.startsWith(_accountsPath)) {
      return server.fichas[path.substring(_accountsPath.length)]!();
    }
    return queueJson(queueBody());
  });
  QueueChannelController.controller =
      StreamController<RealtimeEvent>.broadcast();
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(QueueSession.new),
      realtimeChannelControllerProvider.overrideWith(
        QueueChannelController.new,
      ),
      sessionDioProvider.overrideWithValue(Dio()..httpClientAdapter = adapter),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: MeloraTheme.desktop(),
        home: const AdminScreen(section: 'queue'),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return container;
}

Future<void> _tap(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.tap(finder);
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('tocar una cuenta abre el panel con su ficha y resalta la fila', (
    WidgetTester tester,
  ) async {
    await _pump(tester, _Server());
    expect(_panel, findsNothing);
    expect(_isHighlighted(tester, 'u-marta'), isFalse);

    await _tap(tester, _row('u-marta'));

    expect(_panel, findsOneWidget);
    expect(
      find.descendant(of: _panel, matching: find.text('Marta')),
      findsOneWidget,
    );
    expect(find.text(AppStrings.adminAccountQueueLead), findsOneWidget);
    expect(
      find.descendant(of: _panel, matching: find.text('QUEUED')),
      findsOneWidget,
    );
    expect(find.text('Bohemian Rhapsody'), findsOneWidget);
    expect(_isHighlighted(tester, 'u-marta'), isTrue);
    expect(_isHighlighted(tester, 'u-joel'), isFalse);
    // Tabla y panel a la vez.
    expect(_row('u-joel'), findsOneWidget);
  });

  testWidgets('cambiar de sesión vacía la selección del panel', (
    WidgetTester tester,
  ) async {
    final ProviderContainer container = await _pump(tester, _Server());
    await _tap(tester, _row('u-marta'));
    expect(_panel, findsOneWidget);

    final SessionState current = container.read(sessionControllerProvider);
    (container.read(sessionControllerProvider.notifier) as QueueSession)
        .replaceState(
          current.copyWith(user: current.user!.copyWith(id: 'u-otra')),
        );
    await tester.pumpAndSettle();

    expect(_panel, findsNothing);
    expect(_isHighlighted(tester, 'u-marta'), isFalse);
  });

  testWidgets('la fila y la X del panel llevan cursor de mano', (
    WidgetTester tester,
  ) async {
    await _pump(tester, _Server());
    await _tap(tester, _row('u-marta'));

    Finder hand(Finder inner) => find.ancestor(
      of: inner,
      matching: find.byWidgetPredicate(
        (Widget w) => w is MouseRegion && w.cursor == SystemMouseCursors.click,
      ),
    );
    expect(hand(_row('u-marta')), findsWidgets);
    expect(
      hand(find.byKey(const ValueKey<String>('account-panel-close'))),
      findsWidgets,
    );
  });

  testWidgets('tocar otra cuenta cambia el panel a la nueva', (
    WidgetTester tester,
  ) async {
    await _pump(tester, _Server());
    await _tap(tester, _row('u-marta'));
    await _tap(tester, _row('u-joel'));

    expect(
      tester
          .widget<Text>(
            find.byKey(const ValueKey<String>('account-panel-title')),
          )
          .data,
      'Joel',
    );
    expect(find.text('Thunderstruck'), findsOneWidget);
    expect(find.text('Bohemian Rhapsody'), findsNothing);
    expect(_isHighlighted(tester, 'u-joel'), isTrue);
    expect(_isHighlighted(tester, 'u-marta'), isFalse);
  });

  testWidgets('tocar la misma fila o el boton de cerrar cierra el panel', (
    WidgetTester tester,
  ) async {
    await _pump(tester, _Server());
    await _tap(tester, _row('u-marta'));
    await _tap(tester, _row('u-marta'));
    expect(_panel, findsNothing);
    expect(_isHighlighted(tester, 'u-marta'), isFalse);

    await _tap(tester, _row('u-marta'));
    expect(_panel, findsOneWidget);
    await _tap(
      tester,
      find.byKey(const ValueKey<String>('account-panel-close')),
    );
    expect(_panel, findsNothing);
    expect(_isHighlighted(tester, 'u-marta'), isFalse);
  });

  testWidgets('una ficha vacia cierra el panel y lo dice', (
    WidgetTester tester,
  ) async {
    final _Server server = _Server();
    server.fichas['u-marta'] = () =>
        queueJson(_ficha('u-marta', 'Marta', <Map<String, Object?>>[]));
    final ProviderContainer container = await _pump(tester, server);
    await _tap(tester, _row('u-marta'));

    expect(_panel, findsNothing);
    expect(
      container.read(toastControllerProvider).message,
      AppStrings.adminAccountQueueEmptied('Marta'),
    );
  });

  testWidgets('un error deja el panel abierto con el aviso y reintento', (
    WidgetTester tester,
  ) async {
    final _Server server = _Server();
    server.fichas['u-marta'] = () => queueJson(<String, Object?>{}, 500);
    await _pump(tester, server);
    await _tap(tester, _row('u-marta'));

    expect(_panel, findsOneWidget);
    expect(
      find.byKey(const ValueKey<String>('account-queue-error')),
      findsOneWidget,
    );
    expect(find.text(AppStrings.adminUsersRetry), findsOneWidget);
  });

  testWidgets('un 404 deja el panel con el aviso y «volver» lo cierra', (
    WidgetTester tester,
  ) async {
    final _Server server = _Server();
    server.fichas['u-marta'] = () =>
        queueJson(<String, Object?>{'code': 'users.not_found'}, 404);
    await _pump(tester, server);
    await _tap(tester, _row('u-marta'));

    expect(find.text(AppStrings.adminAccountQueueNotFound), findsOneWidget);
    await _tap(tester, find.text(AppStrings.adminAccountQueueBack));
    expect(_panel, findsNothing);
  });
}
