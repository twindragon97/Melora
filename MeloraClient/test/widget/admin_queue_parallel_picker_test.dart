// M24c-3 C4b: «Maximum parallel jobs» (marcos 06 de móvil y D06 de escritorio de
// `docs/design/m24c-*.html`). Elegir un chip no pide nada; «Save» pide el
// `PUT`, la fila cambia antes de la respuesta y un error devuelve el valor y
// deja marca persistente. Los JSON tienen la forma que emite el servidor.
library;

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/state/admin_downloads_queue.dart';
import 'package:melora_client/ui/melora_toggle.dart';
import 'package:melora_client/ui/settings_group.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

/// Sesión que gestiona la cola y sus ajustes.
class _SettingsSession extends QueueSession {
  @override
  Set<Permission> get permissions => const <Permission>{
    Permission.downloadsQueueRead,
    Permission.downloadsQueueManage,
    Permission.downloadsSettingsManage,
  };
}

typedef _PutHandler = FutureOr<ResponseBody> Function(RequestOptions options);

/// El servidor falso con estado. [holdNextGets] retiene los siguientes `GET`
/// para que la prueba decida cuándo y con qué contestan (en [held], por orden).
class _FakeServer {
  int maxParallel = 2;
  bool isPaused = false;
  String generatedAt = '2026-11-09T13:20:00.123456+00:00';
  int _toHold = 0;
  final List<Completer<ResponseBody>> held = <Completer<ResponseBody>>[];

  void holdNextGets(int count) => _toHold = count;

  FutureOr<ResponseBody> _answerGet() {
    if (_toHold == 0) {
      return queueJson(_body()..['generated_at'] = generatedAt);
    }
    _toHold--;
    final Completer<ResponseBody> reply = Completer<ResponseBody>();
    held.add(reply);
    return reply.future;
  }

  // Cifras que no coinciden con 1 a 4 para que el valor de la fila sea el
  // único texto «3» de la pantalla.
  Map<String, Object?> _body() => queueBody(
    maxParallel: maxParallel,
    paused: isPaused,
    downloading: 7,
    queued: 8,
  );
}

bool _isPut(RequestOptions r) =>
    r.uri.path.endsWith('/settings/max-parallel-jobs');

Future<QueueAdapter> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  required _PutHandler onPut,
  _FakeServer? server,
  SessionController Function()? session,
}) async {
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 2000)
      : const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _FakeServer fake = server ?? _FakeServer();
  final QueueAdapter adapter = QueueAdapter((RequestOptions options) async {
    if (options.uri.path.endsWith('/pause')) {
      fake.isPaused = options.method == 'PUT';
      return queueJson(<String, Object?>{
        'paused': fake.isPaused,
        'paused_at': fake.isPaused ? '2026-11-09T13:21:00+00:00' : null,
        'paused_by': null,
      });
    }
    if (!_isPut(options)) {
      return fake._answerGet();
    }
    final ResponseBody reply = await onPut(options);
    if (reply.statusCode == 200) {
      fake.maxParallel = (options.data as Map<String, dynamic>)['value'] as int;
    }
    return reply;
  });
  QueueChannelController.controller =
      StreamController<RealtimeEvent>.broadcast();
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(session ?? _SettingsSession.new),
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
        theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        home: const AdminScreen(section: 'queue'),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return adapter;
}

ResponseBody _applied(int value) => queueJson(<String, Object?>{
  'max_parallel_jobs': value,
  'max_parallel_jobs_limit': 4,
});

List<RequestOptions> _puts(QueueAdapter adapter) =>
    adapter.requests.where(_isPut).toList();

final Finder _row = find.text(AppStrings.adminMaxParallelJobs);
final Finder _save = find.byKey(const ValueKey<String>('parallel-save'));
final Finder _cancel = find.byKey(const ValueKey<String>('parallel-cancel'));
final Finder _errorMark = find.byKey(const ValueKey<String>('parallel-error'));
final Finder _pickerBody = find.text(AppStrings.adminParallelBody);

/// El texto [value] dentro de «Queue settings», no en los chips del selector.
Finder _rowValue(String value) => find.descendant(
  of: find.ancestor(of: _row, matching: find.byType(SettingsGroup)),
  matching: find.text(value),
);

List<RequestOptions> _gets(QueueAdapter adapter) => adapter.requests
    .where(
      (RequestOptions r) =>
          !_isPut(r) &&
          !r.uri.path.endsWith('/pause') &&
          r.method == 'GET',
    )
    .toList();

const String _laterThanEvent = '2026-11-09T13:30:00.000000+00:00';

AdminDownloadsQueueChangedEvent _queueEvent({
  required int maxParallel,
  bool paused = false,
  String generatedAt = '2026-11-09T13:25:00.000000+00:00',
}) => AdminDownloadsQueueChangedEvent(
  AdminDownloadsQueue.fromJson(
    queueBody(
      maxParallel: maxParallel,
      paused: paused,
      downloading: 7,
      queued: 8,
    )..['generated_at'] = generatedAt,
  ),
);

Finder _chip(int value) => find.byKey(ValueKey<String>('parallel-chip-$value'));

/// El chip marcado pinta su borde (`inset 0 0 0 1px`); los demás lo llevan
/// transparente, para que todos midan lo mismo.
bool _isChipOn(WidgetTester tester, int value) {
  final Container box = tester.widget<Container>(
    find.descendant(of: _chip(value), matching: find.byType(Container)),
  );
  final Border border = (box.decoration! as BoxDecoration).border! as Border;
  return border.top.color != Colors.transparent;
}

Future<void> _openAndSave(WidgetTester tester, int value) async {
  await tester.tap(_row);
  await tester.pumpAndSettle();
  await tester.tap(_chip(value));
  await tester.pump();
  await tester.tap(_save);
}

void main() {
  for (final MeloraShell shell in <MeloraShell>[
    MeloraShell.mobile,
    MeloraShell.desktop,
  ]) {
    group('paralelismo máximo en ${shell.name}', () {
      testWidgets('la fila abre el selector con el valor actual marcado', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, onPut: (_) => _applied(2));

        await tester.tap(_row);
        await tester.pumpAndSettle();

        expect(_pickerBody, findsOneWidget);
        expect(find.text(AppStrings.adminParallelWarning), findsOneWidget);
        expect(find.text(AppStrings.adminParallelSave), findsOneWidget);
        expect(_isChipOn(tester, 2), isTrue);
        expect(_isChipOn(tester, 1), isFalse);
        expect(_isChipOn(tester, 3), isFalse);
        expect(_chip(4), findsOneWidget);
        expect(_chip(5), findsNothing);
      });

      testWidgets('todos los chips miden lo mismo, marcado o no', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, onPut: (_) => _applied(2));

        await tester.tap(_row);
        await tester.pumpAndSettle();

        final Size marked = tester.getSize(_chip(2));
        expect(tester.getSize(_chip(1)), marked);
        expect(tester.getSize(_chip(3)), marked);
        expect(tester.getSize(_chip(4)), marked);
      });

      testWidgets('si pierde el permiso con el selector abierto, «Save» no '
          'pide nada', (WidgetTester tester) async {
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          onPut: (_) => _applied(3),
        );

        await tester.tap(_row);
        await tester.pumpAndSettle();
        await tester.tap(_chip(3));
        await tester.pump();

        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(AdminScreen)),
        );
        (container.read(sessionControllerProvider.notifier) as QueueSession)
            .replaceState(
              container
                  .read(sessionControllerProvider)
                  .copyWith(
                    permissions: const <Permission>{
                      Permission.downloadsQueueRead,
                      Permission.downloadsQueueManage,
                    },
                  ),
            );
        await tester.pump();
        await tester.tap(_save);
        await tester.pumpAndSettle();

        expect(_puts(adapter), isEmpty);
        expect(_errorMark, findsNothing);
      });

      testWidgets('si otro admin cambia el valor con el selector abierto, '
          'elegir el valor antiguo sí pide el PUT', (
        WidgetTester tester,
      ) async {
        final _FakeServer server = _FakeServer();
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          onPut: (_) => _applied(2),
          server: server,
        );

        await tester.tap(_row);
        await tester.pumpAndSettle();
        // Otro admin lo deja en 3: el evento discrepa y la lectura lo trae.
        server.maxParallel = 3;
        server.generatedAt = _laterThanEvent;
        QueueChannelController.controller.add(_queueEvent(maxParallel: 3));
        await tester.pumpAndSettle();
        expect(_rowValue('3'), findsOneWidget);

        await tester.tap(_chip(2));
        await tester.pump();
        await tester.tap(_save);
        await tester.pumpAndSettle();

        expect(_puts(adapter), hasLength(1));
        expect(_puts(adapter).single.data, <String, Object?>{'value': 2});
      });

      testWidgets('si cambia el usuario con el selector abierto, «Save» no '
          'pide nada', (WidgetTester tester) async {
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          onPut: (_) => _applied(3),
        );

        await tester.tap(_row);
        await tester.pumpAndSettle();
        await tester.tap(_chip(3));
        await tester.pump();

        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(AdminScreen)),
        );
        final SessionState current = container.read(sessionControllerProvider);
        (container.read(sessionControllerProvider.notifier) as QueueSession)
            .replaceState(
              current.copyWith(user: current.user!.copyWith(id: 'u-otra')),
            );
        await tester.pump();
        await tester.tap(_save);
        await tester.pumpAndSettle();

        expect(_puts(adapter), isEmpty);
        expect(_errorMark, findsNothing);
      });

      testWidgets('«Cancel» no hace ninguna petición ni cambia la fila', (
        WidgetTester tester,
      ) async {
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          onPut: (_) => _applied(3),
        );

        await tester.tap(_row);
        await tester.pumpAndSettle();
        await tester.tap(_chip(3));
        await tester.pump();
        await tester.tap(_cancel);
        await tester.pumpAndSettle();

        expect(_pickerBody, findsNothing);
        expect(_puts(adapter), isEmpty);
        await tester.tap(_row);
        await tester.pumpAndSettle();
        expect(_isChipOn(tester, 2), isTrue);
      });

      testWidgets('«Save» con el mismo valor cierra sin pedir nada', (
        WidgetTester tester,
      ) async {
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          onPut: (_) => _applied(2),
        );

        await tester.tap(_row);
        await tester.pumpAndSettle();
        await tester.tap(_save);
        await tester.pumpAndSettle();

        expect(_pickerBody, findsNothing);
        expect(_puts(adapter), isEmpty);
      });

      testWidgets('elegir 3 y «Save» pide PUT y la fila sale antes de la '
          'respuesta', (WidgetTester tester) async {
        final Completer<ResponseBody> response = Completer<ResponseBody>();
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          onPut: (_) => response.future,
        );
        addTearDown(() {
          if (!response.isCompleted) {
            response.complete(_applied(3));
          }
        });

        await _openAndSave(tester, 3);
        // La fila ya muestra 3 a los pocos milisegundos, antes de que la hoja
        // termine de cerrarse y mucho antes de la respuesta.
        await tester.pump();
        expect(_rowValue('3'), findsOneWidget);
        await tester.pumpAndSettle();

        expect(response.isCompleted, isFalse);
        expect(_pickerBody, findsNothing);
        expect(find.text('3'), findsOneWidget);
        expect(_puts(adapter).single.method, 'PUT');
        expect(_puts(adapter).single.data, <String, Object?>{'value': 3});

        response.complete(_applied(3));
        await tester.pumpAndSettle();
        expect(find.text('3'), findsOneWidget);
        expect(_errorMark, findsNothing);
      });

      testWidgets('con una petición en vuelo la fila no se puede tocar', (
        WidgetTester tester,
      ) async {
        final Completer<ResponseBody> response = Completer<ResponseBody>();
        await _pump(tester, shell, onPut: (_) => response.future);
        addTearDown(() {
          if (!response.isCompleted) {
            response.complete(_applied(3));
          }
        });

        await _openAndSave(tester, 3);
        await tester.pumpAndSettle();
        await tester.tap(_row);
        await tester.pumpAndSettle();

        expect(_pickerBody, findsNothing);
      });

      testWidgets('un 503 devuelve la fila a su valor y deja una marca que '
          'persiste', (WidgetTester tester) async {
        await _pump(
          tester,
          shell,
          onPut: (_) => queueJson(<String, Object>{'code': 'unavailable'}, 503),
        );

        await _openAndSave(tester, 3);
        await tester.pumpAndSettle();

        expect(find.text('3'), findsNothing);
        expect(_rowValue('2'), findsOneWidget);
        expect(_errorMark, findsOneWidget);
        expect(find.text(AppStrings.adminQueueUnavailable), findsOneWidget);

        await tester.pump(const Duration(seconds: 10));
        expect(_errorMark, findsOneWidget);
      });

      testWidgets('un 422 usa el texto propio del paralelismo', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          onPut: (_) => queueJson(<String, Object>{
            'code': 'downloads.max_parallel_jobs_out_of_range',
          }, 422),
        );

        await _openAndSave(tester, 4);
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.adminParallelFailed), findsOneWidget);
        expect(find.text('4'), findsNothing);
        expect(_rowValue('2'), findsOneWidget);
      });

      testWidgets('sin «downloads.settings.manage» la fila se ve pero no abre '
          'nada', (WidgetTester tester) async {
        await _pump(
          tester,
          shell,
          onPut: (_) => _applied(3),
          session: QueueSession.new,
        );

        expect(_row, findsOneWidget);
        await tester.tap(_row);
        await tester.pumpAndSettle();

        expect(_pickerBody, findsNothing);
      });

      testWidgets('un evento con el valor viejo tras el 200 no revierte la '
          'confirmación y provoca una lectura nueva', (
        WidgetTester tester,
      ) async {
        final _FakeServer server = _FakeServer();
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          onPut: (_) => _applied(3),
          server: server,
        );
        // La lectura posterior al 200 falla: la confirmación se mantiene y no
        // hay lectura en vuelo, así que el evento atrasado sí pide otra.
        server.holdNextGets(1);
        await _openAndSave(tester, 3);
        await tester.pumpAndSettle();
        expect(server.held, hasLength(1));
        server.held[0].complete(
          queueJson(<String, Object>{'code': 'unavailable'}, 503),
        );
        await tester.pumpAndSettle();
        expect(_rowValue('3'), findsOneWidget);
        final int getsBefore = _gets(adapter).length;
        server.generatedAt = _laterThanEvent;

        // El servidor leyó justo antes de nuestro commit; el evento llega tarde.
        QueueChannelController.controller.add(_queueEvent(maxParallel: 2));
        await tester.pumpAndSettle();

        expect(_rowValue('3'), findsOneWidget);
        expect(_gets(adapter), hasLength(getsBefore + 1));
      });

      testWidgets('varios eventos discrepantes con una lectura en vuelo no '
          'piden más que esa lectura', (WidgetTester tester) async {
        final _FakeServer server = _FakeServer();
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          onPut: (_) => _applied(3),
          server: server,
        );
        server.holdNextGets(1);
        await _openAndSave(tester, 3);
        await tester.pumpAndSettle();
        expect(server.held, hasLength(1));
        addTearDown(() {
          if (!server.held[0].isCompleted) {
            server.held[0].complete(queueJson(server._body()));
          }
        });
        final int getsBefore = _gets(adapter).length;

        for (int i = 1; i <= 3; i++) {
          QueueChannelController.controller.add(
            _queueEvent(
              maxParallel: 2,
              generatedAt: '2026-11-09T13:2$i:00.000000+00:00',
            ),
          );
          await tester.pump();
        }
        await tester.pumpAndSettle();

        expect(_gets(adapter), hasLength(getsBefore));
        expect(_rowValue('3'), findsOneWidget);
      });

      testWidgets('con la pausa y el paralelismo confirmados, un evento que '
          'coincide con una y discrepa de la otra suelta solo la pausa y pide '
          'una lectura', (WidgetTester tester) async {
        final _FakeServer server = _FakeServer();
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          onPut: (_) => _applied(3),
          server: server,
        );
        // Las dos lecturas posteriores a los 200 fallan: las dos confirmaciones
        // siguen vivas y no hay ninguna lectura en vuelo.
        server.holdNextGets(2);
        await _openAndSave(tester, 3);
        await tester.pumpAndSettle();
        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey<String>('pause-queue-confirm')),
        );
        await tester.pumpAndSettle();
        expect(server.held, isNotEmpty);
        for (final Completer<ResponseBody> reply in server.held) {
          reply.complete(
            queueJson(<String, Object>{'code': 'unavailable'}, 503),
          );
        }
        await tester.pumpAndSettle();
        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(AdminScreen)),
        );
        expect(
          container.read(adminQueuePauseControllerProvider).confirmed,
          isNotNull,
        );
        expect(
          container.read(adminQueueParallelControllerProvider).confirmed,
          isNotNull,
        );
        final int heldBefore = server.held.length;
        final int getsBefore = _gets(adapter).length;
        server.holdNextGets(1);

        // Coincide con la pausa (en pausa) y discrepa del paralelismo (2 y no 3).
        QueueChannelController.controller.add(
          _queueEvent(maxParallel: 2, paused: true),
        );
        await tester.pumpAndSettle();

        expect(
          container.read(adminQueuePauseControllerProvider).confirmed,
          isNull,
        );
        expect(
          container.read(adminQueueParallelControllerProvider).confirmed,
          isNotNull,
        );
        expect(_gets(adapter), hasLength(getsBefore + 1));
        expect(server.held, hasLength(heldBefore + 1));
        final Completer<ResponseBody> inFlight = server.held.last;
        addTearDown(() {
          if (!inFlight.isCompleted) {
            inFlight.complete(queueJson(server._body()));
          }
        });

        // Con esa lectura en vuelo, otro evento discrepante no relanza.
        QueueChannelController.controller.add(
          _queueEvent(
            maxParallel: 2,
            paused: true,
            generatedAt: '2026-11-09T13:26:00.000000+00:00',
          ),
        );
        await tester.pump();
        await tester.pumpAndSettle();

        expect(_gets(adapter), hasLength(getsBefore + 1));
        expect(
          container.read(adminQueueParallelControllerProvider).confirmed,
          isNotNull,
        );
      });

      testWidgets('un cambio real de otro admin: el evento discrepa y la '
          'lectura posterior lo confirma', (WidgetTester tester) async {
        final _FakeServer server = _FakeServer();
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          onPut: (_) => _applied(3),
          server: server,
        );
        server.holdNextGets(1);
        await _openAndSave(tester, 3);
        await tester.pumpAndSettle();
        server.held[0].complete(
          queueJson(<String, Object>{'code': 'unavailable'}, 503),
        );
        await tester.pumpAndSettle();
        expect(_rowValue('3'), findsOneWidget);
        final int getsBefore = _gets(adapter).length;

        // Otro admin lo dejó en 1: el evento discrepa, se relee y la lectura,
        // pedida después de confirmar, lo confirma.
        server.maxParallel = 1;
        server.generatedAt = _laterThanEvent;
        QueueChannelController.controller.add(_queueEvent(maxParallel: 1));
        await tester.pumpAndSettle();

        expect(_gets(adapter), hasLength(getsBefore + 1));
        expect(find.text('3'), findsNothing);
        expect(_rowValue('1'), findsOneWidget);
      });
    });
  }
}
