// M24c-2 C3c: estado «en pausa» de la cola admin (marcos 04 de móvil y D04 de
// escritorio de `docs/design/m24c-*.html`): la nota azul y el subtítulo «paused
// by … at …» del interruptor. La hora se compara con la hora local calculada
// aquí, no con un valor fijo. Los JSON tienen la forma que emite el servidor.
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
import 'package:melora_client/ui/melora_toggle.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

const String _pausedAtUtc = '2026-11-09T14:20:00.123456+00:00';

String _localTime() {
  final DateTime local = DateTime.parse(_pausedAtUtc).toLocal();
  return '${local.hour.toString().padLeft(2, '0')}:'
      '${local.minute.toString().padLeft(2, '0')}';
}

Map<String, Object?> _body({
  required bool paused,
  Map<String, Object?>? pausedBy,
}) {
  final Map<String, Object?> body = queueBody(
    paused: paused,
    pausedBy: pausedBy,
  );
  (body['pause']! as Map<String, Object?>)['paused_at'] = paused
      ? _pausedAtUtc
      : null;
  return body;
}

Future<void> _pump(
  WidgetTester tester,
  MeloraShell shell,
  Map<String, Object?> body, {
  FutureOr<ResponseBody> Function(RequestOptions)? onPause,
}) async {
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 2000)
      : const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  // Como el servidor real: tras un `PUT`/`DELETE` aplicado, la cola que lee la
  // pantalla (la confirmación relanza la lectura) ya trae la pausa nueva, con
  // la cuenta de la sesión como autora.
  Map<String, Object?> currentBody = body;
  final QueueAdapter adapter = QueueAdapter((RequestOptions options) async {
    if (!options.uri.path.endsWith('/pause')) {
      return queueJson(currentBody);
    }
    final ResponseBody reply = await onPause!(options);
    if (reply.statusCode == 200) {
      final bool isPut = options.method == 'PUT';
      currentBody = _body(
        paused: isPut,
        pausedBy: isPut
            ? <String, Object?>{'user_id': 'u-joel', 'display_name': 'joel'}
            : null,
      );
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
        theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        home: const AdminScreen(section: 'queue'),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

final Finder _note = find.byKey(const ValueKey<String>('paused-note'));

void main() {
  for (final MeloraShell shell in <MeloraShell>[
    MeloraShell.mobile,
    MeloraShell.desktop,
  ]) {
    group('cola en pausa en ${shell.name}', () {
      testWidgets('con autor: nota y «paused by joel at HH:mm»', (
        tester,
      ) async {
        await _pump(
          tester,
          shell,
          _body(
            paused: true,
            pausedBy: <String, Object?>{
              'user_id': 'u-joel',
              'display_name': 'joel',
            },
          ),
        );

        expect(_note, findsOneWidget);
        expect(
          find.textContaining(
            AppStrings.adminQueuePausedNoteTitle,
            findRichText: true,
          ),
          findsOneWidget,
        );
        expect(
          find.text(
            'Affects every account · paused by joel at ${_localTime()}',
          ),
          findsOneWidget,
        );
      });

      testWidgets('cuenta borrada: «paused by a deleted account at …»', (
        tester,
      ) async {
        await _pump(
          tester,
          shell,
          _body(paused: true, pausedBy: <String, Object?>{'deleted': true}),
        );

        expect(
          find.text(
            'Affects every account · paused by a deleted account at '
            '${_localTime()}',
          ),
          findsOneWidget,
        );
      });

      testWidgets('sin autor: «paused at …»', (tester) async {
        await _pump(tester, shell, _body(paused: true));

        expect(_note, findsOneWidget);
        expect(
          find.text('Affects every account · paused at ${_localTime()}'),
          findsOneWidget,
        );
      });

      // `_localTime()` coincide con la hora UTC si la zona del equipo es UTC y
      // entonces no distingue local de UTC; esta prueba solo vale con desfase.
      testWidgets(
        'la hora es la local, no la UTC del servidor',
        (tester) async {
          await _pump(tester, shell, _body(paused: true));

          expect(find.textContaining('paused at 14:20'), findsNothing);
          expect(find.textContaining('paused at ${_localTime()}'), findsOne);
        },
        skip: DateTime.parse(_pausedAtUtc).toLocal().hour == 14 &&
            DateTime.parse(_pausedAtUtc).toLocal().minute == 20,
      );

      testWidgets('sin pausa no hay nota ni autor', (tester) async {
        await _pump(tester, shell, _body(paused: false));

        expect(_note, findsNothing);
        expect(find.text(AppStrings.adminPauseQueueSub), findsOneWidget);
      });

      testWidgets('optimista: tras confirmar y antes de la respuesta ya hay '
          'nota, con el subtítulo sin autor', (tester) async {
        final Completer<ResponseBody> response = Completer<ResponseBody>();
        await _pump(
          tester,
          shell,
          _body(paused: false),
          onPause: (_) => response.future,
        );
        expect(_note, findsNothing);

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey<String>('pause-queue-confirm')),
        );
        await tester.pump();

        expect(response.isCompleted, isFalse);
        expect(_note, findsOneWidget);
        expect(find.text(AppStrings.adminPauseQueueSub), findsOneWidget);

        response.complete(
          queueJson(<String, Object?>{
            'paused': true,
            'paused_at': _pausedAtUtc,
            'paused_by': <String, Object?>{
              'user_id': 'u-joel',
              'display_name': 'joel',
            },
          }),
        );
        await tester.pumpAndSettle();
        expect(
          find.text(
            'Affects every account · paused by joel at ${_localTime()}',
          ),
          findsOneWidget,
        );
      });
    });
  }
}
