// M23b C6: "Because you played X" real en las dos Homes. La sección se
// construye con `BecauseYouPlayed.tryParse` y la forma JSON que emite el
// servidor (`album_summary_body`).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/features/home/because_you_played_region.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

Map<String, dynamic> _albumJson(int n) => <String, dynamic>{
  'id': 'alb-$n',
  'title': 'Album $n',
  'release_date': '${2000 + n}-05-01',
  'release_type': 'album',
  'edition': 'standard',
  'total_tracks': 10,
  'artwork': null,
};

HomeRecommendations _recommendations({
  bool isNew = true,
  int albums = 3,
  bool withSection = true,
}) => HomeRecommendations(
  becauseYouPlayed: withSection
      ? BecauseYouPlayed.tryParse(<String, dynamic>{
          'seed_artist_name': 'Metallica',
          'is_new': isNew,
          'albums': <Map<String, dynamic>>[
            for (int n = 1; n <= albums; n++) _albumJson(n),
          ],
        })
      : null,
);

const Key _regionKey = ValueKey<String>('becauseYouPlayedRegion');

Future<void> _pump(
  WidgetTester tester,
  MeloraShell shell,
  Future<HomeRecommendations> Function() load, {
  bool disableAnimations = false,
  ValueNotifier<bool>? visible,
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1400, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => ValueListenableBuilder<bool>(
          valueListenable: visible ?? ValueNotifier<bool>(true),
          builder: (_, bool isVisible, _) => TickerMode(
            enabled: isVisible,
            child: shell == MeloraShell.desktop
                ? const DesktopHomeScreen()
                : const HomeScreen(),
          ),
        ),
      ),
      GoRoute(
        path: Routes.albumPagePattern,
        builder: (_, GoRouterState state) =>
            Text('album-page:${state.pathParameters['ref']}'),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      retry: (_, _) => null,
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        mixesProvider.overrideWith((Ref ref) async => const <MixSummary>[]),
        homeRecommendationsProvider.overrideWith((Ref ref) => load()),
      ],
      child: MaterialApp.router(
        routerConfig: router,
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        builder: (BuildContext context, Widget? child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(disableAnimations: disableAnimations),
          child: child!,
        ),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('Because you played en ${shell.name}', () {
      testWidgets('con null no hay sección', (WidgetTester tester) async {
        await _pump(
          tester,
          shell,
          () async => _recommendations(withSection: false),
        );
        await tester.pumpAndSettle();

        expect(find.textContaining('Because you played'), findsNothing);
        expect(find.text('Album 1'), findsNothing);
      });

      testWidgets('titula con el nombre de X y pinta 3 tarjetas', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, () async => _recommendations());
        await tester.pumpAndSettle();

        expect(find.text('Because you played Metallica'), findsOneWidget);
        for (int n = 1; n <= 3; n++) {
          expect(find.text('Album $n'), findsOneWidget);
          expect(find.text('${2000 + n}'), findsOneWidget);
        }
      });

      testWidgets('tocar una tarjeta abre el álbum', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, () async => _recommendations());
        await tester.pumpAndSettle();

        await tester.tap(find.text('Album 2'));
        await tester.pumpAndSettle();

        expect(find.text('album-page:alb-2'), findsOneWidget);
      });

      testWidgets('un error en la primera carga se reintenta al reabrir', (
        WidgetTester tester,
      ) async {
        int calls = 0;
        final ValueNotifier<bool> visible = ValueNotifier<bool>(true);
        addTearDown(visible.dispose);
        await _pump(tester, shell, () async {
          calls++;
          if (calls == 1) {
            throw const MixesLoadException(MixesErrorCode.network);
          }
          return _recommendations();
        }, visible: visible);
        await tester.pumpAndSettle();
        expect(find.text('Because you played Metallica'), findsNothing);

        visible.value = false;
        await tester.pump();
        expect(calls, 1);
        visible.value = true;
        await tester.pumpAndSettle();

        expect(calls, 2);
        expect(find.text('Because you played Metallica'), findsOneWidget);
      });

      testWidgets('la aparición se anuncia y se para con disableAnimations', (
        WidgetTester tester,
      ) async {
        Duration switcherDuration() => tester
            .widget<AnimatedSwitcher>(
              find.descendant(
                of: find.byKey(_regionKey),
                matching: find.byType(AnimatedSwitcher),
              ),
            )
            .duration;

        await _pump(tester, shell, () async => _recommendations());
        await tester.pumpAndSettle();
        expect(switcherDuration(), isNot(Duration.zero));
        expect(
          tester
              .getSemantics(find.byKey(_regionKey))
              .flagsCollection
              .isLiveRegion,
          isTrue,
        );

        await tester.pumpWidget(const SizedBox());
        await _pump(
          tester,
          shell,
          () async => _recommendations(),
          disableAnimations: true,
        );
        await tester.pumpAndSettle();
        expect(switcherDuration(), Duration.zero);
      });
    });
  }

  group('Insignia New y rise (móvil)', () {
    const Key badgeKey = ValueKey<String>('newBadge');

    testWidgets('New sale con is_new', (WidgetTester tester) async {
      await _pump(tester, MeloraShell.mobile, () async => _recommendations());
      await tester.pumpAndSettle();

      expect(find.byKey(badgeKey), findsOneWidget);
      expect(find.text(AppStrings.homeNewBadge.toUpperCase()), findsOneWidget);
    });

    testWidgets('New no sale sin is_new', (WidgetTester tester) async {
      await _pump(
        tester,
        MeloraShell.mobile,
        () async => _recommendations(isNew: false),
      );
      await tester.pumpAndSettle();

      expect(find.text('Because you played Metallica'), findsOneWidget);
      expect(find.byKey(badgeKey), findsNothing);
    });

    testWidgets('rise anima y se para con disableAnimations', (
      WidgetTester tester,
    ) async {
      Finder rise() => find.descendant(
        of: find.byType(RiseIn),
        matching: find.byType(TweenAnimationBuilder<double>),
      );

      await _pump(tester, MeloraShell.mobile, () async => _recommendations());
      await tester.pumpAndSettle();
      expect(rise(), findsOneWidget);

      await tester.pumpWidget(const SizedBox());
      await _pump(
        tester,
        MeloraShell.mobile,
        () async => _recommendations(),
        disableAnimations: true,
      );
      await tester.pumpAndSettle();
      expect(rise(), findsNothing);
    });
  });

  testWidgets('escritorio no pinta la insignia New', (
    WidgetTester tester,
  ) async {
    await _pump(tester, MeloraShell.desktop, () async => _recommendations());
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey<String>('newBadge')), findsNothing);
  });
}
