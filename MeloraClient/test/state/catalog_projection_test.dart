// Pruebas de `CatalogController` (bloque B3a): el test más importante de
// este bloque, la proyección de privacidad de D-83 aplicada a
// `buildTrackListItems`/`buildTrackList`.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/catalog_controller.dart';

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  CatalogController controller() =>
      container.read(catalogControllerProvider.notifier);

  group('proyección de privacidad (D-83 §1)', () {
    test(
      'track-fade-to-black (solicitada solo por marta) se ve notAvailable '
      'y SIN DownloadProgress desde joel',
      () {
        final List<TrackListItem> items = controller().buildTrackListItems(
          trackIds: const <String>['track-fade-to-black'],
          viewerUserId: 'joel',
          viewerPermissions: rolePermissions[Role.listener]!,
          likedTrackIds: const <String>{},
        );

        expect(items, hasLength(1));
        expect(items.single.availability, Availability.notAvailable);
        expect(items.single.downloadProgress, isNull);
      },
    );

    test(
      'la misma pista se ve downloading CON progreso para un usuario con '
      'downloadsManage',
      () {
        final List<TrackListItem> items = controller().buildTrackListItems(
          trackIds: const <String>['track-fade-to-black'],
          viewerUserId: 'joel',
          viewerPermissions: rolePermissions[Role.admin]!,
          likedTrackIds: const <String>{},
        );

        expect(items.single.availability, Availability.downloading);
        expect(items.single.downloadProgress, isNotNull);
        expect(items.single.downloadProgress!.percent, isNotNull);
      },
    );

    test(
      'track-stairway-to-heaven (solicitada por joel) se ve downloading '
      'con progreso desde joel, sin permisos especiales',
      () {
        final List<TrackListItem> items = controller().buildTrackListItems(
          trackIds: const <String>['track-stairway-to-heaven'],
          viewerUserId: 'joel',
          viewerPermissions: rolePermissions[Role.listener]!,
          likedTrackIds: const <String>{},
        );

        expect(items.single.availability, Availability.downloading);
        expect(items.single.downloadProgress, isNotNull);
      },
    );

    test(
      'el resumen agregado se calcula sobre los estados PROYECTADOS, no '
      'sobre la disponibilidad global',
      () {
        final TrackList list = controller().buildTrackList(
          id: 'demo-list',
          kind: TrackListKind.searchResults,
          title: 'Demo',
          trackIds: const <String>[
            'track-fade-to-black', // downloading global, oculta para joel.
            'track-stairway-to-heaven', // downloading, visible para joel.
            'track-back-in-black', // available.
          ],
          viewerUserId: 'joel',
          viewerPermissions: rolePermissions[Role.listener]!,
          likedTrackIds: const <String>{},
        );

        expect(list.summary.total, 3);
        // Solo una pista muestra downloading en el resumen: la ajena se
        // proyecta como notAvailable y no debe contarse como downloading.
        expect(list.summary.downloading, 1);
        expect(list.summary.available, 1);

        final TrackListItem hidden = list.items.firstWhere(
          (TrackListItem item) => item.track.id == 'track-fade-to-black',
        );
        expect(hidden.availability, Availability.notAvailable);
        expect(hidden.downloadProgress, isNull);
      },
    );

    test('los likes del usuario se reflejan en el Track proyectado', () {
      final List<TrackListItem> items = controller().buildTrackListItems(
        trackIds: const <String>['track-back-in-black'],
        viewerUserId: 'joel',
        viewerPermissions: rolePermissions[Role.listener]!,
        likedTrackIds: const <String>{'track-back-in-black'},
      );

      expect(items.single.track.isLiked, isTrue);
      expect(items.single.availableActions, contains(TrackAction.unlike));
    });

    test('solo la pista en reproducción tiene un playbackState distinto de idle', () {
      final List<TrackListItem> items = controller().buildTrackListItems(
        trackIds: const <String>['track-back-in-black', 'track-hells-bells'],
        viewerUserId: 'joel',
        viewerPermissions: rolePermissions[Role.listener]!,
        likedTrackIds: const <String>{},
        nowPlayingTrackId: 'track-back-in-black',
        nowPlayingState: PlaybackState.playing,
      );

      final TrackListItem playing = items.firstWhere(
        (TrackListItem item) => item.track.id == 'track-back-in-black',
      );
      final TrackListItem idle = items.firstWhere(
        (TrackListItem item) => item.track.id == 'track-hells-bells',
      );
      expect(playing.playbackState, PlaybackState.playing);
      expect(idle.playbackState, PlaybackState.idle);
    });
  });
}
