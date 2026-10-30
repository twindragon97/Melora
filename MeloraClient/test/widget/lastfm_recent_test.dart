// W-2 (M22 C4, `m22-scrobbling.md` §2.2, §9.5 y §9.7): la sección «Recently
// scrobbled» de la pantalla de Last.fm, en móvil y en escritorio. Las filas
// salen de `parseRecentScrobbles` con la forma literal de §2.2.

import 'package:dio/dio.dart';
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
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/track_row.dart';

import '../support/fake_lastfm_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/search_screen_fixtures.dart';

Map<String, dynamic> _statusBody(String state) => <String, dynamic>{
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
  'scrobbling': <String, dynamic>{
    'unconfirmed': 0,
    'discarded': 0,
    'undelivered': 0,
  },
};

/// Cuerpo de `GET …/scrobbles/recent` (§2.2), con `row` de `TrackListItem`.
Map<String, dynamic> _recentBody(int count) => <String, dynamic>{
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
};

LastFmResult<List<RecentScrobbleResponse>> _recent(int count) =>
    LastFmSuccess<List<RecentScrobbleResponse>>(
      parseRecentScrobbles(_recentBody(count)),
    );

Future<ProviderContainer> _pump(
  WidgetTester tester,
  MeloraShell shell,
  FakeLastFmRepository repository, {
  String state = 'linked',
}) async {
  FakeSignedInSession.userId = 'user-a';
  repository.onStatus = () async =>
      LastFmSuccess<LastFmStatus>(parseLastFmStatus(_statusBody(state)));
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
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        systemBrowserLauncherProvider.overrideWithValue((Uri url) async {
          return true;
        }),
      ],
      child: MaterialApp(
        theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        home: const Scaffold(body: LastFmScreen()),
      ),
    ),
  );
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
  return ProviderScope.containerOf(tester.element(find.byType(LastFmScreen)));
}

final String _title = AppStrings.lastFmRecentTitle.toUpperCase();

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('Recently scrobbled en ${shell.name}', () {
      testWidgets('con 3 escuchas pinta título y 3 filas con álbum', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onRecent = () async => _recent(3);
        await _pump(tester, shell, repository);

        expect(find.text(_title), findsOneWidget);
        expect(find.byType(TrackRow), findsNWidgets(3));
        expect(find.textContaining('The Razors Edge'), findsNWidgets(3));
      });

      testWidgets('sin escuchas la sección no existe', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository();
        await _pump(tester, shell, repository);

        expect(repository.calls, contains('recentScrobbles'));
        expect(find.text(_title), findsNothing);
        expect(find.byType(TrackRow), findsNothing);
      });

      testWidgets('tocar una fila la reproduce', (WidgetTester tester) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onRecent = () async => _recent(1);
        final ProviderContainer container = await _pump(
          tester,
          shell,
          repository,
        );

        await tester.tap(find.text('Thunderstruck'));
        await tester.pump(const Duration(seconds: 1));

        expect(
          container.read(playbackControllerProvider).currentTrackId,
          't-1',
        );
      });

      testWidgets('un fallo de lectura sin datos la oculta', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onRecent = () async =>
              const LastFmFailure<List<RecentScrobbleResponse>>(
                LastFmErrorCode.network,
              );
        await _pump(tester, shell, repository);

        expect(find.text(_title), findsNothing);
      });

      testWidgets('con auth_error también se ve', (WidgetTester tester) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onRecent = () async => _recent(2);
        await _pump(tester, shell, repository, state: 'auth_error');

        expect(find.text(_title), findsOneWidget);
        expect(find.byType(TrackRow), findsNWidgets(2));
      });

      testWidgets('sin vínculo no se pide ni se pinta', (
        WidgetTester tester,
      ) async {
        final FakeLastFmRepository repository = FakeLastFmRepository()
          ..onRecent = () async => _recent(3);
        await _pump(tester, shell, repository, state: 'not_linked');

        expect(repository.calls, isNot(contains('recentScrobbles')));
        expect(find.text(_title), findsNothing);
      });
    });
  }

  // §2.7: un servidor anterior a M22 contesta 404 y eso es «sin datos».
  test('un 404 en recent es una lista vacía, no un fallo', () async {
    final Dio dio = Dio()..httpClientAdapter = _NotFoundAdapter();
    final LastFmResult<List<RecentScrobbleResponse>> result =
        await DioLastFmRepository(
          dio,
        ).recentScrobbles(baseUrl: 'http://melora.test');

    expect(
      result,
      isA<LastFmSuccess<List<RecentScrobbleResponse>>>().having(
        (LastFmSuccess<List<RecentScrobbleResponse>> r) => r.value,
        'value',
        isEmpty,
      ),
    );
  });

  test('parseRecentScrobbles rechaza una entrada incompleta', () {
    expect(
      () => parseRecentScrobbles(<String, dynamic>{
        'items': <dynamic>[
          <String, dynamic>{'listen_id': 'l-1'},
        ],
      }),
      throwsFormatException,
    );
  });
}

/// Un servidor anterior a M22: la ruta no existe.
class _NotFoundAdapter implements HttpClientAdapter {
  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<List<int>>? requestStream,
    Future<void>? cancelFuture,
  ) async => ResponseBody.fromString('{}', 404);

  @override
  void close({bool force = false}) {}
}
