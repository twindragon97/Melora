/// Proveedores de mixes y recomendaciones (M23b C1). Se refrescan con
/// `ref.invalidate`; el evento en tiempo real es C7.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/auth_repository.dart' show sessionDioProvider;
import '../data/api/mixes_repository.dart';
import 'session_controller.dart';

final Provider<MixesRepository> mixesRepositoryProvider =
    Provider<MixesRepository>((Ref ref) {
      return DioMixesRepository(ref.watch(sessionDioProvider));
    });

T _unwrap<T>(MixesResult<T> result) => switch (result) {
  MixesSuccess<T>(:final T value) => value,
  MixesFailure<T>(:final MixesErrorCode code) => throw MixesLoadException(code),
};

/// Sin sesión no hay servidor: vacío, sin error.
///
/// Sin reintento automático de Riverpod: Home reintenta una carga fallida al
/// volver a ser visible, y un temporizador propio sólo dejaría trabajo en
/// segundo plano.
final FutureProvider<List<MixSummary>> mixesProvider =
    FutureProvider<List<MixSummary>>((Ref ref) async {
      final String? baseUrl = ref.watch(sessionControllerProvider).server?.url;
      if (baseUrl == null) {
        return const <MixSummary>[];
      }
      return _unwrap(
        await ref.watch(mixesRepositoryProvider).listMixes(baseUrl: baseUrl),
      );
    }, retry: (_, _) => null);

/// Sin reintento automático: un `404` no se arregla reintentando y el error tiene
/// que verse, no quedar tapado por una nueva espera.
final mixDetailProvider = FutureProvider.family<MixDetail, String>((
  Ref ref,
  String mixId,
) async {
  final String? baseUrl = ref.watch(sessionControllerProvider).server?.url;
  if (baseUrl == null) {
    throw const MixesLoadException(MixesErrorCode.network);
  }
  return _unwrap(
    await ref
        .watch(mixesRepositoryProvider)
        .getMix(baseUrl: baseUrl, mixId: mixId),
  );
}, retry: (_, _) => null);

/// Sin reintento automático, por lo mismo que [mixesProvider]: Quick picks
/// reintenta una carga fallida al volver a ver Home.
final FutureProvider<HomeRecommendations> homeRecommendationsProvider =
    FutureProvider<HomeRecommendations>((Ref ref) async {
      final String? baseUrl = ref.watch(sessionControllerProvider).server?.url;
      if (baseUrl == null) {
        return HomeRecommendations.empty;
      }
      return _unwrap(
        await ref
            .watch(mixesRepositoryProvider)
            .homeRecommendations(baseUrl: baseUrl),
      );
    }, retry: (_, _) => null);
