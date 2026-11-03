// M23b C5: "Quick picks" reales en las dos Homes. Las filas se construyen con
// `TrackListItemResponse.fromJson` y la forma JSON que emite el servidor.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/search_screen_fixtures.dart';

/// Fila `n` (1-based) con la forma del servidor; las de índice par no tienen
/// audio y ofrecen Download.
Map<String, dynamic> _rowJson(int n) {
  final Map<String, dynamic> row = localTrackRowFixture();
  row['item_id'] = 'item-$n';
  row['position'] = n;
  final bool hasAudio = n.isOdd;
  final Map<String, dynamic> track = row['track'] as Map<String, dynamic>;
  track['id'] = 'track-$n';
  track['title'] = 'Pick $n';
  track['variant_key'] = 'vk-$n';
  track['availability'] = hasAudio ? 'available' : 'metadata_only';
  row['availability'] = hasAudio ? 'available' : 'not_available';
  row['available_actions'] = hasAudio ? <String>['play'] : <String>['download'];
  return row;
}

HomeRecommendations _recommendations(int count) => HomeRecommendations(
  quickPicks: <TrackListItemResponse>[
    for (int n = 1; n <= count; n++)
      TrackListItemResponse.fromJson(_rowJson(n)),
  ],
);

Future<ProviderContainer> _pump(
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
  await tester.pumpWidget(
    ProviderScope(
      retry: (_, _) => null,
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        mixesProvider.overrideWith((Ref ref) async => const <MixSummary>[]),
        homeRecommendationsProvider.overrideWith((Ref ref) => load()),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        builder: (BuildContext context, Widget? child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(disableAnimations: disableAnimations),
          child: child!,
        ),
        home: ValueListenableBuilder<bool>(
          valueListenable: visible ?? ValueNotifier<bool>(true),
          builder: (_, bool isVisible, _) => TickerMode(
            enabled: isVisible,
            child: shell == MeloraShell.desktop
                ? const DesktopHomeScreen()
                : const HomeScreen(),
          ),
        ),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return ProviderScope.containerOf(tester.element(find.byType(MaterialApp)));
}

void main() {
  for (final (MeloraShell shell, int shown) in <(MeloraShell, int)>[
    (MeloraShell.mobile, 4),
    (MeloraShell.desktop, 5),
  ]) {
    group('Quick picks en ${shell.name}', () {
      testWidgets('de 10 filas pinta $shown, en el orden del servidor', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, () async => _recommendations(10));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.homeQuickPicks), findsOneWidget);
        for (int n = 1; n <= shown; n++) {
          expect(find.text('Pick $n'), findsOneWidget);
        }
        expect(find.text('Pick ${shown + 1}'), findsNothing);
        final List<double> tops = <double>[
          for (int n = 1; n <= shown; n++)
            tester.getTopLeft(find.text('Pick $n')).dy,
        ];
        expect(tops, orderedEquals(<double>[...tops]..sort()));
      });

      testWidgets('con menos de 4 no hay sección', (WidgetTester tester) async {
        await _pump(tester, shell, () async => _recommendations(3));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.homeQuickPicks), findsNothing);
        expect(find.text('Pick 1'), findsNothing);
        expect(
          find.byType(
            shell == MeloraShell.desktop ? DesktopHomeScreen : HomeScreen,
          ),
          findsOneWidget,
        );
      });

      testWidgets('una fila sin audio ofrece Download', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, () async => _recommendations(10));
        await tester.pumpAndSettle();

        // Sólo las filas pares (2 y 4, y la 4 también en escritorio) carecen
        // de audio.
        expect(find.text(AppStrings.actionDownload), findsNWidgets(shown ~/ 2));
      });

      testWidgets('tocar una fila la reproduce', (WidgetTester tester) async {
        final ProviderContainer container = await _pump(
          tester,
          shell,
          () async => _recommendations(10),
        );
        await tester.pumpAndSettle();
        expect(
          container.read(playbackControllerProvider).currentTrackId,
          isNull,
        );

        await tester.tap(find.text('Pick 3'));
        await tester.pump();

        expect(
          container.read(playbackControllerProvider).currentTrackId,
          'track-3',
        );
      });

      testWidgets('un error en la primera carga se reintenta al reabrir Home', (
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
          return _recommendations(10);
        }, visible: visible);
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.homeQuickPicks), findsNothing);

        visible.value = false;
        await tester.pump();
        expect(calls, 1);
        visible.value = true;
        await tester.pumpAndSettle();

        expect(calls, 2);
        expect(find.text('Pick 1'), findsOneWidget);
      });

      testWidgets('la aparición se anuncia y se para con disableAnimations', (
        WidgetTester tester,
      ) async {
        const Key regionKey = ValueKey<String>('quickPicksRegion');
        Duration switcherDuration() => tester
            .widget<AnimatedSwitcher>(
              find.descendant(
                of: find.byKey(regionKey),
                matching: find.byType(AnimatedSwitcher),
              ),
            )
            .duration;

        await _pump(tester, shell, () async => _recommendations(10));
        await tester.pumpAndSettle();
        expect(switcherDuration(), isNot(Duration.zero));
        expect(
          tester
              .getSemantics(find.byKey(regionKey))
              .flagsCollection
              .isLiveRegion,
          isTrue,
        );

        await tester.pumpWidget(const SizedBox());
        await _pump(
          tester,
          shell,
          () async => _recommendations(10),
          disableAnimations: true,
        );
        await tester.pumpAndSettle();
        expect(switcherDuration(), Duration.zero);
      });
    });
  }
}
