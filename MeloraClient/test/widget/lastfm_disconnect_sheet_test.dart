// W-3 (M22 C5, `m22-scrobbling.md` §9.4): la hoja de desvincular avisa de las
// escuchas que se perderán. Móvil y escritorio, contra un repositorio falso y
// con las formas literales de §2.1 por `parseLastFmStatus` (sin Dio real).

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/lastfm_status_response.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/lastfm/lastfm_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/lastfm_recent_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_lastfm_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/search_screen_fixtures.dart';

/// Cuerpo de `GET /lastfm` (§2.1). Con `undelivered: null` el servidor no
/// manda `scrobbling` (`null`).
Map<String, dynamic> _statusBody({int? undelivered}) => <String, dynamic>{
  'state': 'linked',
  'username': 'joel_rocks',
  'linked_at': '2026-10-30T10:00:00Z',
  'pending': null,
  'last_failure': null,
  'instance': <String, dynamic>{
    'state': 'configured',
    'missing_settings': null,
  },
  'manage_apps_url': 'https://www.last.fm/settings/applications',
  'scrobbling': undelivered == null
      ? null
      : <String, dynamic>{
          'unconfirmed': 0,
          'discarded': 0,
          'undelivered': undelivered,
        },
};

LastFmResult<LastFmStatus> _status({int? undelivered}) =>
    LastFmSuccess<LastFmStatus>(
      parseLastFmStatus(_statusBody(undelivered: undelivered)),
    );

LastFmResult<List<RecentScrobbleResponse>> _recent(int count) =>
    LastFmSuccess<List<RecentScrobbleResponse>>(
      parseRecentScrobbles(<String, dynamic>{
        'items': <dynamic>[
          for (int i = 0; i < count; i++)
            <String, dynamic>{
              'listen_id': 'l-$i',
              'played_at': '2026-10-30T09:5$i:12Z',
              'row': <String, dynamic>{
                ...localTrackRowFixture(),
                'item_id': 'l-$i',
                'position': i + 1,
              },
            },
        ],
      }),
    );

const String _lost = 'not yet confirmed by Last.fm will be discarded.';

Future<void> _pump(
  WidgetTester tester,
  MeloraShell shell,
  FakeLastFmRepository repository,
) async {
  FakeSignedInSession.userId = 'user-a';
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 1600)
      : const Size(412, 1600);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        lastFmRepositoryProvider.overrideWithValue(repository),
        systemBrowserLauncherProvider.overrideWithValue(
          (Uri url) async => true,
        ),
      ],
      child: MaterialApp(
        theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        home: const Scaffold(body: LastFmScreen()),
      ),
    ),
  );
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
}

Future<void> _tapDisconnect(WidgetTester tester) async {
  await tester.tap(find.text(AppStrings.lastFmDisconnect).last);
  await tester.pump();
}

Future<void> _settle(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('hoja de desvincular en ${shell.name}', () {
      testWidgets('con 5 sin confirmar: D-66 intacto y la frase en plural', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onStatus = () async => _status(undelivered: 5);
        await _pump(tester, shell, repository);

        await _tapDisconnect(tester);
        await _settle(tester);

        expect(find.text(AppStrings.lastFmDisconnectConfirmTitle), findsOne);
        expect(
          find.text(
            'Melora will delete its copy of your Last.fm access. To revoke '
            "Melora's access on Last.fm too, manage your apps there. "
            '5 scrobbles $_lost',
          ),
          findsOneWidget,
        );
      });

      testWidgets('con 1 sin confirmar, singular', (WidgetTester tester) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onStatus = () async => _status(undelivered: 1);
        await _pump(tester, shell, repository);

        await _tapDisconnect(tester);
        await _settle(tester);

        expect(find.textContaining('there. 1 scrobble $_lost'), findsOne);
      });

      testWidgets('con 0 la hoja es la de D-66, sin frase', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onStatus = () async => _status(undelivered: 0);
        await _pump(tester, shell, repository);

        await _tapDisconnect(tester);
        await _settle(tester);

        expect(find.text(AppStrings.lastFmDisconnectConfirmBody), findsOne);
        expect(find.textContaining('not yet confirmed'), findsNothing);
      });

      testWidgets('relee el estado al pulsar y usa el valor nuevo', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onStatus = () async => _status(undelivered: 2);
        await _pump(tester, shell, repository);
        final int readsBefore = repository.calls
            .where((String c) => c == 'status')
            .length;

        repository.onStatus = () async => _status(undelivered: 7);
        await _tapDisconnect(tester);
        await _settle(tester);

        expect(
          repository.calls.where((String c) => c == 'status').length,
          readsBefore + 1,
        );
        expect(find.textContaining('7 scrobbles $_lost'), findsOneWidget);
      });

      testWidgets('lectura caída: último valor conocido', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onStatus = () async => _status(undelivered: 5);
        await _pump(tester, shell, repository);

        repository.onStatus = () async =>
            const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);
        await _tapDisconnect(tester);
        await _settle(tester);

        expect(find.text(AppStrings.lastFmDisconnectConfirmTitle), findsOne);
        expect(find.textContaining('5 scrobbles $_lost'), findsOneWidget);
      });

      testWidgets('lectura caída y sin valor previo: frase genérica', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onStatus = () async => _status();
        await _pump(tester, shell, repository);

        repository.onStatus = () async =>
            const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);
        await _tapDisconnect(tester);
        await _settle(tester);

        expect(find.textContaining('there. Any scrobbles $_lost'), findsOne);
      });

      testWidgets(
        'lectura correcta sin scrobbling (servidor antiguo): sin frase',
        (WidgetTester tester) async {
          final FakeLastFmRepository repository = FakeLastFmRepository()
            ..onStatus = () async => _status();
          await _pump(tester, shell, repository);

          await _tapDisconnect(tester);
          await _settle(tester);

          expect(find.text(AppStrings.lastFmDisconnectConfirmBody), findsOne);
          expect(find.textContaining('Any scrobbles'), findsNothing);
        },
      );

      testWidgets('el control está ocupado en 100 ms y la hoja espera', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onStatus = () async => _status(undelivered: 5);
        await _pump(tester, shell, repository);

        repository.onStatus = () =>
            Completer<LastFmResult<LastFmStatus>>().future;
        await _tapDisconnect(tester);
        await tester.pump(const Duration(milliseconds: 100));

        expect(find.text(AppStrings.lastFmChecking), findsOneWidget);
        expect(find.text(AppStrings.lastFmDisconnect), findsNothing);
        expect(
          find.text(AppStrings.lastFmDisconnectConfirmTitle),
          findsNothing,
        );
        // Una espera no es la acción hecha: no dice «Disconnecting…».
        expect(find.text(AppStrings.lastFmDisconnecting), findsNothing);

        // Deja correr el tope para no dejar su temporizador vivo.
        await tester.pump(const Duration(seconds: 2));
        await _settle(tester);
      });

      testWidgets('si la lectura agota los 2 s, abre con el último valor', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onStatus = () async => _status(undelivered: 4);
        await _pump(tester, shell, repository);

        repository.onStatus = () =>
            Completer<LastFmResult<LastFmStatus>>().future;
        await _tapDisconnect(tester);
        await tester.pump(const Duration(milliseconds: 1900));
        expect(
          find.text(AppStrings.lastFmDisconnectConfirmTitle),
          findsNothing,
        );
        expect(find.text(AppStrings.lastFmChecking), findsOneWidget);

        await tester.pump(const Duration(milliseconds: 200));
        await _settle(tester);

        expect(find.text(AppStrings.lastFmDisconnectConfirmTitle), findsOne);
        expect(find.textContaining('4 scrobbles $_lost'), findsOneWidget);
        expect(find.text(AppStrings.lastFmChecking), findsNothing);
      });

      testWidgets(
        'si otra lectura supera a la de «Checking», sale con la nueva',
        (WidgetTester tester) async {
          final FakeLastFmRepository repository = FakeLastFmRepository()
            ..onStatus = () async => _status(undelivered: 4);
          await _pump(tester, shell, repository);
          final ProviderContainer container = ProviderScope.containerOf(
            tester.element(find.byType(LastFmScreen)),
          );

          final List<Completer<LastFmResult<LastFmStatus>>> replies =
              <Completer<LastFmResult<LastFmStatus>>>[];
          repository.onStatus = () {
            final Completer<LastFmResult<LastFmStatus>> reply =
                Completer<LastFmResult<LastFmStatus>>();
            replies.add(reply);
            return reply.future;
          };
          await _tapDisconnect(tester);
          await tester.pump(const Duration(milliseconds: 100));
          unawaited(
            container.read(lastFmControllerProvider.notifier).refresh(),
          );
          await tester.pump();
          expect(replies, hasLength(2));

          // La del toque responde primero, superada: la hoja debe esperar a la nueva.
          replies[0].complete(_status(undelivered: 2));
          await tester.pump(const Duration(milliseconds: 100));
          expect(
            find.text(AppStrings.lastFmDisconnectConfirmTitle),
            findsNothing,
          );
          replies[1].complete(_status(undelivered: 7));
          await _settle(tester);

          expect(find.text(AppStrings.lastFmDisconnectConfirmTitle), findsOne);
          expect(find.textContaining('7 scrobbles $_lost'), findsOneWidget);
        },
      );

      testWidgets('tras desvincular, la lista de recientes queda vacía', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository();
        repository.onRecent = () async => _recent(3);
        repository.onStatus = () async => _status(undelivered: 1);
        await _pump(tester, shell, repository);
        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(LastFmScreen)),
        );
        expect(container.read(lastFmRecentProvider), hasLength(3));

        await _tapDisconnect(tester);
        await _settle(tester);
        repository.onStatus = () async =>
            const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus);
        await _tapDisconnect(tester);
        await _settle(tester);

        expect(repository.calls, contains('unlink'));
        expect(container.read(lastFmRecentProvider), isEmpty);
      });
    });
  }
}
