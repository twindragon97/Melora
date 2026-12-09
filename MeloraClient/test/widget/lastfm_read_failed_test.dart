// El aviso «Couldn't load scrobbling status · Try again» de la
// tarjeta. «Try again» responde al instante y no se pulsa dos veces, avisa si
// falla la lectura del estado o la de escuchas recientes, relee las dos, y una
// lectura buena del estado (también «Retry anyway») lo quita. El estado sale
// de `parseLastFmStatus` con la forma que emite el servidor.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/lastfm_status_response.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/lastfm/lastfm_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_lastfm_repository.dart';
import '../support/fake_signed_in_session.dart';

Map<String, dynamic> _body({int unconfirmed = 3}) => <String, dynamic>{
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
  'scrobbling': <String, dynamic>{
    'unconfirmed': unconfirmed,
    'discarded': 0,
    'undelivered': 0,
  },
};

LastFmResult<LastFmStatus> _ok({int unconfirmed = 3}) =>
    LastFmSuccess<LastFmStatus>(
      parseLastFmStatus(_body(unconfirmed: unconfirmed)),
    );

const LastFmResult<LastFmStatus> _statusDown = LastFmFailure<LastFmStatus>(
  LastFmErrorCode.network,
);

const LastFmResult<List<RecentScrobbleResponse>> _recentDown =
    LastFmFailure<List<RecentScrobbleResponse>>(LastFmErrorCode.network);

// El repositorio entrega un 404 de las escuchas recientes como lista vacía.
const LastFmResult<List<RecentScrobbleResponse>> _recentNotFound =
    LastFmSuccess<List<RecentScrobbleResponse>>(<RecentScrobbleResponse>[]);

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('aviso de lectura en ${shell.name}', () {
      late FakeLastFmRepository repository;

      int calls(String name) =>
          repository.calls.where((String c) => c == name).length;

      Future<void> settle(WidgetTester tester) async {
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 400));
      }

      Future<ProviderContainer> pump(WidgetTester tester) async {
        FakeSignedInSession.userId = 'user-a';
        final bool isDesktop = shell == MeloraShell.desktop;
        tester.view.physicalSize = isDesktop
            ? const Size(1400, 900)
            : const Size(412, 915);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.reset);
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              platformOverrideProvider.overrideWithValue(shell),
              sessionControllerProvider.overrideWith(FakeSignedInSession.new),
              lastFmRepositoryProvider.overrideWithValue(repository),
            ],
            child: MaterialApp(
              theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
              home: const Scaffold(body: LastFmScreen()),
            ),
          ),
        );
        await settle(tester);
        return ProviderScope.containerOf(
          tester.element(find.byType(LastFmScreen)),
        );
      }

      setUp(() {
        repository = FakeLastFmRepository()..onStatus = () async => _ok();
      });

      testWidgets(
        '«Try again» pasa a «Checking…» a los 100 ms y no se repite',
        (WidgetTester tester) async {
          final ProviderContainer container = await pump(tester);
          repository.onStatus = () async => _statusDown;
          await container.read(lastFmControllerProvider.notifier).refresh();
          await tester.pump();
          expect(find.text(AppStrings.lastFmStatusReadFailed), findsOneWidget);

          final Completer<LastFmResult<LastFmStatus>> reading =
              Completer<LastFmResult<LastFmStatus>>();
          repository.onStatus = () => reading.future;
          repository.calls.clear();

          await tester.tap(find.text(AppStrings.lastFmTryAgain));
          await tester.pump(const Duration(milliseconds: 100));
          expect(find.text(AppStrings.lastFmChecking), findsOneWidget);
          expect(find.text(AppStrings.lastFmTryAgain), findsNothing);
          expect(calls('status'), 1);

          await tester.tap(find.text(AppStrings.lastFmChecking));
          await tester.pump();
          expect(calls('status'), 1);

          reading.complete(_ok());
          await settle(tester);
          expect(find.text(AppStrings.lastFmStatusReadFailed), findsNothing);
        },
      );

      testWidgets('«Try again» se anuncia como botón y «Checking…» no', (
        WidgetTester tester,
      ) async {
        final SemanticsHandle semantics = tester.ensureSemantics();
        final ProviderContainer container = await pump(tester);
        repository.onStatus = () async => _statusDown;
        await container.read(lastFmControllerProvider.notifier).refresh();
        await tester.pump();

        final SemanticsNode tryAgain = tester.getSemantics(
          find.text(AppStrings.lastFmTryAgain),
        );
        // ignore: deprecated_member_use
        expect(tryAgain.hasFlag(SemanticsFlag.isButton), isTrue);
        // ignore: deprecated_member_use
        expect(tryAgain.hasFlag(SemanticsFlag.isEnabled), isTrue);

        repository.onStatus = () =>
            Completer<LastFmResult<LastFmStatus>>().future;
        await tester.tap(find.text(AppStrings.lastFmTryAgain));
        await tester.pump(const Duration(milliseconds: 100));

        final SemanticsNode checking = tester.getSemantics(
          find.text(AppStrings.lastFmChecking),
        );
        // ignore: deprecated_member_use
        expect(checking.hasFlag(SemanticsFlag.isButton), isFalse);
        expect(
          checking.getSemanticsData().hasAction(SemanticsAction.tap),
          isFalse,
        );
        semantics.dispose();
      });

      testWidgets('fallo sólo de las escuchas recientes: avisa y '
          '«Try again» relee las dos', (
        WidgetTester tester,
      ) async {
        repository.onRecent = () async => _recentDown;
        await pump(tester);
        expect(find.text(AppStrings.lastFmStatusReadFailed), findsOneWidget);

        repository.onRecent = () async => _recentNotFound;
        repository.calls.clear();
        await tester.tap(find.text(AppStrings.lastFmTryAgain));
        await settle(tester);

        expect(calls('status'), 1);
        expect(calls('recentScrobbles'), 1);
        expect(find.text(AppStrings.lastFmStatusReadFailed), findsNothing);
      });

      testWidgets('una lectura buena del estado no quita el fallo de las '
          'escuchas recientes', (
        WidgetTester tester,
      ) async {
        repository.onRecent = () async => _recentDown;
        final ProviderContainer container = await pump(tester);

        await container.read(lastFmControllerProvider.notifier).refresh();
        await tester.pump();

        expect(find.text(AppStrings.lastFmStatusReadFailed), findsOneWidget);
      });

      testWidgets('un 404 de las escuchas recientes no es fallo', (
        WidgetTester tester,
      ) async {
        repository.onRecent = () async => _recentNotFound;
        await pump(tester);

        expect(find.text(AppStrings.lastFmStatusReadFailed), findsNothing);
      });

      testWidgets('«Retry anyway» correcto quita el aviso', (
        WidgetTester tester,
      ) async {
        final ProviderContainer container = await pump(tester);
        repository.onStatus = () async => _statusDown;
        await container.read(lastFmControllerProvider.notifier).refresh();
        await tester.pump();
        expect(find.text(AppStrings.lastFmStatusReadFailed), findsOneWidget);

        repository.onRetryScrobbles = () async => _ok(unconfirmed: 0);
        await container
            .read(lastFmControllerProvider.notifier)
            .retryScrobbles();
        await tester.pump();

        expect(find.text(AppStrings.lastFmStatusReadFailed), findsNothing);
      });
    });
  }
}
