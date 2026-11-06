// M23c E3: «Go to radio» en la página viva (externa) de un artista cuando el
// servidor dice que está catalogado (`artist.catalog_artist_id`).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/features/search/external_artist_screen.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/album_screen_harness.dart';
import '../../support/fake_external_page_repository.dart';
import 'go_to_radio_entities_test.dart' show RadioRepositoryDouble;

const String _browseId = 'UC_abc';
const String _catalogId = 'artist-cat-7';

/// Forma que emite el servidor; la clave `catalog_artist_id` se omite si
/// [withCatalogKey] es falso (servidor anterior).
Map<String, dynamic> _json({required bool withCatalogKey, String? id}) =>
    <String, dynamic>{
      'artist': <String, dynamic>{
        'browse_id': _browseId,
        'name': 'Remote Band',
        'monthly_listeners': null,
        'description': null,
        if (withCatalogKey) 'catalog_artist_id': id,
        'artwork': null,
      },
      'top_tracks': <dynamic>[],
      'albums': <dynamic>[],
      'singles': <dynamic>[],
      'related': <dynamic>[],
      'external': <String, dynamic>{'status': 'ok'},
    };

Future<RadioRepositoryDouble> _pump(
  WidgetTester tester,
  MeloraShell shell,
  Map<String, dynamic> json,
) async {
  sizeViewFor(tester, shell);
  final RadioRepositoryDouble radio = RadioRepositoryDouble();
  final FakeExternalPageRepository repository = FakeExternalPageRepository(
    artistResult: ExternalPageSuccess<ExternalArtistPage>(
      ExternalArtistPage.fromJson(json),
    ),
  );
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) =>
            const Scaffold(body: ExternalArtistScreen(browseId: _browseId)),
      ),
      GoRoute(
        path: '/mix/:id',
        builder: (_, GoRouterState state) =>
            Text('MIX ${state.pathParameters['id']}'),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(AlbumSessionWithServer.new),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        mixesRepositoryProvider.overrideWithValue(radio),
        externalPageRepositoryProvider.overrideWithValue(repository),
      ],
      child: MaterialApp.router(theme: themeFor(shell), routerConfig: router),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return radio;
}

Finder _moreButton(MeloraShell shell) => shell == MeloraShell.desktop
    ? find.text(AppStrings.heroMoreOptions)
    : find.byTooltip(AppStrings.heroMoreOptions);

Future<void> _settle(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 500));
  await tester.pump(const Duration(milliseconds: 500));
}

void main() {
  test('el parser tolera la clave ausente y null', () {
    final ExternalArtistPage absent = ExternalArtistPage.fromJson(
      _json(withCatalogKey: false),
    );
    final ExternalArtistPage nulled = ExternalArtistPage.fromJson(
      _json(withCatalogKey: true),
    );
    final ExternalArtistPage present = ExternalArtistPage.fromJson(
      _json(withCatalogKey: true, id: _catalogId),
    );
    expect(absent.artist!.catalogArtistId, isNull);
    expect(nulled.artist!.catalogArtistId, isNull);
    expect(present.artist!.catalogArtistId, _catalogId);
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('con catalog_artist_id: el menú pide la radio con ese id', (
        WidgetTester tester,
      ) async {
        final RadioRepositoryDouble radio = await _pump(
          tester,
          shell,
          _json(withCatalogKey: true, id: _catalogId),
        );

        expect(find.text(AppStrings.actionGoToRadio), findsNothing);
        await tester.tap(_moreButton(shell));
        await _settle(tester);
        expect(find.text(AppStrings.actionGoToRadio), findsOneWidget);
        await tester.tap(find.text(AppStrings.actionGoToRadio));
        await _settle(tester);

        expect(radio.requests, <(RadioEntryKind, String)>[
          (RadioEntryKind.artist, _catalogId),
        ]);
        expect(find.text('MIX radio-1'), findsOneWidget);
      });

      testWidgets('con catalog_artist_id null: sin menú', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, _json(withCatalogKey: true));

        expect(find.text('Remote Band'), findsWidgets);
        expect(_moreButton(shell), findsNothing);
      });

      testWidgets('con la clave ausente: sin menú', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, _json(withCatalogKey: false));

        expect(find.text('Remote Band'), findsWidgets);
        expect(_moreButton(shell), findsNothing);
      });
    });
  }
}
