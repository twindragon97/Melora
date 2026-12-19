// «Cargando» no es «no vinculado» fuera de la tarjeta de
// Last.fm. Con el vínculo aún `unknown` (arranque en frío, o sin red) ni la
// Home ni el Perfil ni los Ajustes ofrecen vincular ni dicen «Not connected».
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/recommendation_providers_repository.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/features/recommendations/recommendations_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/recommendation_providers_provider.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _FixedLastFm extends LastFmController {
  _FixedLastFm(this.linkState);

  final LastFmLinkState linkState;

  @override
  LastFmStatus build() => LastFmStatus(
    linkState: linkState,
    readiness: PersonalizationReadiness.insufficient,
  );
}

Future<void> _pump(
  WidgetTester tester,
  Widget screen,
  LastFmLinkState linkState, {
  required MeloraShell shell,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 4000)
      : const Size(1400, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        lastFmControllerProvider.overrideWith(() => _FixedLastFm(linkState)),
        recommendationProvidersProvider.overrideWith(
          (Ref ref) async => const RecommendationProvidersNotSupported(),
        ),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        home: Scaffold(body: screen),
      ),
    ),
  );
  await tester.pump();
}

void main() {
  final Map<String, (MeloraShell, Widget)> homes =
      <String, (MeloraShell, Widget)>{
        'Home móvil': (MeloraShell.mobile, const HomeScreen()),
        'Home escritorio': (MeloraShell.desktop, const DesktopHomeScreen()),
      };

  for (final MapEntry<String, (MeloraShell, Widget)> home in homes.entries) {
    group(home.key, () {
      testWidgets('unknown: ni vincular ni calentando', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          home.value.$2,
          LastFmLinkState.unknown,
          shell: home.value.$1,
        );
        expect(find.text(AppStrings.homePersonalizeTitle), findsNothing);
        expect(find.text(AppStrings.homeWarmingTitle), findsNothing);
      });

      testWidgets('notLinked sin mixes en un servidor anterior: propone vincular', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          home.value.$2,
          LastFmLinkState.notLinked,
          shell: home.value.$1,
        );
        expect(find.text(AppStrings.homePersonalizeTitle), findsOneWidget);
      });
    });
  }

  final Map<String, (MeloraShell, Widget)> rows =
      <String, (MeloraShell, Widget)>{
        'Recomendaciones móvil': (
          MeloraShell.mobile,
          const RecommendationsScreen(),
        ),
        'Recomendaciones escritorio': (
          MeloraShell.desktop,
          const RecommendationsScreen(),
        ),
      };

  for (final MapEntry<String, (MeloraShell, Widget)> row in rows.entries) {
    group(row.key, () {
      testWidgets('unknown: no dice «Not connected»', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          row.value.$2,
          LastFmLinkState.unknown,
          shell: row.value.$1,
        );
        expect(find.text(AppStrings.lastFmTitle), findsOneWidget);
        expect(find.text(AppStrings.profileLastFmNotConnected), findsNothing);
        expect(find.text(AppStrings.profileLastFmConnected), findsNothing);
      });

      testWidgets('notLinked y linked sí lo dicen', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          row.value.$2,
          LastFmLinkState.notLinked,
          shell: row.value.$1,
        );
        expect(find.text(AppStrings.profileLastFmNotConnected), findsOneWidget);
      });
    });
  }
}
