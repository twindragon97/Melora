/// Dependencias de `ArtworkImage.server` que el cableado (CW1-CW3) fija y las
/// pruebas sustituyen (m27-artwork §3.5, D-249).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/handshake_response.dart';
import '../ui/artwork_provider.dart';

/// Perfiles de carátula que publica el handshake (`artwork_profiles`). Vacío
/// hasta que el cableado los publique: sin perfiles no se piden imágenes y
/// quedan el BlurHash o las iniciales (§3.1, C1h).
final Provider<List<ArtworkProfile>> artworkProfilesProvider =
    Provider<List<ArtworkProfile>>((Ref ref) => const <ArtworkProfile>[]);

/// Cargador de bytes de carátula. `null` hasta que el cableado lo construya
/// con el cliente HTTP de la sesión; sin él no se piden imágenes.
final Provider<ArtworkLoader?> artworkLoaderProvider = Provider<ArtworkLoader?>(
  (Ref ref) => null,
);

/// Vacía la caché de carátulas al cerrar sesión (D-249). Es un proveedor para
/// que las pruebas lo sustituyan: la implementación real usa un canal de
/// plataforma (`getApplicationCacheDirectory`).
final Provider<Future<void> Function()> artworkCacheClearerProvider =
    Provider<Future<void> Function()>((Ref ref) => clearArtworkCache);

/// El perfil menor cuyo `maxPx` cubre [logicalSide] × [devicePixelRatio], o el
/// mayor si ninguno llega (§3.5). `null` si no hay perfiles.
ArtworkProfile? pickArtworkProfile(
  List<ArtworkProfile> profiles,
  double logicalSide,
  double devicePixelRatio,
) {
  if (profiles.isEmpty) return null;
  final List<ArtworkProfile> ascending = List<ArtworkProfile>.of(profiles)
    ..sort((ArtworkProfile a, ArtworkProfile b) => a.maxPx.compareTo(b.maxPx));
  final double neededPixels = logicalSide * devicePixelRatio;
  for (final ArtworkProfile profile in ascending) {
    if (profile.maxPx >= neededPixels) return profile;
  }
  return ascending.last;
}
