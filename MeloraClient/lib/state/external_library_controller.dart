/// Listas externas de la biblioteca (M10 C18, `m10-external-library.md` §7.5,
/// §7.13) y su fusión con las del catálogo.
///
/// Mismo patrón que `FollowedArtistsController` y `SavedAlbumsController`:
/// todas las páginas, relectura al abrir el índice, y la pantalla filtra por el
/// override vivo de `LibrarySavesController`, de modo que dejar de seguir saca
/// la tarjeta al momento y, si la escritura falla, vuelve sola.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/library_saves_repository.dart';
import '../data/api/response_artworks.dart';
import 'artwork_store.dart';
import 'followed_artists_controller.dart';
import 'library_saves_controller.dart';
import 'saved_albums_controller.dart';
import 'session_controller.dart';

class FollowedExternalArtistsState {
  const FollowedExternalArtistsState({
    this.entries = const <ExternalFollowedArtistEntry>[],
    this.hasLoaded = false,
    this.isLoading = false,
    this.error,
  });

  final List<ExternalFollowedArtistEntry> entries;
  final bool hasLoaded;
  final bool isLoading;
  final LibrarySavesErrorCode? error;
}

class SavedExternalAlbumsState {
  const SavedExternalAlbumsState({
    this.entries = const <ExternalSavedAlbumEntry>[],
    this.hasLoaded = false,
    this.isLoading = false,
    this.error,
  });

  final List<ExternalSavedAlbumEntry> entries;
  final bool hasLoaded;
  final bool isLoading;
  final LibrarySavesErrorCode? error;
}

class FollowedExternalArtistsController
    extends Notifier<FollowedExternalArtistsState> {
  /// Sube al cambiar de usuario y con cada relectura.
  int _generation = 0;

  @override
  FollowedExternalArtistsState build() {
    // Invalidar no crea un `Notifier` nuevo: ver `FollowedArtistsController`.
    ref.onDispose(() => _generation++);
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      if (previous?.user?.id != next.user?.id) {
        _generation++;
        state = const FollowedExternalArtistsState();
      }
    });
    return const FollowedExternalArtistsState();
  }

  Future<void> reload() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final int generation = ++_generation;
    if (baseUrl == null) {
      state = const FollowedExternalArtistsState(hasLoaded: true);
      return;
    }
    final LibrarySavesRepository repository = ref.read(
      librarySavesRepositoryProvider,
    );
    state = FollowedExternalArtistsState(
      entries: state.entries,
      hasLoaded: state.hasLoaded,
      isLoading: true,
    );
    String? cursor;
    bool isFirstPage = true;
    final PageCursorGuard cursorGuard = PageCursorGuard();
    do {
      final ServerReadTicket ticket = ref
          .read(librarySavesControllerProvider.notifier)
          .beginServerRead();
      final LibrarySavesResult<LibraryPage<ExternalFollowedArtistEntry>>
      result = await repository.followedExternalArtists(
        baseUrl: baseUrl,
        cursor: cursor,
      );
      if (!ref.mounted || generation != _generation) {
        return;
      }
      switch (result) {
        case LibrarySavesFailure(:final code):
          state = FollowedExternalArtistsState(
            entries: state.entries,
            hasLoaded: state.hasLoaded,
            error: code,
          );
          return;
        case LibrarySavesSuccess(:final value):
          ref
              .read(artworkStoreProvider.notifier)
              .mergeAll(artworksOfFollowedExternalArtists(value.items));
          ref
              .read(librarySavesControllerProvider.notifier)
              .adoptServerFollowedExternalArtists(<String, bool>{
                for (final ExternalFollowedArtistEntry entry in value.items)
                  entry.artist.browseId: true,
              }, ticket);
          final String? nextCursor = value.nextCursor;
          final bool isStuck =
              nextCursor != null && !cursorGuard.admits(nextCursor);
          cursor = isStuck ? null : nextCursor;
          state = FollowedExternalArtistsState(
            entries: <ExternalFollowedArtistEntry>[
              if (!isFirstPage) ...state.entries,
              ...value.items,
            ],
            hasLoaded: true,
            isLoading: cursor != null,
            error: isStuck ? LibrarySavesErrorCode.invalidResponse : null,
          );
          isFirstPage = false;
      }
    } while (cursor != null);
  }
}

class SavedExternalAlbumsController extends Notifier<SavedExternalAlbumsState> {
  int _generation = 0;

  @override
  SavedExternalAlbumsState build() {
    ref.onDispose(() => _generation++);
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      if (previous?.user?.id != next.user?.id) {
        _generation++;
        state = const SavedExternalAlbumsState();
      }
    });
    return const SavedExternalAlbumsState();
  }

  Future<void> reload() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final int generation = ++_generation;
    if (baseUrl == null) {
      state = const SavedExternalAlbumsState(hasLoaded: true);
      return;
    }
    final LibrarySavesRepository repository = ref.read(
      librarySavesRepositoryProvider,
    );
    state = SavedExternalAlbumsState(
      entries: state.entries,
      hasLoaded: state.hasLoaded,
      isLoading: true,
    );
    String? cursor;
    bool isFirstPage = true;
    final PageCursorGuard cursorGuard = PageCursorGuard();
    do {
      final ServerReadTicket ticket = ref
          .read(librarySavesControllerProvider.notifier)
          .beginServerRead();
      final LibrarySavesResult<LibraryPage<ExternalSavedAlbumEntry>> result =
          await repository.savedExternalAlbums(
            baseUrl: baseUrl,
            cursor: cursor,
          );
      if (!ref.mounted || generation != _generation) {
        return;
      }
      switch (result) {
        case LibrarySavesFailure(:final code):
          state = SavedExternalAlbumsState(
            entries: state.entries,
            hasLoaded: state.hasLoaded,
            error: code,
          );
          return;
        case LibrarySavesSuccess(:final value):
          ref
              .read(artworkStoreProvider.notifier)
              .mergeAll(artworksOfSavedExternalAlbums(value.items));
          ref
              .read(librarySavesControllerProvider.notifier)
              .adoptServerSavedExternalAlbums(<String, bool>{
                for (final ExternalSavedAlbumEntry entry in value.items)
                  entry.album.browseId: true,
              }, ticket);
          final String? nextCursor = value.nextCursor;
          final bool isStuck =
              nextCursor != null && !cursorGuard.admits(nextCursor);
          cursor = isStuck ? null : nextCursor;
          state = SavedExternalAlbumsState(
            entries: <ExternalSavedAlbumEntry>[
              if (!isFirstPage) ...state.entries,
              ...value.items,
            ],
            hasLoaded: true,
            isLoading: cursor != null,
            error: isStuck ? LibrarySavesErrorCode.invalidResponse : null,
          );
          isFirstPage = false;
      }
    } while (cursor != null);
  }
}

final NotifierProvider<
  FollowedExternalArtistsController,
  FollowedExternalArtistsState
>
followedExternalArtistsControllerProvider =
    NotifierProvider<
      FollowedExternalArtistsController,
      FollowedExternalArtistsState
    >(FollowedExternalArtistsController.new);

final NotifierProvider<SavedExternalAlbumsController, SavedExternalAlbumsState>
savedExternalAlbumsControllerProvider =
    NotifierProvider<SavedExternalAlbumsController, SavedExternalAlbumsState>(
      SavedExternalAlbumsController.new,
    );

/// Una tarjeta de Library → Artists (D-205). [browseId] != null ⇒ abre la
/// página viva de YouTube Music; si no, la del catálogo ([catalogArtistId]).
/// Una pareja (catálogo + externo) trae los dos ids y abre la página viva.
class LibraryArtistItem {
  const LibraryArtistItem({
    required this.name,
    required this.followedAt,
    this.catalogArtistId,
    this.browseId,
    this.catalogEntry,
    this.artworkId,
  });

  final String name;

  /// Para «Recientes»: la más reciente de las dos en una pareja.
  final DateTime followedAt;
  final String? catalogArtistId;
  final String? browseId;

  /// La fila del catálogo (imagen, nº de álbumes), si hay.
  final FollowedArtistEntry? catalogEntry;

  /// Carátula del servidor (la del catálogo o, si no hay, la del canal
  /// externo); `null` si ninguna trae `artwork`: iniciales.
  final String? artworkId;

  bool get opensLivePage => browseId != null;
}

/// Una tarjeta de Library → Albums: del catálogo o externa (§7.13, sin
/// deduplicar entre ambas).
sealed class LibraryAlbumItem {
  const LibraryAlbumItem(this.savedAt);

  final DateTime savedAt;

  String get title;

  /// `null` si el proveedor no dio el artista de un álbum externo (§7.13).
  String? get artistName;

  /// `null` si la respuesta no trae `artwork`: iniciales.
  String? get artworkId;

  /// Si lo hay, la tarjeta abre la página externa del álbum (con su caja de
  /// descarga) y no la del catálogo.
  String? get browseId;
}

class CatalogLibraryAlbum extends LibraryAlbumItem {
  CatalogLibraryAlbum(this.entry) : super(entry.savedAt);

  final SavedAlbumEntry entry;

  @override
  String? get browseId => entry.album.browseId;

  @override
  String get title => entry.album.title;

  @override
  String? get artistName => entry.album.primaryArtist.name;

  @override
  String? get artworkId => entry.album.artwork?.artworkId;
}

class ExternalLibraryAlbum extends LibraryAlbumItem {
  ExternalLibraryAlbum(this.entry) : super(entry.savedAt);

  final ExternalSavedAlbumEntry entry;

  @override
  String? get browseId => entry.album.browseId;

  @override
  String get title => entry.album.title;

  @override
  String? get artistName => entry.album.artistName;

  @override
  String? get artworkId => entry.album.artwork?.artworkId;
}

/// Fusiona los artistas seguidos (D-205), más reciente primero. Los externos
/// que resuelven al mismo `catalogArtistId` son una sola identidad (como cuenta
/// el resumen del servidor) y, si el catálogo también la sigue, se funden con
/// ella en una tarjeta: nombre del catálogo, abre la página viva del canal
/// seguido más recientemente. Sin pareja en el catálogo, el nombre es el de ese
/// canal. Los overrides mandan: si cualquiera de los dos lados se ha dejado de
/// seguir, la identidad entera desaparece (el servidor borra las dos
/// relaciones a la vez).
List<LibraryArtistItem> mergeLibraryArtists({
  required List<FollowedArtistEntry> catalog,
  required List<ExternalFollowedArtistEntry> external,
  required LibrarySavesState saves,
}) {
  final Map<String, bool> externalOverrides =
      saves.followedExternalArtistOverrides;

  // Los overrides del catálogo se leen del mapa, no de la lista: la identidad
  // puede dejar de seguirse desde la página de un artista que la lista del
  // catálogo no contiene (solo la seguía el canal externo).
  final Set<String> unfollowedCatalogIds = <String>{
    for (final MapEntry<String, bool> override
        in saves.followedArtistOverrides.entries)
      if (!override.value) override.key,
    for (final ExternalFollowedArtistEntry entry in external)
      if (externalOverrides[entry.artist.browseId] == false &&
          entry.artist.catalogArtistId != null)
        entry.artist.catalogArtistId!,
  };
  final Set<String> catalogIds = <String>{
    for (final FollowedArtistEntry row in catalog) row.artist.id,
  };

  final List<ExternalFollowedArtistEntry> activeExternal =
      <ExternalFollowedArtistEntry>[
        for (final ExternalFollowedArtistEntry entry in external)
          if (externalOverrides[entry.artist.browseId] != false &&
              !unfollowedCatalogIds.contains(entry.artist.catalogArtistId))
            entry,
      ];
  final Map<String, ExternalFollowedArtistEntry> latestByCatalogId =
      <String, ExternalFollowedArtistEntry>{};
  for (final ExternalFollowedArtistEntry entry in activeExternal) {
    final String? catalogId = entry.artist.catalogArtistId;
    if (catalogId == null) {
      continue;
    }
    final ExternalFollowedArtistEntry? current = latestByCatalogId[catalogId];
    if (current == null || entry.followedAt.isAfter(current.followedAt)) {
      latestByCatalogId[catalogId] = entry;
    }
  }

  final List<LibraryArtistItem> items = <LibraryArtistItem>[];
  for (final ExternalFollowedArtistEntry entry in activeExternal) {
    final String? catalogId = entry.artist.catalogArtistId;
    final bool isRepresentative =
        catalogId == null || identical(latestByCatalogId[catalogId], entry);
    if (!isRepresentative ||
        (catalogId != null && catalogIds.contains(catalogId))) {
      continue;
    }
    items.add(
      LibraryArtistItem(
        name: entry.artist.name,
        followedAt: entry.followedAt,
        catalogArtistId: catalogId,
        browseId: entry.artist.browseId,
        artworkId: entry.artist.artwork?.artworkId,
      ),
    );
  }
  for (final FollowedArtistEntry entry in catalog) {
    if (unfollowedCatalogIds.contains(entry.artist.id)) {
      continue;
    }
    final ExternalFollowedArtistEntry? pair =
        latestByCatalogId[entry.artist.id];
    items.add(
      LibraryArtistItem(
        name: entry.artist.name,
        followedAt: pair != null && pair.followedAt.isAfter(entry.followedAt)
            ? pair.followedAt
            : entry.followedAt,
        catalogArtistId: entry.artist.id,
        browseId: pair?.artist.browseId,
        catalogEntry: entry,
        artworkId:
            entry.artist.artwork?.artworkId ?? pair?.artist.artwork?.artworkId,
      ),
    );
  }
  return _newestFirst(items, (LibraryArtistItem item) => item.followedAt);
}

/// Álbumes del catálogo y externos juntos, el guardado más reciente primero.
List<LibraryAlbumItem> mergeLibraryAlbums({
  required List<SavedAlbumEntry> catalog,
  required List<ExternalSavedAlbumEntry> external,
  required LibrarySavesState saves,
}) {
  // Un álbum ya guardado como copia del servidor no se repite como atajo
  // externo antiguo durante la transición.
  final Set<String> copiedBrowseIds = <String>{
    for (final SavedAlbumEntry entry in catalog)
      if (entry.album.browseId != null) entry.album.browseId!,
  };
  final List<LibraryAlbumItem> items = <LibraryAlbumItem>[
    for (final SavedAlbumEntry entry in catalog)
      if (saves.savedAlbumOverrides[entry.album.id] != false)
        CatalogLibraryAlbum(entry),
    for (final ExternalSavedAlbumEntry entry in external)
      if (!copiedBrowseIds.contains(entry.album.browseId) &&
          saves.savedExternalAlbumOverrides[entry.album.browseId] != false)
        ExternalLibraryAlbum(entry),
  ];
  return _newestFirst(items, (LibraryAlbumItem item) => item.savedAt);
}

/// `List.sort` no es estable: con fechas iguales el empate se resuelve por el
/// orden recibido, para que las tarjetas no bailen entre reconstrucciones.
List<T> _newestFirst<T>(List<T> items, DateTime Function(T item) dateOf) {
  final List<(int, T)> indexed = items.indexed.toList();
  indexed.sort(((int, T) a, (int, T) b) {
    final int byDate = dateOf(b.$2).compareTo(dateOf(a.$2));
    return byDate != 0 ? byDate : a.$1.compareTo(b.$1);
  });
  return <T>[for (final (int, T) pair in indexed) pair.$2];
}

final Provider<List<LibraryArtistItem>> libraryArtistsProvider =
    Provider<List<LibraryArtistItem>>(
      (Ref ref) => mergeLibraryArtists(
        catalog: ref.watch(followedArtistsControllerProvider).entries,
        external: ref.watch(followedExternalArtistsControllerProvider).entries,
        saves: ref.watch(librarySavesControllerProvider),
      ),
    );

final Provider<List<LibraryAlbumItem>> libraryAlbumsProvider =
    Provider<List<LibraryAlbumItem>>(
      (Ref ref) => mergeLibraryAlbums(
        catalog: ref.watch(savedAlbumsControllerProvider).entries,
        external: ref.watch(savedExternalAlbumsControllerProvider).entries,
        saves: ref.watch(librarySavesControllerProvider),
      ),
    );

/// Si una lista fusionada ya se puede pintar. Una mitad que falló cuenta como
/// resuelta: si la otra se leyó, se pinta su lista y el error sale como aviso
/// con reintento (que relee las dos). Solo si fallan las dos (o una falla y la
/// otra aún no ha vuelto) queda `hasLoaded == false` con el error a la vista.
class LibraryListStatus {
  const LibraryListStatus({required this.hasLoaded, required this.error});

  final bool hasLoaded;
  final LibrarySavesErrorCode? error;
}

bool _canPaintMergedList({
  required bool catalogLoaded,
  required LibrarySavesErrorCode? catalogError,
  required bool externalLoaded,
  required LibrarySavesErrorCode? externalError,
}) {
  final bool isCatalogSettled = catalogLoaded || catalogError != null;
  final bool isExternalSettled = externalLoaded || externalError != null;
  return isCatalogSettled &&
      isExternalSettled &&
      (catalogLoaded || externalLoaded);
}

final Provider<LibraryListStatus> libraryArtistsStatusProvider =
    Provider<LibraryListStatus>((Ref ref) {
      final FollowedArtistsState catalog = ref.watch(
        followedArtistsControllerProvider,
      );
      final FollowedExternalArtistsState external = ref.watch(
        followedExternalArtistsControllerProvider,
      );
      return LibraryListStatus(
        hasLoaded: _canPaintMergedList(
          catalogLoaded: catalog.hasLoaded,
          catalogError: catalog.error,
          externalLoaded: external.hasLoaded,
          externalError: external.error,
        ),
        error: catalog.error ?? external.error,
      );
    });

final Provider<LibraryListStatus> libraryAlbumsStatusProvider =
    Provider<LibraryListStatus>((Ref ref) {
      final SavedAlbumsState catalog = ref.watch(savedAlbumsControllerProvider);
      final SavedExternalAlbumsState external = ref.watch(
        savedExternalAlbumsControllerProvider,
      );
      return LibraryListStatus(
        hasLoaded: _canPaintMergedList(
          catalogLoaded: catalog.hasLoaded,
          catalogError: catalog.error,
          externalLoaded: external.hasLoaded,
          externalError: external.error,
        ),
        error: catalog.error ?? external.error,
      );
    });
