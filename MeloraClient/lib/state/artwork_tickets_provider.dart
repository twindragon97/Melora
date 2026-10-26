/// Conecta el repositorio de renovación de carátulas (`data/api`) con el
/// [ArtworkStore] (`state`). La dependencia va de `state` hacia `data`, no al
/// revés (R4-5): el repositorio solo conoce dos funciones.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/artwork_tickets.dart';
import '../data/api/auth_repository.dart' show sessionDioProvider;
import 'artwork_store.dart';

final Provider<ArtworkTicketsRepository> artworkTicketsRepositoryProvider =
    Provider<ArtworkTicketsRepository>((Ref ref) {
      final ArtworkStore store = ref.read(artworkStoreProvider.notifier);
      return DioArtworkTicketsRepository(
        ref.watch(sessionDioProvider),
        currentEpoch: () => store.epoch,
        mergeIfEpoch: store.mergeAllIfEpoch,
      );
    });
