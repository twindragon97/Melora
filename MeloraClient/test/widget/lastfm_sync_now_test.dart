// M22b C3 (`m22b-loved-sync.md` §4.2 y §5): el botón «Sync now» de la fila de
// loved de la tarjeta de Last.fm, en móvil y en escritorio.

import 'dart:async';
import 'dart:ui' show Tristate;

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsFlags;
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/lastfm_status_response.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/lastfm/lastfm_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_lastfm_repository.dart';
import '../support/fake_signed_in_session.dart';

Map<String, dynamic> _loved({
  String state = 'up_to_date',
  String? pausedReason,
  DateTime? availableAt,
}) => <String, dynamic>{
  'state': state,
  'paused_reason': pausedReason,
  'total': 61,
  'added': 61,
  'pending': 0,
  'needs_pick': 0,
  'not_found': 0,
  'failed': 0,
  'last_synced_at': null,
  'sync_now_available_at': availableAt?.toUtc().toIso8601String(),
};

Map<String, dynamic> _body(
  Map<String, dynamic> loved, {
  String link = 'linked',
}) => <String, dynamic>{
  'state': link,
  'username': 'joel_rocks',
  'linked_at': '2026-10-30T10:00:00Z',
  'pending': null,
  'last_failure': null,
  'instance': <String, dynamic>{
    'state': 'configured',
    'missing_settings': null,
  },
  'manage_apps_url': 'https://www.last.fm/settings/applications',
  'scrobbling': <String, dynamic>{
    'unconfirmed': 0,
    'discarded': 0,
    'undelivered': 0,
  },
  'loved_sync': loved,
};

LastFmResult<LastFmStatus> _ok(Map<String, dynamic> body) =>
    LastFmSuccess<LastFmStatus>(parseLastFmStatus(body));

class _Harness {
  _Harness(this.tester, this.shell);

  final WidgetTester tester;
  final MeloraShell shell;
  final FakeLastFmRepository repository = FakeLastFmRepository();
  final List<String> announcements = <String>[];
  final String syncNow = AppStrings.lastFmLovedSyncNow;

  Future<void> pump(
    Map<String, dynamic> loved, {
    String link = 'linked',
  }) async {
    FakeSignedInSession.userId = 'user-a';
    repository.onStatus = () async => _ok(_body(loved, link: link));
    final bool isDesktop = shell == MeloraShell.desktop;
    tester.view.physicalSize = isDesktop
        ? const Size(1400, 900)
        : const Size(412, 915);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    tester.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<dynamic>(
      SystemChannels.accessibility,
      (dynamic message) async {
        if (message is Map && message['type'] == 'announce') {
          announcements.add(
            (message['data'] as Map<dynamic, dynamic>)['message'] as String,
          );
        }
      },
    );
    addTearDown(
      () => tester.binding.defaultBinaryMessenger
          .setMockDecodedMessageHandler<dynamic>(
            SystemChannels.accessibility,
            null,
          ),
    );
    final GoRouter router = GoRouter(
      routes: <RouteBase>[
        GoRoute(
          path: '/',
          builder: (_, _) => const Scaffold(body: LastFmScreen()),
        ),
      ],
    );
    addTearDown(router.dispose);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(shell),
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          lastFmRepositoryProvider.overrideWithValue(repository),
          systemBrowserLauncherProvider.overrideWithValue((Uri url) async {
            return true;
          }),
        ],
        child: MaterialApp.router(
          routerConfig: router,
          theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
  }

  /// El botón es un `GestureDetector` con la etiqueta como texto: habilitado si
  /// su `onTap` no es nulo.
  bool isEnabled(String label) {
    final GestureDetector detector = tester.widget<GestureDetector>(
      find.ancestor(
        of: find.text(label),
        matching: find.byType(GestureDetector),
      ),
    );
    return detector.onTap != null;
  }

  Future<void> tapButton(String label) async {
    await tester.ensureVisible(find.text(label));
    await tester.tap(find.text(label));
  }

  Future<void> settle() async {
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
  }

  Future<void> refreshWith(Map<String, dynamic> loved) async {
    repository.onStatus = () async => _ok(_body(loved));
    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(LastFmScreen)),
    );
    await container.read(lastFmControllerProvider.notifier).refresh();
    await settle();
  }
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('«Sync now» en ${shell.name}', () {
      testWidgets(
        'pulsar: «Syncing…» deshabilitado al instante, sin respuesta',
        (WidgetTester tester) async {
          final _Harness h = _Harness(tester, shell);
          final Completer<LastFmResult<LastFmStatus>> pending =
              Completer<LastFmResult<LastFmStatus>>();
          h.repository.onSyncLovedNow = () => pending.future;
          await h.pump(_loved());
          expect(h.isEnabled(h.syncNow), isTrue);

          await h.tapButton(h.syncNow);
          await tester
              .pump(); // un solo fotograma: el servidor no ha contestado

          expect(h.repository.calls, contains('syncLovedNow'));
          expect(find.text(h.syncNow), findsNothing);
          expect(find.text('Syncing…'), findsWidgets);
          expect(h.isEnabled('Syncing…'), isFalse);

          // Una segunda pulsación no lanza otra llamada.
          await tester.tap(find.text('Syncing…').last, warnIfMissed: false);
          await tester.pump();
          expect(
            h.repository.calls.where((String c) => c == 'syncLovedNow'),
            hasLength(1),
          );
        },
      );

      testWidgets(
        '202: aplica el estado devuelto y espera a que deje syncing',
        (WidgetTester tester) async {
          final _Harness h = _Harness(tester, shell);
          h.repository.onSyncLovedNow = () async =>
              _ok(_body(_loved(state: 'syncing')));
          await h.pump(_loved());

          await h.tapButton(h.syncNow);
          await h.settle();

          expect(h.isEnabled('Syncing…'), isFalse);
          expect(find.text(h.syncNow), findsNothing);
          expect(find.byIcon(Icons.error_outline_rounded), findsNothing);

          await h.refreshWith(_loved());

          expect(find.text(h.syncNow), findsOneWidget);
          expect(h.isEnabled(h.syncNow), isTrue);
        },
      );

      testWidgets('429: deshabilitado con «Available in N min», persistente', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        h.repository.onSyncLovedNow = () async =>
            const LastFmFailure<LastFmStatus>(
              LastFmErrorCode.rateLimited,
              retryAfter: Duration(minutes: 5),
            );
        await h.pump(_loved());

        await h.tapButton(h.syncNow);
        await h.settle();
        await tester.pump(const Duration(seconds: 20));

        expect(find.text('Available in 5 min'), findsOneWidget);
        expect(h.isEnabled('Available in 5 min'), isFalse);
        expect(find.text(h.syncNow), findsNothing);
        expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
        expect(h.announcements, contains('Available in 5 min'));
      });

      testWidgets('429 sin Retry-After: usa el límite de 5 min', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        h.repository.onSyncLovedNow = () async =>
            const LastFmFailure<LastFmStatus>(LastFmErrorCode.rateLimited);
        await h.pump(_loved());

        await h.tapButton(h.syncNow);
        await h.settle();

        expect(find.text('Available in 5 min'), findsOneWidget);
      });

      testWidgets('429: al vencer el plazo el botón vuelve a habilitarse', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        h.repository.onSyncLovedNow = () async =>
            const LastFmFailure<LastFmStatus>(
              LastFmErrorCode.rateLimited,
              retryAfter: Duration(milliseconds: 1500),
            );
        await h.pump(_loved());

        await h.tapButton(h.syncNow);
        await h.settle();
        expect(find.text('Available in 1 min'), findsOneWidget);

        await tester.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 1600)),
        );
        await tester.pump(const Duration(minutes: 1));

        expect(find.text(h.syncNow), findsOneWidget);
        expect(h.isEnabled(h.syncNow), isTrue);
      });

      testWidgets('error de red: habilitado de nuevo y con marca persistente', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        h.repository.onSyncLovedNow = () async =>
            const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);
        await h.pump(_loved());

        await h.tapButton(h.syncNow);
        await h.settle();
        await tester.pump(const Duration(seconds: 20));

        expect(h.isEnabled(h.syncNow), isTrue);
        expect(find.text(AppStrings.lastFmLovedSyncFailed), findsOneWidget);
        expect(find.byIcon(Icons.error_outline_rounded), findsOneWidget);
        expect(h.announcements, contains(AppStrings.lastFmLovedSyncFailed));

        // Un segundo intento limpia la marca al instante (R1).
        final Completer<LastFmResult<LastFmStatus>> pending =
            Completer<LastFmResult<LastFmStatus>>();
        h.repository.onSyncLovedNow = () => pending.future;
        await h.tapButton(h.syncNow);
        await tester.pump();
        expect(find.text(AppStrings.lastFmLovedSyncFailed), findsNothing);
      });

      testWidgets('R107: acción descartada por el cerrojo: marca de error', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved());
        // Otra acción del controlador (reintento de scrobbles, que no termina)
        // tiene el cerrojo: «Sync now» vuelve `discarded`.
        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(LastFmScreen)),
        );
        unawaited(
          container.read(lastFmControllerProvider.notifier).retryScrobbles(),
        );
        await tester.pump();

        await h.tapButton(h.syncNow);
        await h.settle();

        expect(h.repository.calls, isNot(contains('syncLovedNow')));
        expect(h.isEnabled(h.syncNow), isTrue);
        expect(find.text(AppStrings.lastFmLovedSyncFailed), findsOneWidget);
        expect(h.announcements, contains(AppStrings.lastFmLovedSyncFailed));
      });

      testWidgets('R110/R115: una excepción inesperada no deja «Syncing…» y '
          'se reporta', (WidgetTester tester) async {
        final _Harness h = _Harness(tester, shell);
        h.repository.onSyncLovedNow = () async => throw StateError('boom');
        await h.pump(_loved());
        final void Function(FlutterErrorDetails)? previous =
            FlutterError.onError;
        final List<FlutterErrorDetails> reported = <FlutterErrorDetails>[];
        FlutterError.onError = reported.add;
        addTearDown(() => FlutterError.onError = previous);

        await h.tapButton(h.syncNow);
        await h.settle();
        FlutterError.onError = previous;

        expect(reported, hasLength(1));
        expect(reported.single.exception, isA<StateError>());
        expect(reported.single.library, 'lastfm_screen');
        expect(find.text('Syncing…'), findsNothing);
        expect(h.isEnabled(h.syncNow), isTrue);
        expect(find.text(AppStrings.lastFmLovedSyncFailed), findsOneWidget);
      });

      testWidgets('R108: la marca de error se borra al cambiar el estado', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        h.repository.onSyncLovedNow = () async =>
            const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);
        await h.pump(_loved());
        await h.tapButton(h.syncNow);
        await h.settle();
        expect(find.text(AppStrings.lastFmLovedSyncFailed), findsOneWidget);

        // Misma lectura: la marca sigue.
        await h.refreshWith(_loved());
        expect(find.text(AppStrings.lastFmLovedSyncFailed), findsOneWidget);

        // El estado cambia: ya no es verdad.
        await h.refreshWith(_loved(state: 'syncing'));
        expect(find.text(AppStrings.lastFmLovedSyncFailed), findsNothing);
      });

      testWidgets('R105: un plazo del servidor lejano se acota a 5 min', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(
          _loved(availableAt: DateTime.now().add(const Duration(hours: 5))),
        );

        expect(find.text('Available in 5 min'), findsOneWidget);
        expect(h.isEnabled('Available in 5 min'), isFalse);
      });

      testWidgets('sync_now_available_at futuro al abrir: deshabilitado', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(
          _loved(availableAt: DateTime.now().add(const Duration(minutes: 3))),
        );

        expect(find.text('Available in 3 min'), findsOneWidget);
        expect(h.isEnabled('Available in 3 min'), isFalse);
        expect(find.text(h.syncNow), findsNothing);
        expect(h.repository.calls, isNot(contains('syncLovedNow')));
      });

      testWidgets('sync_now_available_at pasado: habilitado', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(
          _loved(
            availableAt: DateTime.now().subtract(const Duration(minutes: 1)),
          ),
        );

        expect(h.isEnabled(h.syncNow), isTrue);
      });

      testWidgets('paused con vínculo linked: se ofrece (es reintentar)', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(
          _loved(state: 'paused', pausedReason: 'lastfm_unreachable'),
        );

        expect(h.isEnabled(h.syncNow), isTrue);
      });

      testWidgets('auth_error: no se ofrece', (WidgetTester tester) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved(), link: 'auth_error');

        expect(find.text(h.syncNow), findsNothing);
      });

      testWidgets('importing: no se ofrece', (WidgetTester tester) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved(state: 'importing'));

        expect(find.text(h.syncNow), findsNothing);
      });

      testWidgets(
        '409 lastfm_auth_error: sin marca de error, la tarjeta cambia',
        (WidgetTester tester) async {
          final _Harness h = _Harness(tester, shell);
          h.repository.onSyncLovedNow = () async {
            h.repository.onStatus = () async =>
                _ok(_body(_loved(), link: 'auth_error'));
            return const LastFmFailure<LastFmStatus>(LastFmErrorCode.authError);
          };
          await h.pump(_loved());

          await h.tapButton(h.syncNow);
          await h.settle();

          expect(find.text(AppStrings.lastFmLovedSyncFailed), findsNothing);
          expect(find.text(h.syncNow), findsNothing);
        },
      );

      testWidgets('accesibilidad: etiqueta y estado habilitado del botón', (
        WidgetTester tester,
      ) async {
        final SemanticsHandle handle = tester.ensureSemantics();
        final _Harness h = _Harness(tester, shell);
        final Completer<LastFmResult<LastFmStatus>> pending =
            Completer<LastFmResult<LastFmStatus>>();
        h.repository.onSyncLovedNow = () => pending.future;
        await h.pump(_loved());

        SemanticsFlags flagsOf(String label) => tester
            .getSemantics(find.bySemanticsLabel(label).last)
            .getSemanticsData()
            .flagsCollection;
        final SemanticsFlags idle = flagsOf(h.syncNow);
        expect(idle.isButton, isTrue);
        expect(idle.isEnabled, Tristate.isTrue);

        await h.tapButton(h.syncNow);
        await tester.pump();

        final SemanticsFlags busy = flagsOf('Syncing…');
        expect(busy.isButton, isTrue);
        expect(busy.isEnabled, Tristate.isFalse);
        handle.dispose();
      });
    });
  }
}
