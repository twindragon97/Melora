/// Proveedores de mixes y recomendaciones. Se refrescan con
/// `ref.invalidate`; el evento en tiempo real lo atiende `personalization_sync.dart`.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/auth_repository.dart' show sessionDioProvider;
import '../data/api/mixes_repository.dart';
import '../data/api/response_artworks.dart';
import '../domain/server_artwork.dart';
import 'artwork_store.dart';
import 'session_controller.dart';

final Provider<MixesRepository> mixesRepositoryProvider =
    Provider<MixesRepository>((Ref ref) {
      return DioMixesRepository(ref.watch(sessionDioProvider));
    });

T _unwrap<T>(MixesResult<T> result) => switch (result) {
  MixesSuccess<T>(:final T value) => value,
  MixesFailure<T>(:final MixesErrorCode code) => throw MixesLoadException(code),
};

/// Funde las carátulas de una respuesta sólo si sigue siendo de la sesión que la
/// pidió: `ref.mounted` no basta entre una invalidación y la
/// reconstrucción, y [epoch] (leída antes del `await`) detecta el cierre de
/// sesión. Un Ref sustituido devuelve el valor sin tocar el almacén.
void _mergeIfCurrent(Ref ref, int epoch, Iterable<ServerArtwork> artworks) {
  if (!ref.mounted) {
    return;
  }
  ref.read(artworkStoreProvider.notifier).mergeAllIfEpoch(epoch, artworks);
}

/// Url del servidor, observando sólo (url, usuario): `SessionState` cambia con
/// cada rotación de token y cada carga de sesiones activas, y eso no debe
/// relanzar las peticiones. El usuario sí cuenta: si otro entra en el mismo
/// servidor, los datos del anterior no pueden quedarse.
String? _watchSessionServerUrl(Ref ref) {
  final (String?, String?) scope = ref.watch(
    sessionControllerProvider.select(
      (SessionState state) => (state.server?.url, state.user?.id),
    ),
  );
  return scope.$1;
}

/// Sin sesión no hay servidor: vacío, sin error.
///
/// Sin reintento automático de Riverpod: Home reintenta una carga fallida al
/// volver a ser visible, y un temporizador propio sólo dejaría trabajo en
/// segundo plano.
final FutureProvider<List<MixSummary>> mixesProvider =
    FutureProvider<List<MixSummary>>((Ref ref) async {
      final String? baseUrl = _watchSessionServerUrl(ref);
      if (baseUrl == null) {
        return const <MixSummary>[];
      }
      final int epoch = ref.read(artworkStoreProvider.notifier).epoch;
      final List<MixSummary> mixes = _unwrap(
        await ref.watch(mixesRepositoryProvider).listMixes(baseUrl: baseUrl),
      );
      _mergeIfCurrent(ref, epoch, artworksOfMixSummaries(mixes));
      return mixes;
    }, retry: (_, _) => null);

/// Sin reintento automático: un `404` no se arregla reintentando y el error tiene
/// que verse, no quedar tapado por una nueva espera. `autoDispose` para que un
/// fallo no se quede guardado: al volver a abrir el mix se pide de nuevo.
final mixDetailProvider = FutureProvider.autoDispose.family<MixDetail, String>((
  Ref ref,
  String mixId,
) async {
  final String? baseUrl = _watchSessionServerUrl(ref);
  if (baseUrl == null) {
    throw const MixesLoadException(MixesErrorCode.network);
  }
  final int epoch = ref.read(artworkStoreProvider.notifier).epoch;
  final MixDetail detail = _unwrap(
    await ref
        .watch(mixesRepositoryProvider)
        .getMix(baseUrl: baseUrl, mixId: mixId),
  );
  _mergeIfCurrent(ref, epoch, artworksOfMixDetail(detail));
  return detail;
}, retry: (_, _) => null);

/// Sin reintento automático, por lo mismo que [mixesProvider]: Quick picks
/// reintenta una carga fallida al volver a ver Home.
final FutureProvider<HomeRecommendations> homeRecommendationsProvider =
    FutureProvider<HomeRecommendations>((Ref ref) async {
      final String? baseUrl = _watchSessionServerUrl(ref);
      if (baseUrl == null) {
        return HomeRecommendations.empty;
      }
      final int epoch = ref.read(artworkStoreProvider.notifier).epoch;
      final HomeRecommendations recommendations = _unwrap(
        await ref
            .watch(mixesRepositoryProvider)
            .homeRecommendations(baseUrl: baseUrl),
      );
      _mergeIfCurrent(
        ref,
        epoch,
        artworksOfHomeRecommendations(recommendations),
      );
      return recommendations;
    }, retry: (_, _) => null);
