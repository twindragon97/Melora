// M19 C7d: la foto del canal hace que la página de un álbum externo consulte
// sus filas una vez (`track-rows/lookup`), sin esperar al sondeo propio.

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/state/external_album_live_rows.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/search_screen_fixtures.dart';

void main() {
  test(
    'reread consulta los video_id de la página y sustituye la fila hallada',
    () async {
      FakeSignedInSession.userId = 'user-a';
      final FakeExternalPageRepository pages = FakeExternalPageRepository();
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          externalPageRepositoryProvider.overrideWithValue(pages),
        ],
      );
      addTearDown(container.dispose);
      const String browseId = 'MPREb_x';
      container.listen(externalAlbumLiveRowsProvider(browseId), (_, _) {});
      final ExternalAlbumLiveRows notifier = container.read(
        externalAlbumLiveRowsProvider(browseId).notifier,
      );
      notifier.watch(<String>['vid-1']);
      expect(pages.lookupCalls, isEmpty, reason: 'nada vivo: no consulta sola');
      pages.lookupResults = [
        ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
          <String, TrackListItemResponse?>{
            'vid-1': TrackListItemResponse.fromJson(localTrackRowFixture()),
          },
        ),
      ];

      notifier.reread();
      await pumpEventQueue();

      expect(pages.lookupCalls, <List<String>>[
        <String>['vid-1'],
      ]);
      expect(
        container.read(externalAlbumLiveRowsProvider(browseId)).keys,
        <String>['vid-1'],
      );
    },
  );

  ProviderContainer containerWith(FakeExternalPageRepository pages) {
    FakeSignedInSession.userId = 'user-a';
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        externalPageRepositoryProvider.overrideWithValue(pages),
      ],
    );
    addTearDown(container.dispose);
    return container;
  }

  // M19 C9c-b (R14-B1): las claves consultadas se reemplazan.
  test('una clave consultada que vuelve null pierde su fila', () async {
    final FakeExternalPageRepository pages = FakeExternalPageRepository();
    final ProviderContainer container = containerWith(pages);
    const String browseId = 'MPREb_x';
    container.listen(externalAlbumLiveRowsProvider(browseId), (_, _) {});
    final ExternalAlbumLiveRows notifier = container.read(
      externalAlbumLiveRowsProvider(browseId).notifier,
    );
    notifier.watch(<String>['v1', 'v2']);
    pages.lookupResults = [
      ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
        <String, TrackListItemResponse?>{
          'v1': TrackListItemResponse.fromJson(localTrackRowFixture()),
          'v2': TrackListItemResponse.fromJson(localTrackRowFixture()),
        },
      ),
      const ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
        <String, TrackListItemResponse?>{'v1': null},
      ),
    ];

    notifier.reread();
    await pumpEventQueue();
    expect(
      container.read(externalAlbumLiveRowsProvider(browseId)).keys,
      <String>['v1', 'v2'],
    );

    notifier.reread();
    await pumpEventQueue();

    // v2 tampoco vino en la respuesta: también se quita.
    expect(container.read(externalAlbumLiveRowsProvider(browseId)), isEmpty);
  });

  test('una clave no consultada en esa llamada conserva su fila', () async {
    final FakeExternalPageRepository pages = FakeExternalPageRepository();
    final ProviderContainer container = containerWith(pages);
    const String browseId = 'MPREb_x';
    container.listen(externalAlbumLiveRowsProvider(browseId), (_, _) {});
    final ExternalAlbumLiveRows notifier = container.read(
      externalAlbumLiveRowsProvider(browseId).notifier,
    );
    notifier.watch(<String>['v1', 'v2']);
    pages.lookupResults = [
      ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
        <String, TrackListItemResponse?>{
          'v1': TrackListItemResponse.fromJson(localTrackRowFixture()),
          'v2': TrackListItemResponse.fromJson(localTrackRowFixture()),
        },
      ),
      const ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
        <String, TrackListItemResponse?>{'v1': null},
      ),
    ];
    notifier.reread();
    await pumpEventQueue();

    notifier.watch(<String>['v1']);
    notifier.reread();
    await pumpEventQueue();

    expect(
      container.read(externalAlbumLiveRowsProvider(browseId)).keys,
      <String>['v2'],
    );
  });

  // §42: la fila externa descargada debe pasar a ser la del catálogo (con
  // audio); sin esta consulta la fila seguía sin assetId y no sonaba.
  test(
    'una descarga terminada vuelve a consultar y trae la fila del catálogo',
    () async {
      final FakeExternalPageRepository pages = FakeExternalPageRepository();
      FakeSignedInSession.userId = 'user-a';
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          externalPageRepositoryProvider.overrideWithValue(pages),
          externalRefreshDelaySchedulerProvider.overrideWithValue((
            Duration delay,
            void Function() onElapsed,
          ) {
            onElapsed();
            return () {};
          }),
        ],
      );
      addTearDown(container.dispose);
      const String browseId = 'MPREb_x';
      container.listen(externalAlbumLiveRowsProvider(browseId), (_, _) {});
      container.listen(externalDownloadCompletionsProvider, (_, _) {});
      final ExternalAlbumLiveRows notifier = container.read(
        externalAlbumLiveRowsProvider(browseId).notifier,
      );
      notifier.watch(<String>['vid-1']);
      pages.lookupResults = [
        const ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
          <String, TrackListItemResponse?>{'vid-1': null},
        ),
        ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
          <String, TrackListItemResponse?>{
            'vid-1': TrackListItemResponse.fromJson(<String, dynamic>{
              ...localTrackRowFixture(),
              'audio': <String, dynamic>{'asset_id': 'asset-1'},
            }),
          },
        ),
      ];
      notifier.reread(); // la consulta de la petición de descarga
      await pumpEventQueue();
      expect(pages.lookupCalls, hasLength(1));
      expect(container.read(externalAlbumLiveRowsProvider(browseId)), isEmpty);

      container.read(externalDownloadCompletionsProvider.notifier).increment();
      await pumpEventQueue();

      expect(pages.lookupCalls, hasLength(2));
      final TrackListItemResponse? row = container.read(
        externalAlbumLiveRowsProvider(browseId),
      )['vid-1'];
      expect(row, isNotNull);
      expect(row!.assetId, isNotNull);
    },
  );

  // M19 C9c-b (R14-B2): una excepción también drena la cola.
  test('tras una excepción se ejecuta la consulta encolada', () async {
    final FlutterExceptionHandler? previousHandler = FlutterError.onError;
    final List<FlutterErrorDetails> reported = <FlutterErrorDetails>[];
    FlutterError.onError = reported.add;
    addTearDown(() => FlutterError.onError = previousHandler);
    final FakeExternalPageRepository pages = FakeExternalPageRepository()
      ..lookupGate = Completer<void>()
      ..lookupThrowsOnCalls = <int>{0};
    final ProviderContainer container = containerWith(pages);
    const String browseId = 'MPREb_x';
    container.listen(externalAlbumLiveRowsProvider(browseId), (_, _) {});
    final ExternalAlbumLiveRows notifier = container.read(
      externalAlbumLiveRowsProvider(browseId).notifier,
    );
    notifier.watch(<String>['v1']);
    pages.lookupResults = [
      const ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
        <String, TrackListItemResponse?>{},
      ),
      ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
        <String, TrackListItemResponse?>{
          'v1': TrackListItemResponse.fromJson(localTrackRowFixture()),
        },
      ),
    ];

    notifier.reread();
    await pumpEventQueue();
    notifier.reread(); // llega con la primera en vuelo: se encola
    await pumpEventQueue();
    expect(pages.lookupCalls, hasLength(1));

    pages.lookupGate!.complete();
    await pumpEventQueue();

    expect(reported, hasLength(1));
    expect(pages.lookupCalls, hasLength(2));
    expect(
      container.read(externalAlbumLiveRowsProvider(browseId)).keys,
      <String>['v1'],
    );
  });
}
