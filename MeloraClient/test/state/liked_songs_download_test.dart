// M10 C7: la descarga se ve en vivo dentro de Liked Songs, como en las
// playlists tras la prueba del owner de M9.
//
// Fija: Download toca todas las entradas de la pista y la respuesta de otra
// sesión no se aplica. El curso posterior de la descarga lo superpone el
// almacén del canal (M19 C8a): `test/widget/list_store_overlay_test.dart`.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';

/// 60 pistas con el tamaño de página del doble (50): dos páginas.
const int _trackCount = 60;

void main() {
  late FakeLibrarySavesRepository server;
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
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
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
}
