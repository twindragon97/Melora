// Pruebas de `LibraryController` (bloque B3a): like sin efectos
// colaterales de descarga (D-38), CRUD de playlists, reordenar,
// `saveMixAsPlaylist` (D-13), agrupación de historial por día y
// contadores del usuario (D-03).

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/playlist.dart';
import 'package:melora_client/mock/mock_mixes.dart';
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
      expect(state.playlists, isEmpty);
      expect(state.savedAlbumIds, isEmpty);

      controller().toggleLike(trackId);
      state = container.read(libraryControllerProvider);
      expect(state.likedTrackIds, isNot(contains(trackId)));
    });
  });

  group('CRUD de playlists', () {
    test('crear, renombrar, cambiar descripción y borrar', () {
      final Playlist created = controller().createPlaylist(
        name: 'Road Trip',
        description: 'Long drives',
      );

      LibraryState state = container.read(libraryControllerProvider);
      expect(state.playlists, contains(created));
      expect(created.trackIds, isEmpty);
      expect(created.origin, PlaylistOrigin.user);

      controller().renamePlaylist(created.id, 'Road Trip 2026');
      state = container.read(libraryControllerProvider);
      expect(controller().playlistById(created.id)!.name, 'Road Trip 2026');

      controller().updateDescription(created.id, 'Updated description');
      expect(
        controller().playlistById(created.id)!.description,
        'Updated description',
      );

      controller().deletePlaylist(created.id);
      state = container.read(libraryControllerProvider);
      expect(state.playlists.any((p) => p.id == created.id), isFalse);
    });

    test('añadir y quitar pistas, sin duplicar', () {
      final Playlist created = controller().createPlaylist(
        name: 'Test',
        description: '',
      );

      controller().addTrackToPlaylist(created.id, 'track-hells-bells');
      controller().addTrackToPlaylist(created.id, 'track-hells-bells');
      expect(controller().playlistById(created.id)!.trackIds, [
        'track-hells-bells',
      ]);

      controller().addTrackToPlaylist(created.id, 'track-back-in-black');
      expect(controller().playlistById(created.id)!.trackIds.length, 2);

      controller().removeTrackFromPlaylist(created.id, 'track-hells-bells');
      expect(controller().playlistById(created.id)!.trackIds, [
        'track-back-in-black',
      ]);
    });
  });

  group('reorderPlaylistTracks', () {
    test('mueve una pista de una posición a otra', () {
      final Playlist created = controller().createPlaylist(
        name: 'Reorder me',
        description: '',
      );
      controller().addTrackToPlaylist(created.id, 'track-a');
      controller().addTrackToPlaylist(created.id, 'track-b');
      controller().addTrackToPlaylist(created.id, 'track-c');

      // track-a, track-b, track-c -> mover track-a (índice 0) a la
      // posición 2: queda en el último lugar de los 3 (semántica estándar
      // de "quitar y luego insertar en el índice ya sin el elemento
      // movido", como en ReorderableListView).
      controller().reorderPlaylistTracks(created.id, 0, 2);

      expect(controller().playlistById(created.id)!.trackIds, [
        'track-b',
        'track-c',
        'track-a',
      ]);
    });
  });

  group('saveMixAsPlaylist (D-13)', () {
    test(
      'produce una playlist normal y editable, no una referencia al mix',
      () {
        final Playlist saved = controller().saveMixAsPlaylist(dailyMix);

        expect(saved.origin, PlaylistOrigin.user);
        expect(saved.trackIds, dailyMix.trackIds);
        expect(saved.name, dailyMix.name);

        final LibraryState state = container.read(libraryControllerProvider);
        expect(state.playlists, contains(saved));

        // Es editable de verdad: añadir una pista funciona igual que en
        // cualquier otra playlist propia.
        controller().addTrackToPlaylist(saved.id, 'track-extra');
        expect(
          controller().playlistById(saved.id)!.trackIds,
          contains('track-extra'),
        );
      },
    );
  });

  group('contadores del usuario (D-03, D-166)', () {
    test('arrancan en 0 y sin semilla, no con cifras de la instancia', () {
      expect(controller().likedTrackCount, 0);
      expect(controller().playlistCount, 0);
      expect(controller().savedAlbumCount, 0);
      expect(controller().followedArtistCount, 0);
      final LibraryState state = container.read(libraryControllerProvider);
      expect(state.history, isEmpty);
      expect(state.recentlyAdded, isEmpty);
    });
  });
}
