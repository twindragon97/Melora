import 'dart:async';

// "Made for you" de la Home de escritorio con mixes reales. Los datos se
// construyen con `MixSummary.tryParse` y la forma JSON que emite el servidor.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/api/recommendation_providers_repository.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/state/recommendation_providers_provider.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/ui/mix_card.dart';
import 'package:melora_client/ui/playlist_cover.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

Map<String, dynamic> _json({
  required String id,
  required String kind,
  int slot = 1,
  List<String> artists = const <String>['Nova Reyes', 'Kai Moon', 'Ada'],
  int tiles = 0,
}) => <String, dynamic>{
  'id': id,
  'kind': kind,
  'slot': slot,
  'generated_at': '2026-11-03T08:00:00Z',
  'item_count': 30,
  'artist_names': artists,
  'artwork': <Map<String, dynamic>>[
    for (int i = 0; i < tiles; i++)
      <String, dynamic>{'artwork_id': 'art-$id-$i', 'state': 'pending'},
  ],
};

List<MixSummary> _parse(List<Map<String, dynamic>> rows) => <MixSummary>[
  for (final Map<String, dynamic> row in rows) ?MixSummary.tryParse(row),
];

Future<void> _pump(
  WidgetTester tester,
  Future<List<MixSummary>> Function() load, {
  bool disableAnimations = false,
  ValueNotifier<bool>? visible,
}) async {
  tester.view.physicalSize = const Size(1400, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      retry: (_, _) => null,
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        mixesProvider.overrideWith((Ref ref) => load()),
      ],
      child: MaterialApp(
        theme: MeloraTheme.desktop(),
        builder: (BuildContext context, Widget? child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(disableAnimations: disableAnimations),
          child: child!,
        ),
        home: ValueListenableBuilder<bool>(
          valueListenable: visible ?? ValueNotifier<bool>(true),
          builder: (_, bool isVisible, _) =>
              TickerMode(enabled: isVisible, child: const DesktopHomeScreen()),
        ),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

void main() {
  testWidgets('las tres variantes de texto salen de kind y slot', (
    WidgetTester tester,
  ) async {
    await _pump(
      tester,
      () async => _parse(<Map<String, dynamic>>[
        _json(id: 'a', kind: 'daily', slot: 3),
        _json(id: 'b', kind: 'discovery', artists: <String>['X', 'Y', 'Z']),
        _json(id: 'c', kind: 'deep_cuts'),
      ]),
    );
    await tester.pumpAndSettle();

    expect(find.text('Daily Mix 3'), findsOneWidget);
    expect(find.text('Discovery Mix'), findsOneWidget);
    expect(find.text('Deep Cuts'), findsOneWidget);
    expect(find.text('DAILY MIX'), findsOneWidget);
    expect(find.text('DISCOVERY'), findsOneWidget);
    expect(find.text('DEEP CUTS'), findsOneWidget);
    expect(find.text('X, Y, Z'), findsOneWidget);
    expect(find.text('Nova Reyes, Kai Moon, Ada'), findsNWidgets(2));
    expect(find.textContaining('Riff Engine'), findsNothing);
    expect(find.textContaining('built from your week'), findsNothing);
  });

  testWidgets('el orden es el del servidor', (WidgetTester tester) async {
    await _pump(
      tester,
      () async => _parse(<Map<String, dynamic>>[
        _json(id: 'c', kind: 'deep_cuts'),
        _json(id: 'a', kind: 'daily', slot: 1),
        _json(id: 'b', kind: 'discovery'),
      ]),
    );
    await tester.pumpAndSettle();

    final double deep = tester.getTopLeft(find.text('Deep Cuts')).dx;
    final double daily = tester.getTopLeft(find.text('Daily Mix 1')).dx;
    final double discovery = tester.getTopLeft(find.text('Discovery Mix')).dx;
    expect(deep, lessThan(daily));
    expect(daily, lessThan(discovery));
  });

  testWidgets('0, 1 y 4 teselas', (WidgetTester tester) async {
    await _pump(
      tester,
      () async => _parse(<Map<String, dynamic>>[
        _json(id: 'a', kind: 'daily', slot: 1, tiles: 0),
        _json(id: 'b', kind: 'daily', slot: 2, tiles: 1),
        _json(id: 'c', kind: 'daily', slot: 3, tiles: 4),
      ]),
    );
    await tester.pumpAndSettle();

    final List<MixCard> cards = tester
        .widgetList<MixCard>(find.byType(MixCard))
        .toList();
    expect(cards.map((MixCard c) => c.tiles.length), <int>[0, 1, 4]);
    // Con 0 carátulas sólo se ve el degradado: ni siquiera hay portada.
    expect(
      find.descendant(
        of: find.byWidget(cards[0]),
        matching: find.byType(PlaylistCover),
      ),
      findsNothing,
    );
    expect(
      find.descendant(
        of: find.byWidget(cards[2]),
        matching: find.byType(PlaylistCover),
      ),
      findsOneWidget,
    );
  });

  testWidgets('sin mixes no hay sección ni atribución', (
    WidgetTester tester,
  ) async {
    await _pump(tester, () async => const <MixSummary>[]);
    await tester.pumpAndSettle();

    expect(find.text(AppStrings.homeMadeForYou), findsNothing);
    expect(find.text(AppStrings.lastFmPoweredBy), findsNothing);
    expect(find.byType(MixCard), findsNothing);
    expect(find.byType(DesktopHomeScreen), findsOneWidget);
  });

  testWidgets('un error en la primera carga se reintenta al reabrir Home', (
    WidgetTester tester,
  ) async {
    int calls = 0;
    final ValueNotifier<bool> visible = ValueNotifier<bool>(true);
    addTearDown(visible.dispose);
    await _pump(tester, () async {
      calls++;
      if (calls == 1) {
        throw const MixesLoadException(MixesErrorCode.network);
      }
      return _parse(<Map<String, dynamic>>[_json(id: 'a', kind: 'daily')]);
    }, visible: visible);
    await tester.pumpAndSettle();

    expect(find.byType(DesktopHomeScreen), findsOneWidget);
    expect(find.byType(MixCard), findsNothing);

    visible.value = false;
    await tester.pump();
    expect(calls, 1);
    visible.value = true;
    await tester.pumpAndSettle();

    expect(calls, 2);
    expect(find.text('Daily Mix 1'), findsOneWidget);
  });

  testWidgets('la atribución de Last.fm está en la cabecera y abre el enlace', (
    WidgetTester tester,
  ) async {
    final List<Uri> opened = <Uri>[];
    tester.view.physicalSize = const Size(1400, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        retry: (_, _) => null,
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          mixesProvider.overrideWith(
            (Ref ref) async => _parse(<Map<String, dynamic>>[
              _json(id: 'a', kind: 'daily'),
              _json(id: 'b', kind: 'discovery'),
            ]),
          ),
          // Servidor anterior: todo mix viene de Last.fm.
          recommendationProvidersProvider.overrideWith(
            (Ref ref) async => const RecommendationProvidersNotSupported(),
          ),
          systemBrowserLauncherProvider.overrideWithValue((Uri url) async {
            opened.add(url);
            return true;
          }),
        ],
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: const DesktopHomeScreen(),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // Una sola vez, en la cabecera: no en cada tarjeta.
    expect(find.text(AppStrings.lastFmPoweredBy), findsOneWidget);
    await tester.tap(find.text(AppStrings.lastFmPoweredBy));
    await tester.pump();
    expect(opened, <Uri>[Uri.parse('https://www.last.fm/')]);
  });

  testWidgets('la aparición se anuncia y se para con disableAnimations', (
    WidgetTester tester,
  ) async {
    Future<void> pumpWith({required bool disable}) async {
      await _pump(
        tester,
        () async =>
            _parse(<Map<String, dynamic>>[_json(id: 'a', kind: 'daily')]),
        disableAnimations: disable,
      );
      await tester.pumpAndSettle();
    }

    await pumpWith(disable: false);
    expect(
      tester
          .widget<AnimatedSwitcher>(
            find.descendant(
              of: find.byKey(const ValueKey<String>('madeForYouRegion')),
              matching: find.byType(AnimatedSwitcher),
            ),
          )
          .duration,
      isNot(Duration.zero),
    );
    expect(
      tester
          .getSemantics(find.byKey(const ValueKey<String>('madeForYouRegion')))
          .flagsCollection
          .isLiveRegion,
      isTrue,
    );

    await tester.pumpWidget(const SizedBox());
    await pumpWith(disable: true);
    expect(
      tester
          .widget<AnimatedSwitcher>(
            find.descendant(
              of: find.byKey(const ValueKey<String>('madeForYouRegion')),
              matching: find.byType(AnimatedSwitcher),
            ),
          )
          .duration,
      Duration.zero,
    );
  });

  testWidgets('sin mixes y con Last.fm vinculado sale la tarjeta de espera', (
    WidgetTester tester,
  ) async {
    tester.view.physicalSize = const Size(1400, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        retry: (_, _) => null,
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          lastFmControllerProvider.overrideWith(_LinkedLastFm.new),
          mixesProvider.overrideWith((Ref ref) async => const <MixSummary>[]),
        ],
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: const DesktopHomeScreen(),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text(AppStrings.homeWarmingTitle), findsOneWidget);
    expect(find.byType(MixCard), findsNothing);
    expect(find.text(AppStrings.lastFmPoweredBy), findsNothing);
  });

  testWidgets('mientras los mixes cargan no sale «calentando»', (
    WidgetTester tester,
  ) async {
    final Completer<List<MixSummary>> pending = Completer<List<MixSummary>>();
    addTearDown(() => pending.complete(const <MixSummary>[]));
    tester.view.physicalSize = const Size(1400, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        retry: (_, _) => null,
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          lastFmControllerProvider.overrideWith(_LinkedLastFm.new),
          mixesProvider.overrideWith((Ref ref) => pending.future),
        ],
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: const DesktopHomeScreen(),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();

    expect(find.text(AppStrings.homeWarmingTitle), findsNothing);
  });

  testWidgets('solo radios onDemand y Last.fm vinculado: sale «calentando» '
      '(R-c11)', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1400, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final List<MixSummary> mixes = _parse(<Map<String, dynamic>>[
      <String, dynamic>{
        ..._json(id: 'r', kind: 'radio'),
        'origin': 'on_demand',
      },
    ]);
    await tester.pumpWidget(
      ProviderScope(
        retry: (_, _) => null,
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          lastFmControllerProvider.overrideWith(_LinkedLastFm.new),
          mixesProvider.overrideWith((Ref ref) async => mixes),
        ],
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: const DesktopHomeScreen(),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(mixes, isNotEmpty);
    expect(find.text(AppStrings.homeWarmingTitle), findsOneWidget);
    expect(find.byType(MixCard), findsNothing);
  });
}

class _LinkedLastFm extends LastFmController {
  @override
  LastFmStatus build() => const LastFmStatus(
    linkState: LastFmLinkState.linked,
    readiness: PersonalizationReadiness.insufficient,
  );
}
