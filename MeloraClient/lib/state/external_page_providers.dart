/// Proveedores de las páginas externas de artista, álbum y género (M7 §3.1.1).
///
/// `FutureProvider.family` por `browse_id`: una página es una lectura puntual
/// sin estado propio, y `autoDispose` hace que reabrirla vuelva a pedirla (el
/// cupo del proveedor se lleva en el servidor, no se cachea aquí). Sin sesión
/// no hay servidor al que preguntar: se trata como `network`.
///
/// Cuando una descarga externa llega a `available`, la página abierta se pide
/// otra vez, una, para que el servidor clasifique la fila como «On your
/// server». La recarga es silenciosa: la página no pasa por carga y, si falla,
/// se queda la que había.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/external_page_repository.dart';
import '../data/api/search_responses.dart';
import 'external_download_controller.dart'
    show externalDownloadCompletionsProvider;
import 'session_controller.dart';

/// Resultado de la recarga silenciosa, a la espera de que el proveedor se
/// reconstruya y lo entregue sin volver a pedirlo.
class _PrefetchedPage {
  Object? result;
}

final _prefetchedPageProvider = Provider.autoDispose
    .family<_PrefetchedPage, String>(
      (Ref ref, String key) => _PrefetchedPage(),
    );

Future<ExternalPageResult<PageT>> _loadPage<PageT>(
  Ref ref,
  String key,
  Future<ExternalPageResult<PageT>> Function(String baseUrl) fetch,
) async {
  final _PrefetchedPage prefetched = ref.watch(_prefetchedPageProvider(key));
  ref.listen<int>(externalDownloadCompletionsProvider, (
    int? previous,
    int next,
  ) async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    final ExternalPageResult<PageT> fresh = await fetch(baseUrl);
    if (ref.mounted && fresh is ExternalPageSuccess<PageT>) {
      prefetched.result = fresh;
      ref.invalidateSelf();
    }
  });
  final Object? ready = prefetched.result;
  if (ready is ExternalPageResult<PageT>) {
    prefetched.result = null;
    return ready;
  }
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  if (baseUrl == null) {
    return ExternalPageFailure<PageT>(ExternalPageError.network);
  }
  return fetch(baseUrl);
}

final externalArtistPageProvider = FutureProvider.autoDispose
    .family<ExternalPageResult<ExternalArtistPage>, String>(
      (Ref ref, String browseId) => _loadPage<ExternalArtistPage>(
        ref,
        'artist:$browseId',
        (String baseUrl) => ref
            .read(externalPageRepositoryProvider)
            .artist(baseUrl: baseUrl, browseId: browseId),
      ),
    );

final externalGenrePageProvider = FutureProvider.autoDispose
    .family<ExternalPageResult<ExternalGenrePage>, String>(
      (Ref ref, String genre) => _loadPage<ExternalGenrePage>(
        ref,
        'genre:$genre',
        (String baseUrl) => ref
            .read(externalPageRepositoryProvider)
            .genre(baseUrl: baseUrl, genre: genre),
      ),
    );

final externalAlbumPageProvider = FutureProvider.autoDispose
    .family<ExternalPageResult<ExternalAlbumPage>, String>(
      (Ref ref, String browseId) => _loadPage<ExternalAlbumPage>(
        ref,
        'album:$browseId',
        (String baseUrl) => ref
            .read(externalPageRepositoryProvider)
            .album(baseUrl: baseUrl, browseId: browseId),
      ),
    );
