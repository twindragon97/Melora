/// Proveedores de las páginas externas de artista y álbum (M7 §3.1.1).
///
/// `FutureProvider.family` por `browse_id`: una página es una lectura puntual
/// sin estado propio, y `autoDispose` hace que reabrirla vuelva a pedirla (el
/// cupo del proveedor se lleva en el servidor, no se cachea aquí). Sin sesión
/// no hay servidor al que preguntar: se trata como `network`.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/external_page_repository.dart';
import '../data/api/search_responses.dart';
import 'session_controller.dart';

final externalArtistPageProvider = FutureProvider.autoDispose
    .family<ExternalPageResult<ExternalArtistPage>, String>((
      Ref ref,
      String browseId,
    ) async {
      final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
      if (baseUrl == null) {
        return const ExternalPageFailure<ExternalArtistPage>(
          ExternalPageError.network,
        );
      }
      return ref
          .read(externalPageRepositoryProvider)
          .artist(baseUrl: baseUrl, browseId: browseId);
    });

final externalGenrePageProvider = FutureProvider.autoDispose
    .family<ExternalPageResult<ExternalGenrePage>, String>((
      Ref ref,
      String genre,
    ) async {
      final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
      if (baseUrl == null) {
        return const ExternalPageFailure<ExternalGenrePage>(
          ExternalPageError.network,
        );
      }
      return ref
          .read(externalPageRepositoryProvider)
          .genre(baseUrl: baseUrl, genre: genre);
    });

final externalAlbumPageProvider = FutureProvider.autoDispose
    .family<ExternalPageResult<ExternalAlbumPage>, String>((
      Ref ref,
      String browseId,
    ) async {
      final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
      if (baseUrl == null) {
        return const ExternalPageFailure<ExternalAlbumPage>(
          ExternalPageError.network,
        );
      }
      return ref
          .read(externalPageRepositoryProvider)
          .album(baseUrl: baseUrl, browseId: browseId);
    });
