/// Proveedores de las páginas externas de artista, álbum y género (M7 §3.1.1).
///
/// `FutureProvider.family` por `browse_id`: una página es una lectura puntual
/// sin estado propio, y `autoDispose` hace que reabrirla vuelva a pedirla (el
/// cupo del proveedor se lleva en el servidor, no se cachea aquí). Sin sesión
/// no hay servidor al que preguntar: se trata como `network`.
///
/// Cuando una descarga externa llega a `available`, la página abierta se pide
/// otra vez, una, para que el servidor clasifique la fila como «On your
/// server». La recarga es silenciosa: la página no pasa por carga y, si falla
/// o llega vacía (el servidor responde 200 con `external.status` distinto de
/// `ok` cuando el proveedor está limitado), se queda la que había.
library;

import 'package:flutter/foundation.dart'
    show ErrorDescription, FlutterError, FlutterErrorDetails;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/album_page.dart';
import '../data/api/album_repository.dart';
import '../data/api/external_page_repository.dart';
import '../data/api/response_artworks.dart';
import '../data/api/search_responses.dart';
import '../domain/server_artwork.dart';
import 'app_language.dart';
import 'artwork_store.dart';
import 'library_saves_controller.dart';
import 'external_download_controller.dart'
    show externalDownloadCompletionsProvider;
import 'session_controller.dart';

/// Resultado de la recarga silenciosa, a la espera de que el proveedor se
/// reconstruya y lo entregue sin volver a pedirlo.
class _PrefetchedPage {
  Object? result;

  /// Usuario que pidió [result]: la página lleva datos suyos (`active_bulk`).
  String? requesterId;

  /// Recarga más reciente: la respuesta de una anterior se descarta.
  int latestRefresh = 0;
}

final _prefetchedPageProvider = Provider.autoDispose
    .family<_PrefetchedPage, String>(
      (Ref ref, String key) => _PrefetchedPage(),
    );

Future<ExternalPageResult<PageT>> _loadPage<PageT>(
  Ref ref,
  String key,
  Future<ExternalPageResult<PageT>> Function(String baseUrl) fetchPage,
  bool Function(PageT page) isUsable,
  List<ServerArtwork> Function(PageT page) artworksOf, {
  bool refreshOnDownloadCompletion = true,
}) async {
  // La página trae datos por usuario (`active_bulk`): con otro usuario se pide
  // de nuevo en vez de enseñarle los del anterior.
  final String? userId = ref.watch(
    sessionControllerProvider.select((s) => s.user?.id),
  );
  final _PrefetchedPage prefetched = ref.watch(_prefetchedPageProvider(key));
  // Toda página que llega, de la carga o de la recarga silenciosa, deja sus
  // carátulas en el almacén antes de que nadie la pinte.
  Future<ExternalPageResult<PageT>> fetch(String baseUrl) async {
    final String? requesterId = ref.read(sessionControllerProvider).user?.id;
    final ExternalPageResult<PageT> result = await fetchPage(baseUrl);
    if (result is ExternalPageSuccess<PageT>) {
      _pageRequester[result] = _Requester(requesterId);
    }
    // CF16: un `ref` invalidado sigue «montado» hasta su reconstrucción, que
    // bajo Flutter espera al siguiente frame. La sesión se lee en el momento: si
    // ya no es de quien pidió, la respuesta no fusiona carátulas en el almacén
    // del usuario que entra.
    if (ref.mounted &&
        ref.read(sessionControllerProvider).user?.id == requesterId &&
        result is ExternalPageSuccess<PageT>) {
      ref.read(artworkStoreProvider.notifier).mergeAll(artworksOf(result.page));
    }
    return result;
  }

  if (refreshOnDownloadCompletion) {
    ref.listen<int>(externalDownloadCompletionsProvider, (
      int? previous,
      int next,
    ) async {
      final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
      if (baseUrl == null) {
        return;
      }
      final int refresh = ++prefetched.latestRefresh;
      final String? requesterId = ref.read(sessionControllerProvider).user?.id;
      final ExternalPageResult<PageT> fresh;
      try {
        fresh = await fetch(baseUrl);
      } catch (error, stackTrace) {
        // Un defecto, no un fallo esperado (esos vuelven como valor): se informa
        // y la página se queda como estaba.
        FlutterError.reportError(
          FlutterErrorDetails(
            exception: error,
            stack: stackTrace,
            library: 'external_page_providers',
            context: ErrorDescription('while refreshing an external page'),
          ),
        );
        return;
      }
      if (ref.mounted &&
          refresh == prefetched.latestRefresh &&
          fresh is ExternalPageSuccess<PageT> &&
          isUsable(fresh.page)) {
        prefetched.result = fresh;
        prefetched.requesterId = requesterId;
        ref.invalidateSelf();
      }
    });
  }
  final Object? ready = prefetched.result;
  if (ready is ExternalPageResult<PageT>) {
    prefetched.result = null;
    // Con otro usuario dentro, la página precargada es de quien la pidió.
    if (prefetched.requesterId == userId) {
      return ready;
    }
  }
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  if (baseUrl == null) {
    return ExternalPageFailure<PageT>(ExternalPageError.network);
  }
  return fetch(baseUrl);
}

final externalArtistPageProvider = FutureProvider.autoDispose
    .family<ExternalPageResult<ExternalArtistPage>, String>(
      (Ref ref, String browseId) {
        // Observado: si cambia el idioma de la app, la página se pide otra vez.
        final String language = ref.watch(appLanguageProvider);
        return _loadPage<ExternalArtistPage>(
          ref,
          'artist:$browseId:$language',
          (String baseUrl) => ref
              .read(externalPageRepositoryProvider)
              .artist(baseUrl: baseUrl, browseId: browseId, language: language),
          (ExternalArtistPage page) => page.externalStatus == ExternalStatus.ok,
          artworksOfExternalArtistPage,
        );
      },
    );

final externalGenrePageProvider = FutureProvider.autoDispose
    .family<ExternalPageResult<ExternalGenrePage>, String>(
      (Ref ref, String genre) => _loadPage<ExternalGenrePage>(
        ref,
        'genre:$genre',
        (String baseUrl) => ref
            .read(externalPageRepositoryProvider)
            .genre(baseUrl: baseUrl, genre: genre),
        (ExternalGenrePage page) => page.externalStatus == ExternalStatus.ok,
        artworksOfExternalGenrePage,
      ),
    );

/// Vista única de álbum (`GET /albums/{ref}`). Como el álbum externo, no se
/// recarga al terminar una descarga: lo mantienen al día
/// `externalAlbumLiveRowsProvider` y el lote.
final albumPageProvider = FutureProvider.autoDispose
    .family<ExternalPageResult<AlbumPage>, String>(
      (Ref ref, String albumRef) => _loadPage<AlbumPage>(
        ref,
        'albumPage:$albumRef',
        (String baseUrl) => _readAlbumPage(ref, baseUrl, albumRef),
        (AlbumPage page) =>
            page.externalStatus == ExternalStatus.ok && page.album != null,
        artworksOfAlbumPage,
        refreshOnDownloadCompletion: false,
      ),
    );

/// Orden en que se pidieron las páginas de álbum: una pantalla compara el de la
/// página que le llega con el que había al aplicar una acción suya, para no
/// deshacerla con una página pedida antes (ui-feedback, regla 3).
int _albumPagesRequested = 0;
int get albumPagesRequested => _albumPagesRequested;

/// Quién pidió cada página que llegó con éxito. Riverpod conserva el valor
/// anterior cuando una lectura posterior lanza, y ese valor puede ser de otro
/// usuario.
final Expando<_Requester> _pageRequester = Expando<_Requester>('pageRequester');

class _Requester {
  const _Requester(this.userId);
  final String? userId;
}

/// Si [result] es de otro usuario que [userId]. Un valor que no pasó por el
/// proveedor (una prueba que lo sustituye) no se discute.
bool pageBelongsToOtherUser(
  ExternalPageResult<Object?> result,
  String? userId,
) {
  final _Requester? requester = _pageRequester[result];
  return requester != null && requester.userId != userId;
}

final Expando<int> _albumPageRequestOrder = Expando<int>('albumPageRequest');

/// Orden de petición de [page]; una página que no pasó por el proveedor se trata
/// como la más reciente.
int albumPageRequestOrder(AlbumPage page) =>
    _albumPageRequestOrder[page] ?? albumPagesRequested + 1;

/// Lee la página del álbum y deja lo que el servidor dice de «guardado» en los
/// overrides de guardados (D-195): un álbum quitado desde otro dispositivo se
/// ve quitado al releerlo. El billete se toma antes de enviar la petición, así
/// que un guardado en vuelo o posterior a la petición no se retira.
Future<ExternalPageResult<AlbumPage>> _readAlbumPage(
  Ref ref,
  String baseUrl,
  String albumRef,
) async {
  final LibrarySavesController saves = ref.read(
    librarySavesControllerProvider.notifier,
  );
  final ServerReadTicket ticket = saves.beginServerRead();
  final String? requesterId = ref.read(sessionControllerProvider).user?.id;
  final int order = ++_albumPagesRequested;
  final ExternalPageResult<AlbumPage> result = await ref
      .read(albumRepositoryProvider)
      .page(baseUrl: baseUrl, ref: albumRef);
  if (result is ExternalPageSuccess<AlbumPage>) {
    _albumPageRequestOrder[result.page] = order;
  }
  if (ref.mounted &&
      ref.read(sessionControllerProvider).user?.id == requesterId &&
      result is ExternalPageSuccess<AlbumPage>) {
    final AlbumPage page = result.page;
    final AlbumPageHeader? header = page.album;
    if (page.externalStatus == ExternalStatus.ok && header != null) {
      final String? browseId = header.browseId;
      final String? albumId = header.albumId;
      if (header.canonicalRef.startsWith('ytm:') && browseId != null) {
        saves.adoptServerSavedExternalAlbums(<String, bool>{
          browseId: page.isSaved,
        }, ticket);
      } else if (albumId != null) {
        saves.adoptServerSavedAlbums(<String, bool>{
          albumId: page.isSaved,
        }, ticket);
      }
    }
  }
  return result;
}
