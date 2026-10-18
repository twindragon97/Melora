// M10 v2 C6: bloque «About» de la página externa de artista y envío del
// idioma de la app al pedirla.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/features/search/external_artist_about.dart';
import 'package:melora_client/features/search/external_artist_screen.dart';
import 'package:melora_client/state/app_language.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';

const int _wordCount = 10;
const String _browseId = 'UC_abc';
const String _shortText = 'Una banda.';
final String _longText = List<String>.generate(
  12,
  (int i) => 'Frase número $i de una descripción bastante larga.',
).join(' ');

class _SessionWithServer extends SessionController {
  @override
  SessionState build() => const SessionState.initial().copyWith(
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
  );
}

ExternalPageResult<ExternalArtistPage> _page(String? description) {
  return ExternalPageSuccess<ExternalArtistPage>(
    ExternalArtistPage.fromJson(<String, dynamic>{
      'artist': <String, dynamic>{
        'browse_id': _browseId,
        'name': 'Remote Band',
        'monthly_listeners': null,
        'description': description,
      },
      'top_tracks': <dynamic>[],
      'albums': <dynamic>[],
      'singles': <dynamic>[],
      'related': <dynamic>[],
      'external': <String, dynamic>{'status': 'ok'},
    }),
  );
}

Future<FakeExternalPageRepository> _pump(
  WidgetTester tester,
  MeloraShell shell,
  String? description, {
  String language = 'en',
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final FakeExternalPageRepository repository = FakeExternalPageRepository(
    artistResult: _page(description),
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        externalPageRepositoryProvider.overrideWithValue(repository),
        appLanguageProvider.overrideWithValue(language),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: const Scaffold(body: ExternalArtistScreen(browseId: _browseId)),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return repository;
}

int? _aboutMaxLines(WidgetTester tester, String text) =>
    tester.widget<Text>(find.text(text)).maxLines;

class _TestLanguage extends Notifier<String> {
  @override
  String build() => 'en';

  void choose(String language) => state = language;
}

final _testLanguageProvider = NotifierProvider<_TestLanguage, String>(
  _TestLanguage.new,
);

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('largo: 3 líneas con More, se expande y se pliega', (
        tester,
      ) async {
        await _pump(tester, shell, _longText);

        expect(find.text(AppStrings.artistAbout), findsOneWidget);
        expect(_aboutMaxLines(tester, _longText), 3);
        expect(find.text(AppStrings.artistAboutMore), findsOneWidget);
        expect(find.text(AppStrings.artistAboutLess), findsNothing);

        await tester.tap(find.text(AppStrings.artistAboutMore));
        await tester.pump();
        expect(_aboutMaxLines(tester, _longText), isNull);
        expect(find.text(AppStrings.artistAboutLess), findsOneWidget);

        await tester.tap(find.text(AppStrings.artistAboutLess));
        await tester.pump();
        expect(_aboutMaxLines(tester, _longText), 3);
        expect(find.text(AppStrings.artistAboutMore), findsOneWidget);
      });

      testWidgets('corto: se ve entero y sin More', (tester) async {
        await _pump(tester, shell, _shortText);

        expect(find.text(_shortText), findsOneWidget);
        expect(find.text(AppStrings.artistAboutMore), findsNothing);
        expect(find.text(AppStrings.artistAboutLess), findsNothing);
      });

      testWidgets('sin descripción no hay bloque', (tester) async {
        await _pump(tester, shell, null);

        expect(find.text(AppStrings.artistAbout), findsNothing);
        expect(find.text(AppStrings.artistAboutMore), findsNothing);
      });

      testWidgets('manda el idioma de la app al pedir la página', (
        tester,
      ) async {
        final FakeExternalPageRepository repository = await _pump(
          tester,
          shell,
          _shortText,
          language: 'es',
        );

        expect(repository.artistLanguages, <String?>['es']);
      });
    });
  }

  testWidgets('si cambia el idioma de la app, la página se pide otra vez', (
    tester,
  ) async {
    final FakeExternalPageRepository repository = FakeExternalPageRepository(
      artistResult: _page(_shortText),
    );
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          sessionControllerProvider.overrideWith(_SessionWithServer.new),
          externalPageRepositoryProvider.overrideWithValue(repository),
          appLanguageProvider.overrideWith(
            (Ref ref) => ref.watch(_testLanguageProvider),
          ),
        ],
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: const Scaffold(body: ExternalArtistScreen(browseId: _browseId)),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();
    expect(repository.artistLanguages, <String?>['en']);

    ProviderScope.containerOf(
      tester.element(find.byType(ExternalArtistScreen)),
    ).read(_testLanguageProvider.notifier).choose('es');
    await tester.pump();
    await tester.pump();

    expect(repository.artistLanguages, <String?>['en', 'es']);
  });

  // La medida del desborde tiene que usar el mismo estilo que `Text` acaba
  // pintando: un `DefaultTextStyle` que ensancha las palabras no puede dejar
  // el texto recortado sin «More».
  testWidgets('el desborde se mide con el estilo por defecto del contexto', (
    tester,
  ) async {
    final String text = List<String>.filled(_wordCount, 'abcd').join(' ');
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        ],
        child: MaterialApp(
          home: Scaffold(
            body: SizedBox(
              width: 300,
              child: DefaultTextStyle(
                style: const TextStyle(wordSpacing: 12),
                child: ExternalArtistAbout(description: text),
              ),
            ),
          ),
        ),
      ),
    );

    expect(find.text(AppStrings.artistAboutMore), findsOneWidget);
  });
}
