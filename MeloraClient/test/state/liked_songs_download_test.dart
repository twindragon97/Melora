// M10 C7: la descarga se ve en vivo dentro de Liked Songs, como en las
// playlists tras la prueba del owner de M9.
//
// Fija: Download toca todas las entradas de la pista; un GET (relectura o
// sondeo) enviado antes del Download no la revierte; el sondeo sólo vuelve a
// pedir las páginas con filas vivas, con su cursor; sin filas vivas no hay
// tick; salir o pausar no hace red; y la respuesta de otra sesión no se aplica.

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';

/// 60 pistas con el tamaño de página del doble (50): la página 2 empieza en
/// `track-50` y se pide con el cursor `'50'`.
const int _trackCount = 60;
const String _secondPageCursor = '50';

void main() {
  late FakeLibrarySavesRepository server;
  late ManualPollScheduler scheduler;
  late ProviderContainer container;
  late LikedSongsController controller;
  late Map<String, Availability> availabilityOf;

  /// Lo que el servidor devuelve ahora: se cambia `availabilityOf` y se publica.
  void publish() {
    server.likedEntries = <LikedTrackEntry>[
      for (int i = 0; i < _trackCount; i++)
        LikedTrackEntry(
          addedAt: DateTime.utc(2026, 10, 18),
          row: buildPlaylistEntry(
            'liked-track-$i',
            'track-$i',
            availability: availabilityOf['track-$i'] ?? Availability.available,
          ).row,
        ),
    ];
  }

  setUp(() async {
    FakeSignedInSession.userId = 'user-a';
    availabilityOf = <String, Availability>{};
    server = FakeLibrarySavesRepository();
    publish();
    scheduler = ManualPollScheduler();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
        albumPollSchedulerProvider.overrideWithValue(scheduler.call),
      ],
    );
    addTearDown(container.dispose);
    controller = container.read(likedSongsControllerProvider.notifier);
    await controller.reload();
    server.likedTracksCursors.clear();
  });

  Availability rowOf(String trackId) => container
      .read(likedSongsControllerProvider)
      .entries
      .singleWhere((LikedTrackEntry e) => e.row.track.id == trackId)
      .row
      .availability;

  void download(String trackId) => controller.applyDownloadResult(
    trackId,
    queuedDownloadResponse,
    sessionGeneration: controller.sessionGeneration,
  );

  test('Download conserva el like que el servidor anunció y no se lo da a '
      'una fila que no lo traía', () async {
    server.likedEntries = <LikedTrackEntry>[
      for (final (String trackId, List<TrackAction> actions, bool isLiked)
          in <(String, List<TrackAction>, bool)>[
            ('with-like', <TrackAction>[TrackAction.like], false),
            ('without-like', <TrackAction>[], false),
            ('liked-announced', <TrackAction>[TrackAction.like], true),
            ('liked-unannounced', <TrackAction>[], true),
          ])
        LikedTrackEntry(
          addedAt: DateTime.utc(2026, 10, 18),
          row: buildPlaylistEntry(
            'liked-$trackId',
            trackId,
            availableActions: actions,
            isLiked: isLiked,
          ).row,
        ),
    ];
    await controller.reload();

    download('with-like');
    download('without-like');
    download('liked-announced');
    download('liked-unannounced');

    List<TrackAction> actionsOf(String trackId) => container
        .read(likedSongsControllerProvider)
        .entries
        .singleWhere((LikedTrackEntry e) => e.row.track.id == trackId)
        .row
        .availableActions;
    expect(actionsOf('with-like'), contains(TrackAction.like));
    expect(actionsOf('without-like'), isNot(contains(TrackAction.like)));
    // El servidor anuncia un único `like` para los dos sentidos: en una fila
    // ya likeada lo que debe seguir ofreciéndose es `unlike`.
    expect(actionsOf('liked-announced'), contains(TrackAction.unlike));
    expect(
      actionsOf('liked-unannounced'),
      isNot(contains(TrackAction.unlike)),
    );
  });

  test('Download cambia la fila al momento y no toca las demás', () {
    download('track-55');

    expect(rowOf('track-55'), Availability.queued);
    expect(rowOf('track-3'), Availability.available);
    expect(container.read(likedSongsControllerProvider).entries, hasLength(60));
  });

  test('una relectura enviada antes del Download y respondida después no '
      'revierte la fila', () async {
    availabilityOf['track-3'] = Availability.notAvailable;
    publish();
    final Completer<void> gate = Completer<void>();
    server.holdNextLikedRead = gate;
    final Future<void> inFlight = controller.reload();
    await pumpEventQueue();
    expect(server.likedTracksCursors, <String?>[null]);

    download('track-3');
    gate.complete();
    await inFlight;

    expect(rowOf('track-3'), Availability.queued);
  });

  test('un sondeo enviado antes del Download y respondido después no revierte '
      'la fila', () async {
    controller.attachPolling();
    availabilityOf['track-55'] = Availability.downloading;
    availabilityOf['track-56'] = Availability.notAvailable;
    publish();
    await controller.reload();
    expect(scheduler.scheduled, hasLength(1));
    server.likedTracksCursors.clear();

    final Completer<void> gate = Completer<void>();
    server.holdNextLikedRead = gate;
    scheduler.fireLast();
    await pumpEventQueue();
    expect(server.likedTracksCursors, <String?>[_secondPageCursor]);

    download('track-56');
    gate.complete();
    await pumpEventQueue();

    expect(rowOf('track-56'), Availability.queued);
    expect(rowOf('track-55'), Availability.downloading);
  });

  test('un Download cuya respuesta no trae job se sondea despacio', () {
    controller.attachPolling();

    controller.applyDownloadResult(
      'track-55',
      queuedWithoutJobResponse,
      sessionGeneration: controller.sessionGeneration,
    );

    expect(rowOf('track-55'), Availability.queued);
    expect(scheduler.scheduled.last.delay, kAlbumPollInterval);
  });

  test('con filas vivas hay tick hasta `available`; el sondeo pide sólo la '
      'página viva, sin reordenar ni duplicar, y después no hay más', () async {
    controller.attachPolling();
    expect(scheduler.scheduled, isEmpty, reason: 'sin filas vivas no hay tick');
    final List<String> orderBefore = <String>[
      for (final LikedTrackEntry e
          in container.read(likedSongsControllerProvider).entries)
        e.row.itemId,
    ];

    download('track-55');
    expect(scheduler.scheduled, hasLength(1));
    // La respuesta trae job: un worker lo toma en segundos y la descarga dura
    // 5-8 s, así que el primer sondeo no puede esperar 10 s.
    expect(scheduler.scheduled.last.delay, kLivePollInterval);

    availabilityOf['track-55'] = Availability.downloading;
    publish();
    scheduler.fireLast();
    await pumpEventQueue();
    expect(server.likedTracksCursors, <String?>[_secondPageCursor]);
    expect(rowOf('track-55'), Availability.downloading);
    expect(scheduler.scheduled, hasLength(2));
    expect(scheduler.scheduled.last.delay, kLivePollInterval);

    availabilityOf['track-55'] = Availability.available;
    publish();
    scheduler.fireLast();
    await pumpEventQueue();
    expect(server.likedTracksCursors, <String?>[
      _secondPageCursor,
      _secondPageCursor,
    ]);
    expect(rowOf('track-55'), Availability.available);
    expect(scheduler.scheduled, hasLength(2), reason: 'ya no hay filas vivas');
    expect(<String>[
      for (final LikedTrackEntry e
          in container.read(likedSongsControllerProvider).entries)
        e.row.itemId,
    ], orderBefore);
  });

  test('una fila que sigue en cola 14 ticks (reintento largo del servidor) '
      'acaba `available` y el sondeo se para', () async {
    controller.attachPolling();
    download('track-55');

    // Cola durante más de una docena de ticks: la rampa se agota y el
    // espaciado fijo sigue sin tope de duración.
    for (int tick = 0; tick < 14; tick++) {
      final int before = scheduler.scheduled.length;
      availabilityOf['track-55'] = Availability.queued;
      publish();
      scheduler.fireLast();
      await pumpEventQueue();
      expect(rowOf('track-55'), Availability.queued);
      expect(
        scheduler.scheduled,
        hasLength(before + 1),
        reason: 'sigue en cola en el tick $tick: debe haber otro',
      );
      expect(
        scheduler.scheduled.last.delay,
        kAlbumPollInterval,
        reason: 'en cola no es en marcha: no se sondea cada 2 s para siempre',
      );
    }
    expect(scheduler.scheduled.last.delay, kAlbumPollInterval);

    availabilityOf['track-55'] = Availability.available;
    publish();
    scheduler.fireLast();
    await pumpEventQueue();

    final int ticksAtEnd = scheduler.scheduled.length;
    expect(rowOf('track-55'), Availability.available);
    expect(scheduler.scheduled, hasLength(ticksAtEnd));
    server.likedTracksCursors.clear();
    scheduler.fireAll();
    await pumpEventQueue();
    expect(server.likedTracksCursors, isEmpty, reason: 'sondeo parado');
  });

  test('BUG-L2: una excepción en el tick se informa y no mata la cadena',
      () async {
    controller.attachPolling();
    download('track-55');
    final List<FlutterErrorDetails> reported = <FlutterErrorDetails>[];
    final FlutterExceptionHandler? previous = FlutterError.onError;
    FlutterError.onError = reported.add;
    addTearDown(() => FlutterError.onError = previous);

    final Completer<void> gate = Completer<void>();
    server.holdNextLikedRead = gate;
    scheduler.fireLast();
    await pumpEventQueue();
    final int before = scheduler.scheduled.length;
    gate.completeError(StateError('boom'));
    await pumpEventQueue();

    expect(reported, hasLength(1));
    expect(scheduler.scheduled, hasLength(before + 1), reason: 'sigue vivo');

    availabilityOf['track-55'] = Availability.available;
    publish();
    scheduler.fireLast();
    await pumpEventQueue();
    expect(rowOf('track-55'), Availability.available);
  });

  test('BUG-L2: un 403 no corta el sondeo para siempre', () async {
    controller.attachPolling();
    download('track-55');

    server.failWith = LibrarySavesErrorCode.forbidden;
    scheduler.fireLast();
    await pumpEventQueue();
    expect(scheduler.scheduled, hasLength(2), reason: 'se reprograma');

    server.failWith = null;
    availabilityOf['track-55'] = Availability.available;
    publish();
    scheduler.fireLast();
    await pumpEventQueue();
    expect(rowOf('track-55'), Availability.available);
  });

  test('las filas vivas en las dos páginas piden las dos, cada una con su '
      'cursor', () async {
    controller.attachPolling();
    download('track-3');
    download('track-55');

    scheduler.fireLast();
    await pumpEventQueue();

    expect(server.likedTracksCursors, <String?>[null, _secondPageCursor]);
  });

  test('un tick viejo no hace red: sólo cuenta el último', () async {
    controller.attachPolling();
    download('track-55');
    download('track-55');
    expect(scheduler.scheduled, hasLength(2));

    scheduler.fireAll();
    await pumpEventQueue();

    expect(server.likedTracksCursors, <String?>[_secondPageCursor]);
  });

  test('sin filas vivas no hay tick, ni al abrir ni al releer', () async {
    controller.attachPolling();
    await controller.reload();

    expect(scheduler.scheduled, isEmpty);
  });

  test('abrir la pantalla con filas vivas ya cargadas arma el primer tick', () {
    download('track-55');
    expect(scheduler.scheduled, isEmpty, reason: 'nadie mira la pantalla');

    controller.attachPolling();

    expect(scheduler.scheduled, hasLength(1));
  });

  test('salir de la pantalla: los ticks pendientes no hacen red', () async {
    controller.attachPolling();
    download('track-55');
    expect(scheduler.scheduled, hasLength(1));

    controller.detachPolling();
    scheduler.fireAll();
    await pumpEventQueue();

    expect(server.likedTracksCursors, isEmpty);
  });

  test('pausar la app: los ticks no hacen red; al reanudar se vuelve a '
      'pedir', () async {
    controller.attachPolling();
    download('track-55');

    controller.pausePolling();
    scheduler.fireAll();
    await pumpEventQueue();
    expect(server.likedTracksCursors, isEmpty);

    availabilityOf['track-55'] = Availability.downloading;
    publish();
    controller.resumePolling();
    await pumpEventQueue();

    expect(server.likedTracksCursors, <String?>[_secondPageCursor]);
    expect(rowOf('track-55'), Availability.downloading);
    expect(scheduler.scheduled.last.delay, kLivePollInterval);
  });

  test('un fallo del sondeo no tira la lista y se reintenta con espera '
      'creciente', () async {
    controller.attachPolling();
    download('track-55');

    server.failWith = LibrarySavesErrorCode.network;
    scheduler.fireLast();
    await pumpEventQueue();

    expect(rowOf('track-55'), Availability.queued);
    expect(container.read(likedSongsControllerProvider).entries, hasLength(60));
    expect(scheduler.scheduled.last.delay, kAlbumPollInterval);
  });

  test('una fila viva que el servidor ya no devuelve no mantiene el sondeo '
      'para siempre', () async {
    controller.attachPolling();
    download('track-55');
    // El like se quitó en otro dispositivo: la fila ya no está en su página.
    server.likedEntries = server.likedEntries
        .where((LikedTrackEntry e) => e.row.track.id != 'track-55')
        .toList();

    scheduler.fireLast();
    await pumpEventQueue();

    expect(scheduler.scheduled, hasLength(1), reason: 'no se reprograma');
  });

  test('la respuesta de Download de otra sesión no se aplica', () async {
    availabilityOf['track-3'] = Availability.notAvailable;
    publish();
    await controller.reload();
    final int generationOfA = controller.sessionGeneration;

    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs('user-b');
    await controller.reload();
    expect(rowOf('track-3'), Availability.notAvailable);

    controller.applyDownloadResult(
      'track-3',
      queuedDownloadResponse,
      sessionGeneration: generationOfA,
    );

    expect(rowOf('track-3'), Availability.notAvailable);
  });

  test('cerrar sesión reinicia el sondeo: nada queda armado', () async {
    controller.attachPolling();
    download('track-55');
    expect(scheduler.scheduled, hasLength(1));

    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs(null);
    scheduler.fireAll();
    await pumpEventQueue();

    expect(server.likedTracksCursors, isEmpty);
    expect(container.read(likedSongsControllerProvider).entries, isEmpty);
  });
}
