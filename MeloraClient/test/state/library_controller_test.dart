// Pruebas de `LibraryController` (bloque B3a): like sin efectos
// colaterales de descarga (D-38) y contadores del usuario (D-03). Las
// playlists viven en `PlaylistsController` desde M9.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/state/library_controller.dart';

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  LibraryController controller() =>
      container.read(libraryControllerProvider.notifier);

  group('toggleLike (D-38)', () {
    test('alterna el like sin tocar ningún otro dato de la biblioteca', () {
      const String trackId = 'track-hells-bells';
      expect(
        container.read(libraryControllerProvider).likedTrackIds,
        isNot(contains(trackId)),
      );

      controller().toggleLike(trackId);
      LibraryState state = container.read(libraryControllerProvider);
      expect(state.likedTrackIds, contains(trackId));
      // El resto del estado (playlists, álbumes, artistas, historial) no
      // cambia: un like nunca dispara nada más.
      expect(state.savedAlbumIds, isEmpty);

      controller().toggleLike(trackId);
      state = container.read(libraryControllerProvider);
      expect(state.likedTrackIds, isNot(contains(trackId)));
    });
  });

  group('contadores del usuario (D-03, D-166)', () {
    test('arrancan en 0 y sin semilla, no con cifras de la instancia', () {
      expect(controller().likedTrackCount, 0);
      expect(controller().savedAlbumCount, 0);
      expect(controller().followedArtistCount, 0);
      final LibraryState state = container.read(libraryControllerProvider);
      expect(state.recentlyAdded, isEmpty);
    });
  });
}
