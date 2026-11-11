// M24c-6 C6d: fila «Retry failed jobs» -> confirmación -> repositorio, con el
// 409 que reabre la confirmación y los errores persistentes. Móvil y escritorio.
// Los cuerpos tienen la forma que emite el servidor.
library;

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

/// Servidor falso con estado: la cola que lee la pantalla refleja lo que
/// hizo el `POST`.
class _Server {
  int failed = 9;
  int retryable = 7;
  int queued = 4;
  Completer<ResponseBody>? hold;
  Completer<ResponseBody>? holdQueue;
  ResponseBody Function(RequestOptions options)? onRetry;
}

Future<QueueAdapter> _pump(
  WidgetTester tester,
  MeloraShell shell,
  _Server server,
) async {
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 2000)
      : const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final QueueAdapter adapter = QueueAdapter((RequestOptions options) {
    if (options.uri.path.endsWith('/failed-jobs/retry')) {
      final Completer<ResponseBody>? held = server.hold;
      return held != null ? held.future : server.onRetry!(options);
    }
    final Completer<ResponseBody>? heldQueue = server.holdQueue;
    if (heldQueue != null) {
      return heldQueue.future;
    }
    return queueJson(
      queueBody(
        failed: server.failed,
        retryable: server.retryable,
        queued: server.queued,
      ),
    );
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
  return adapter;
}

List<RequestOptions> _posts(QueueAdapter adapter) => adapter.requests
    .where((RequestOptions r) => r.uri.path.endsWith('/failed-jobs/retry'))
    .toList();

final Finder _confirm = find.byKey(
  const ValueKey<String>('retry-failed-confirm'),
);

Future<void> _openConfirmation(WidgetTester tester) async {
  await tester.tap(find.text(AppStrings.adminRetryFailedJobs));
  await tester.pumpAndSettle();
}

/// La sesión sigue, pero pierde el permiso de gestionar la cola.
void _revokeManage(WidgetTester tester) {
  final ProviderContainer container = ProviderScope.containerOf(
    tester.element(find.byType(AdminScreen)),
  );
  (container.read(sessionControllerProvider.notifier) as QueueSession)
      .replaceState(
        container
            .read(sessionControllerProvider)
            .copyWith(
              permissions: const <Permission>{Permission.downloadsQueueRead},
            ),
      );
}

ResponseBody _countChanged(int current) => queueJson(<String, Object?>{
  'code': 'downloads.retry_count_changed',
  'retryable_failed': current,
}, 409);

/// Recoge lo que la pantalla anuncia a los lectores de pantalla.
List<String> _captureAnnouncements(WidgetTester tester) {
  final List<String> announcements = <String>[];
  tester.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<dynamic>(
    SystemChannels.accessibility,
    (dynamic message) async {
      final Map<Object?, Object?> map = message as Map<Object?, Object?>;
      if (map['type'] == 'announce') {
        final Map<Object?, Object?> data =
            map['data']! as Map<Object?, Object?>;
        announcements.add(data['message']! as String);
      }
      return null;
    },
  );
  addTearDown(
    () => tester.binding.defaultBinaryMessenger
        .setMockDecodedMessageHandler<dynamic>(
          SystemChannels.accessibility,
          null,
        ),
  );
  return announcements;
}

void main() {
  for (final MeloraShell shell in <MeloraShell>[
    MeloraShell.mobile,
    MeloraShell.desktop,
  ]) {
    group('reintento masivo en ${shell.name}', () {
      testWidgets(
        'Applied: un POST con expected=N, cierra y la cola se actualiza',
        (WidgetTester tester) async {
          final _Server server = _Server();
          server.onRetry = (RequestOptions options) {
            server
              ..failed = 2
              ..retryable = 0
              ..queued = 11;
            return queueJson(<String, Object?>{
              'retried_jobs': 7,
              'requesters': 2,
            });
          };
          final QueueAdapter adapter = await _pump(tester, shell, server);

          await _openConfirmation(tester);
          expect(
            find.text(AppStrings.adminRetryConfirmTitle(7)),
            findsOneWidget,
          );
          expect(
            find.text(AppStrings.adminRetryConfirmPermanent(2)),
            findsOneWidget,
          );
          await tester.tap(_confirm);
          await tester.pumpAndSettle();

          expect(_posts(adapter), hasLength(1));
          expect(_posts(adapter).single.data, <String, Object>{'expected': 7});
          expect(_confirm, findsNothing);
          expect(find.text(AppStrings.adminNothingToRetry), findsOneWidget);
          expect(
            find.byKey(const ValueKey<String>('retry-error')),
            findsNothing,
          );
        },
      );

      testWidgets('CountChanged(5): reabre la confirmación con 5 y M releído', (
        WidgetTester tester,
      ) async {
        final _Server server = _Server();
        server.onRetry = (RequestOptions options) {
          server
            ..failed = 8
            ..retryable = 5;
          return _countChanged(5);
        };
        final QueueAdapter adapter = await _pump(tester, shell, server);

        await _openConfirmation(tester);
        await tester.tap(_confirm);
        await tester.pumpAndSettle();

        expect(_posts(adapter), hasLength(1));
        expect(find.text(AppStrings.adminRetryConfirmTitle(5)), findsOneWidget);
        expect(
          find.text(AppStrings.adminRetryConfirmPermanent(3)),
          findsOneWidget,
        );
        expect(
          find.text(AppStrings.adminRetryConfirmAction(5)),
          findsOneWidget,
        );
        // La hoja reabierta dice que la cifra cambió y lo anuncia (liveRegion).
        final Finder changedLine = find.byKey(
          const ValueKey<String>('retry-failed-count-changed'),
        );
        expect(changedLine, findsOneWidget);
        expect(
          find.text('The number of failed downloads changed.'),
          findsOneWidget,
        );
        final SemanticsHandle semantics = tester.ensureSemantics();
        expect(
          tester.getSemantics(changedLine),
          matchesSemantics(
            label: AppStrings.adminRetryCountChanged,
            isLiveRegion: true,
          ),
        );
        semantics.dispose();

        // Confirmar de nuevo manda la cifra nueva.
        server.onRetry = (RequestOptions options) =>
            queueJson(<String, Object?>{'retried_jobs': 5, 'requesters': 1});
        await tester.tap(_confirm);
        await tester.pumpAndSettle();
        expect(_posts(adapter), hasLength(2));
        expect(_posts(adapter).last.data, <String, Object>{'expected': 5});
        expect(_confirm, findsNothing);
      });

      testWidgets('CountChanged(0): no reabre', (WidgetTester tester) async {
        final _Server server = _Server();
        server.onRetry = (RequestOptions options) {
          server
            ..failed = 9
            ..retryable = 0;
          return _countChanged(0);
        };
        final QueueAdapter adapter = await _pump(tester, shell, server);

        final List<String> announcements = _captureAnnouncements(tester);

        await _openConfirmation(tester);
        await tester.tap(_confirm);
        await tester.pumpAndSettle();

        expect(_posts(adapter), hasLength(1));
        expect(_confirm, findsNothing);
        expect(find.text(AppStrings.adminNothingToRetry), findsOneWidget);
        // El aviso persistente dice que no se aplicó nada.
        final Finder banner = find.byKey(const ValueKey<String>('retry-error'));
        expect(
          find.descendant(
            of: banner,
            matching: find.text(
              "The failed downloads changed. There's nothing left to retry.",
            ),
          ),
          findsOneWidget,
        );
        expect(announcements, <String>[AppStrings.adminRetryNothingLeft]);
      });

      testWidgets('nothingLeft deja de mostrarse cuando llegan reintentables '
          'en directo', (WidgetTester tester) async {
        final _Server server = _Server();
        server.onRetry = (RequestOptions options) {
          server
            ..failed = 9
            ..retryable = 0;
          return _countChanged(0);
        };
        await _pump(tester, shell, server);

        await _openConfirmation(tester);
        await tester.tap(_confirm);
        await tester.pumpAndSettle();
        final Finder banner = find.byKey(const ValueKey<String>('retry-error'));
        expect(banner, findsOneWidget);

        QueueChannelController.controller.add(
          AdminDownloadsQueueChangedEvent(
            AdminDownloadsQueue.fromJson(
              queueBody(failed: 3, retryable: 3, queued: 4)
                ..['generated_at'] = '2099-01-01T00:00:00.000000+00:00',
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(banner, findsNothing);
        expect(find.text(AppStrings.adminRetryableCount(3)), findsOneWidget);
      });

      testWidgets('apertura normal: la línea de cifra cambiada no aparece', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, _Server());

        await _openConfirmation(tester);

        expect(_confirm, findsOneWidget);
        expect(find.text(AppStrings.adminRetryCountChanged), findsNothing);
      });

      testWidgets('Unavailable: cierra y deja el error persistente', (
        WidgetTester tester,
      ) async {
        final _Server server = _Server()
          ..onRetry = (RequestOptions options) =>
              queueJson(<String, Object?>{'code': 'unavailable'}, 503);
        await _pump(tester, shell, server);

        await _openConfirmation(tester);
        await tester.tap(_confirm);
        await tester.pumpAndSettle();

        expect(_confirm, findsNothing);
        final Finder banner = find.byKey(const ValueKey<String>('retry-error'));
        expect(banner, findsOneWidget);
        expect(
          find.descendant(
            of: banner,
            matching: find.text(AppStrings.adminQueueUnavailable),
          ),
          findsOneWidget,
        );
        // La fila sigue disponible para reintentar.
        expect(find.text(AppStrings.adminRetryableCount(7)), findsOneWidget);
      });

      testWidgets('doble toque en «Retry N»: un solo POST', (
        WidgetTester tester,
      ) async {
        final _Server server = _Server()..hold = Completer<ResponseBody>();
        final QueueAdapter adapter = await _pump(tester, shell, server);

        await _openConfirmation(tester);
        await tester.tap(_confirm);
        await tester.pump();
        await tester.tap(_confirm, warnIfMissed: false);
        await tester.pump(const Duration(milliseconds: 50));
        expect(find.text(AppStrings.adminRetryInFlight), findsWidgets);
        expect(_posts(adapter), hasLength(1));

        server.hold!.complete(
          queueJson(<String, Object?>{'retried_jobs': 7, 'requesters': 1}),
        );
        await tester.pumpAndSettle();
        expect(_posts(adapter), hasLength(1));
        expect(_confirm, findsNothing);
      });

      testWidgets(
        'sesión cambiada con la hoja abierta: «Retry N» no hace POST',
        (WidgetTester tester) async {
          final _Server server = _Server()
            ..onRetry = (RequestOptions options) => queueJson(<String, Object?>{
              'retried_jobs': 7,
              'requesters': 1,
            });
          final QueueAdapter adapter = await _pump(tester, shell, server);

          await _openConfirmation(tester);
          _revokeManage(tester);
          await tester.pump();
          await tester.tap(_confirm);
          await tester.pumpAndSettle();

          expect(_posts(adapter), isEmpty);
        },
      );

      testWidgets('409 y sesión cambiada durante la relectura: no reabre', (
        WidgetTester tester,
      ) async {
        final _Server server = _Server();
        server.onRetry = (RequestOptions options) {
          server.holdQueue = Completer<ResponseBody>();
          return _countChanged(5);
        };
        final QueueAdapter adapter = await _pump(tester, shell, server);

        await _openConfirmation(tester);
        await tester.tap(_confirm);
        await tester.pump(const Duration(milliseconds: 50));
        await tester.pump(const Duration(milliseconds: 50));
        expect(_posts(adapter), hasLength(1));

        _revokeManage(tester);
        server.holdQueue!.complete(
          queueJson(queueBody(failed: 8, retryable: 5, queued: 4)),
        );
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.adminRetryConfirmTitle(5)), findsNothing);
        expect(_confirm, findsNothing);
        expect(_posts(adapter), hasLength(1));
      });

      testWidgets('arrastrar con el POST en vuelo no cierra la hoja y el 409 '
          'reabre', (WidgetTester tester) async {
        final _Server server = _Server()..hold = Completer<ResponseBody>();
        final QueueAdapter adapter = await _pump(tester, shell, server);

        await _openConfirmation(tester);
        await tester.tap(_confirm);
        await tester.pump(const Duration(milliseconds: 50));
        await tester.drag(
          find.text(AppStrings.adminRetryConfirmTitle(7)),
          const Offset(0, 600),
          warnIfMissed: false,
        );
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.text(AppStrings.adminRetryConfirmTitle(7)), findsOneWidget);
        if (shell == MeloraShell.mobile) {
          expect(
            tester.widget<BottomSheet>(find.byType(BottomSheet)).enableDrag,
            isFalse,
          );
        }

        server.hold!.complete(_countChanged(5));
        await tester.pumpAndSettle();
        expect(_posts(adapter), hasLength(1));
        expect(find.text(AppStrings.adminRetryConfirmTitle(5)), findsOneWidget);
      });

      testWidgets('título en singular con N == 1 y plural con N != 1', (
        WidgetTester tester,
      ) async {
        final _Server server = _Server()
          ..failed = 1
          ..retryable = 1;
        await _pump(tester, shell, server);

        await _openConfirmation(tester);
        expect(find.text('Retry 1 failed download?'), findsOneWidget);
        expect(find.text('Retry 1'), findsOneWidget);
        expect(
          AppStrings.adminRetryConfirmTitle(7),
          'Retry 7 failed downloads?',
        );
      });
    });
  }
}
