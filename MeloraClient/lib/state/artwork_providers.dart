/// Dependencias de `ArtworkImage.server` que el cableado fija y las pruebas
/// sustituyen (m27-artwork §3.5, D-249).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/artwork_bytes_client.dart';
import '../domain/server_artwork.dart';
import '../ui/artwork_provider.dart';
import '../data/api/realtime_channel.dart';
import 'artwork_realtime_sync.dart';
import 'artwork_store.dart';
import 'realtime_channel_controller.dart';
import 'session_controller.dart';
import 'session_ending.dart';

/// Perfiles de carátula que publicó el handshake del servidor de la sesión
/// (`artwork_profiles`). Vacío sin servidor o si no los anuncia: sin perfiles
/// no se piden imágenes y quedan el BlurHash o las iniciales (§3.1, C1h).
final Provider<List<ArtworkProfile>> artworkProfilesProvider =
    Provider<List<ArtworkProfile>>((Ref ref) {
      return ref.watch(
        sessionControllerProvider.select(
          (SessionState session) =>
              session.server?.artworkProfiles ?? const <ArtworkProfile>[],
        ),
      );
    });

/// `true` si `artwork.changed` está llegando: el canal está abierto **y** la
/// sincronización de carátulas lo escucha. Sin ella los eventos no alcanzan el
/// almacén, así que esperarlos no tiene sentido y la portada pide sus bytes
/// (§3.6). Tampoco arranca el canal: solo lo lee si ya existe.
final Provider<bool> isArtworkChannelOpenProvider = Provider<bool>((Ref ref) {
  if (!ref.exists(artworkRealtimeSyncProvider)) return false;
  return ref.watch(realtimeChannelControllerProvider) is RealtimeOpen;
});

/// Caché en disco de bytes, abierta una vez por conjunto de perfiles. Es un
/// proveedor aparte porque abrir el directorio es asíncrono; mientras no está
/// lista, [artworkLoaderProvider] es `null`.
final FutureProvider<ArtworkDiskCache> artworkDiskCacheProvider =
    FutureProvider<ArtworkDiskCache>((Ref ref) {
      final List<ArtworkProfile> profiles = ref.watch(artworkProfilesProvider);
      return openArtworkDiskCache(
        profiles: <String>{
          for (final ArtworkProfile profile in profiles) profile.name,
        },
      );
    });

/// Cargador de bytes de carátula sobre el `Dio` de la sesión. `null` hasta que
/// hay perfiles y caché; sin él no se piden imágenes.
final Provider<ArtworkLoader?> artworkLoaderProvider = Provider<ArtworkLoader?>(
  (Ref ref) {
    // CF14: con el cierre en curso no se descarga nada del usuario que sale.
    if (ref.watch(sessionEndingProvider)) return null;
    if (ref.watch(artworkProfilesProvider).isEmpty) return null;
    final ArtworkDiskCache? cache = ref.watch(artworkDiskCacheProvider).value;
    final String? baseUrl = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.server?.url),
    );
    if (cache == null || baseUrl == null) return null;
    // Medido con riverpod 3.3.2: `invalidate` de este `NotifierProvider` reinicia
    // el estado pero conserva la misma instancia del notifier, así que guardarla
    // es seguro. Lo que no se reconstruye solo al cerrar sesión es el cargador
    // (nada de lo que observa cambia): `_clearUserScopedState` lo invalida.
    final ArtworkStore store = ref.read(artworkStoreProvider.notifier);
    final ArtworkLoader loader = ArtworkLoader(
      cache: cache,
      client: ref.watch(artworkBytesClientProvider),
      resolveUrl: (String artworkId, String profile) =>
          resolveArtworkUrl(baseUrl, store.lookup(artworkId), profile),
    );
    ref.onDispose(loader.dispose);
    return loader;
  },
);

/// La URL absoluta de [artwork] para [profile], o `null` si no hay plantilla o
/// apunta a otro servidor: la petición lleva el `Bearer` de la sesión y no debe
/// salir hacia un host que no sea el que la emitió.
String? resolveArtworkUrl(
  String baseUrl,
  ServerArtwork? artwork,
  String profile,
) {
  final String? template = artwork?.urlTemplate;
  if (template == null) return null;
  final Uri base = Uri.parse(baseUrl);
  final Uri resolved = base.resolve(template.replaceAll('{profile}', profile));
  final bool isSameServer =
      resolved.scheme == base.scheme &&
      resolved.host == base.host &&
      resolved.port == base.port;
  return isSameServer ? resolved.toString() : null;
}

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
