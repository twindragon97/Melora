/// Imagen de carátula con caché en disco (m27-artwork §3.3, C3; ADR-0030).
///
/// La clave es `(artworkId, perfil)` y nunca la URL: la URL lleva un
/// `?ticket=` que se renueva, y una caché por URL volvería a descargar la
/// portada en cada renovación (D-245). Por eso la URL ni se guarda ni forma
/// parte de la identidad del [ArtworkImageProvider].
library;

import 'dart:async';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/painting.dart';
import 'package:path_provider/path_provider.dart';

import '../data/api/artwork_bytes_client.dart';
import '../domain/server_artwork.dart';

/// Tope de la caché en disco (cifra propia de ADR-0030, no de la
/// especificación).
const int artworkCacheMaxBytes = 200 * 1024 * 1024;

/// Peticiones de bytes simultáneas como mucho (§3.6).
const int artworkMaxConcurrentFetches = 6;

final RegExp _uuidPattern = RegExp(
  r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$',
);

const String _tempMarker = '.tmp-';

// ---------------------------------------------------------------------------
// Disco
// ---------------------------------------------------------------------------

/// Caché en disco de bytes de carátula. Los ficheros se llaman
/// `<artwork_id>-<perfil>`; no se guarda URL, ticket ni metadatos.
class ArtworkDiskCache {
  ArtworkDiskCache({
    required this.directory,
    required Set<String> profiles,
    this.maxBytes = artworkCacheMaxBytes,
    @visibleForTesting Future<void> Function(File file)? deleteFile,
  }) : profiles = Set<String>.unmodifiable(profiles),
       _deleteFile = deleteFile ?? _deleteFromDisk;

  static Future<void> _deleteFromDisk(File file) async {
    await file.delete();
  }

  final Future<void> Function(File file) _deleteFile;

  final Directory directory;

  /// Conjunto cerrado de perfiles del handshake (§2.4).
  final Set<String> profiles;
  final int maxBytes;

  int _tempCounter = 0;
  int _clearGeneration = 0;

  /// Sube con cada [clear].
  int get clearGeneration => _clearGeneration;
  Future<void> _trimming = Future<void>.value();

  /// `true` si ambos valores pueden convertirse en nombre de fichero sin
  /// riesgo: UUID y perfil conocido.
  bool isValidKey(String artworkId, String profile) =>
      _uuidPattern.hasMatch(artworkId) &&
      isValidArtworkProfileName(profile) &&
      profiles.contains(profile);

  File _fileFor(String artworkId, String profile) {
    if (!isValidKey(artworkId, profile)) {
      throw ArgumentError('Clave de carátula no válida: $artworkId / $profile');
    }
    return File(
      '${directory.path}/'
      '${artworkId.toLowerCase()}-$profile',
    );
  }

  /// Bytes guardados, o `null`. Marca el fichero como usado ahora (LRU).
  Future<Uint8List?> read(String artworkId, String profile) async {
    final File file = _fileFor(artworkId, profile);
    try {
      final Uint8List bytes = await file.readAsBytes();
      await file.setLastModified(DateTime.now());
      return bytes;
    } on PathNotFoundException {
      return null;
    }
  }

  /// Ruta del fichero cacheado, o `null` si no está. Sólo lectura: no lo marca
  /// como usado ni lo crea. La usa la sesión multimedia del sistema para
  /// publicar `file://` en vez de la URL firmada (ADR-0047 §6).
  Future<String?> cachedFilePath(String artworkId, String profile) async {
    final File file = _fileFor(artworkId, profile);
    return await file.exists() ? file.path : null;
  }

  /// Escritura atómica: fichero temporal y renombrado, de modo que un cierre
  /// a mitad no deja una imagen truncada con el nombre definitivo.
  ///
  /// [expectedGeneration] es la [clearGeneration] que veía quien empezó la
  /// carga: un cargador creado tras un `clear()` (RA4-1) leería la generación
  /// ya subida y su comprobación nunca saltaría, así que la captura quien
  /// empieza, no esta función al entrar. Sin ella se lee aquí (escrituras que
  /// no vienen de una carga).
  Future<void> write(
    String artworkId,
    String profile,
    Uint8List bytes, {
    int? expectedGeneration,
  }) async {
    final File target = _fileFor(artworkId, profile);
    final int generationAtStart = expectedGeneration ?? _clearGeneration;
    await directory.create(recursive: true);
    if (generationAtStart != _clearGeneration) return;
    final File temp = File('${target.path}$_tempMarker${_tempCounter++}');
    await temp.writeAsBytes(bytes, flush: true);
    // Un `clear()` (cierre de sesión) que llegó durante la escritura: no se
    // publica nada y no queda el temporal (RA3-1).
    if (generationAtStart != _clearGeneration) {
      await _discard(temp);
      return;
    }
    await temp.rename(target.path);
    await trim();
  }

  Future<void> _discard(File file) async {
    try {
      await file.delete();
    } on FileSystemException {
      // Ya no está (el `clear()` se lo llevó): es lo que se quería.
    }
  }

  /// Desaloja los menos usados hasta caber en [maxBytes]. Se serializa para
  /// que dos escrituras seguidas no cuenten dos veces lo mismo.
  ///
  /// Un pase que falla (fichero ocupado, `clear()` concurrente...) se anota y
  /// no envenena la cola: los bytes ya están escritos y el pase siguiente
  /// vuelve a intentarlo, así que nunca se propaga a `write` ni a `load`.
  Future<void> trim() {
    _trimming = _trimming.then((_) => _trimNow()).catchError((
      Object error,
      StackTrace stack,
    ) {
      debugPrint('ArtworkDiskCache: la poda falló: $error');
    });
    return _trimming;
  }

  Future<void> _trimNow() async {
    if (!await directory.exists()) return;
    final List<({File file, int size, DateTime used})> entries =
        <({File file, int size, DateTime used})>[];
    int total = 0;
    await for (final FileSystemEntity entity in directory.list()) {
      if (entity is! File) continue;
      if (entity.path.contains(_tempMarker)) continue;
      final FileStat stat = await entity.stat();
      if (stat.type == FileSystemEntityType.notFound) continue;
      entries.add((file: entity, size: stat.size, used: stat.modified));
      total += stat.size;
    }
    entries.sort((a, b) => a.used.compareTo(b.used));
    for (final entry in entries) {
      if (total <= maxBytes) break;
      try {
        await _deleteFile(entry.file);
      } on PathNotFoundException {
        // Ya no está: da igual quién lo borró, el espacio está libre.
      } on FileSystemException catch (error) {
        // Un fichero que no se puede borrar no aborta el pase.
        debugPrint(
          'ArtworkDiskCache: no se pudo borrar ${entry.file.path}: '
          '$error',
        );
        continue;
      }
      total -= entry.size;
    }
  }

  /// Borra todo lo cacheado (cierre de sesión, D-249).
  /// Invalida las escrituras en curso: ninguna publica tras esta llamada.
  Future<void> clear() {
    cancelPendingWrites();
    return clearArtworkCacheDirectory(directory);
  }

  /// Solo la parte síncrona de [clear]: ninguna escritura empezada antes
  /// publica ya. El cierre de sesión la usa antes de su primera espera.
  void cancelPendingWrites() => _clearGeneration++;
}

/// Vacía [directory] entera. No necesita conocer los perfiles.
Future<void> clearArtworkCacheDirectory(Directory directory) async {
  if (await directory.exists()) await directory.delete(recursive: true);
}

/// `getApplicationCacheDirectory()/artwork` (ADR-0030).
Future<Directory> artworkCacheDirectory() async {
  final Directory base = await getApplicationCacheDirectory();
  return Directory('${base.path}/artwork');
}

/// Lo que cierre de sesión debe llamar: vacía la caché por defecto.
Future<void> clearArtworkCache() async =>
    clearArtworkCacheDirectory(await artworkCacheDirectory());

/// Abre la caché por defecto y la ajusta al tope (comprobación al arrancar).
Future<ArtworkDiskCache> openArtworkDiskCache({
  required Set<String> profiles,
  int maxBytes = artworkCacheMaxBytes,
}) async {
  final ArtworkDiskCache cache = ArtworkDiskCache(
    directory: await artworkCacheDirectory(),
    profiles: profiles,
    maxBytes: maxBytes,
  );
  await cache.trim();
  return cache;
}

/// Error que sube por el `ImageStream` cuando no hay bytes; C5 lo inspecciona.
class ArtworkLoadException implements Exception {
  const ArtworkLoadException(this.result);
  final ArtworkLoadResult result;

  @override
  String toString() => 'ArtworkLoadException(${result.runtimeType})';
}

// ---------------------------------------------------------------------------
// Cargador: disco, red, limitador y Retry-After
// ---------------------------------------------------------------------------

/// Devuelve la URL firmada vigente de ese perfil, o `null` si no la hay.
/// Nunca se guarda: se pide en cada descarga.
typedef ArtworkUrlResolver = String? Function(String artworkId, String profile);

class ArtworkLoader {
  ArtworkLoader({
    required this.cache,
    required this.client,
    required this.resolveUrl,
    DateTime Function()? now,
    this.maxConcurrent = artworkMaxConcurrentFetches,
  }) : _now = now ?? DateTime.now;

  final ArtworkDiskCache cache;
  final ArtworkBytesClient client;
  final ArtworkUrlResolver resolveUrl;
  final int maxConcurrent;
  final DateTime Function() _now;

  final Map<String, Future<ArtworkLoadResult>> _inFlight =
      <String, Future<ArtworkLoadResult>>{};
  final Map<String, Future<void>> _tails = <String, Future<void>>{};
  final Map<String, ({DateTime until, ArtworkLoadResult result})> _holds =
      <String, ({DateTime until, ArtworkLoadResult result})>{};
  final List<Completer<void>> _waiting = <Completer<void>>[];
  int _running = 0;
  bool _isDisposed = false;

  /// El proveedor lo llama al reconstruir el cargador (p. ej. al cerrar
  /// sesión): lo que quede en vuelo ya no escribe en disco.
  void dispose() => _isDisposed = true;

  /// Disco primero; si no está, red. Peticiones iguales en curso se
  /// comparten, salen en serie por carátula y como mucho [maxConcurrent] a
  /// la vez.
  Future<ArtworkLoadResult> load(String artworkId, String profile) {
    if (!cache.isValidKey(artworkId, profile)) {
      return Future<ArtworkLoadResult>.value(
        const ArtworkFailed('clave de carátula no válida'),
      );
    }
    final String key = '${artworkId.toLowerCase()}-$profile';
    return _inFlight[key] ??=
        _serial(
          artworkId,
          () => _loadOnce(key, artworkId, profile),
        ).whenComplete(() {
          _inFlight.remove(key);
        });
  }

  Future<ArtworkLoadResult> _loadOnce(
    String key,
    String artworkId,
    String profile,
  ) async {
    final int generationAtStart = cache.clearGeneration;
    final Uint8List? cached = await cache.read(artworkId, profile);
    if (cached != null) return ArtworkBytes(cached, fromDisk: true);

    // Retry-After: mientras dure, se repite la respuesta sin tocar la red.
    final hold = _holds[key];
    if (hold != null) {
      if (_now().isBefore(hold.until)) return hold.result;
      _holds.remove(key);
    }

    final String? url = resolveUrl(artworkId, profile);
    if (url == null) return const ArtworkFailed('sin URL para el perfil');

    final ArtworkLoadResult result = await client.fetch(url);
    switch (result) {
      case ArtworkBytes(:final Uint8List bytes):
        // Una descarga que acaba tras el cierre de sesión no debe recrear un
        // fichero en la caché que el cierre acaba de vaciar (H-3).
        if (!_isDisposed) {
          await cache.write(
            artworkId,
            profile,
            bytes,
            expectedGeneration: generationAtStart,
          );
        }
      case ArtworkPending(:final Duration retryAfter) ||
          ArtworkRateLimited(:final Duration retryAfter):
        _holds[key] = (until: _now().add(retryAfter), result: result);
      default:
        break;
    }
    return result;
  }

  // -- limitador -------------------------------------------------------------

  Future<T> _serial<T>(String artworkId, Future<T> Function() task) {
    final String id = artworkId.toLowerCase();
    final Future<void> previous = _tails[id] ?? Future<void>.value();
    final Future<T> result = previous.then((_) => _limited(task));
    final Future<void> tail = result.then((_) {}, onError: (_) {});
    _tails[id] = tail;
    tail.whenComplete(() {
      if (identical(_tails[id], tail)) _tails.remove(id);
    });
    return result;
  }

  Future<T> _limited<T>(Future<T> Function() task) async {
    if (_running >= maxConcurrent) {
      final Completer<void> turn = Completer<void>();
      _waiting.add(turn);
      await turn.future;
    } else {
      _running++;
    }
    try {
      return await task();
    } finally {
      if (_waiting.isNotEmpty) {
        _waiting.removeAt(0).complete();
      } else {
        _running--;
      }
    }
  }
}

// ---------------------------------------------------------------------------
// ImageProvider
// ---------------------------------------------------------------------------

/// Identidad: `(artworkId, profile, scale, loadGeneration)`. El [loader] es
/// dependencia, no identidad, y la URL ni aparece.
@immutable
class ArtworkImageProvider extends ImageProvider<ArtworkImageProvider> {
  const ArtworkImageProvider({
    required this.artworkId,
    required this.profile,
    required this.loader,
    this.scale = 1.0,
    this.loadGeneration = 0,
  });

  final String artworkId;
  final String profile;
  final ArtworkLoader loader;
  final double scale;

  /// Quien reintenta tras un fallo la incrementa: sin ella el proveedor sería
  /// igual al anterior y `Image` no volvería a resolverlo. La identidad en
  /// disco sigue siendo `(artworkId, profile)`.
  final int loadGeneration;

  @override
  Future<ArtworkImageProvider> obtainKey(ImageConfiguration configuration) =>
      SynchronousFuture<ArtworkImageProvider>(this);

  @override
  ImageStreamCompleter loadImage(
    ArtworkImageProvider key,
    ImageDecoderCallback decode,
  ) {
    return MultiFrameImageStreamCompleter(
      codec: _decode(key, decode).catchError((Object error, StackTrace stack) {
        // `ImageCache.putIfAbsent` no escucha el error: sin esto el fallo se
        // queda en la caché y se repite en cada montaje (como hacen
        // `NetworkImage` y `ResizeImage`).
        scheduleMicrotask(() {
          PaintingBinding.instance.imageCache.evict(key);
        });
        Error.throwWithStackTrace(error, stack);
      }),
      scale: key.scale,
      debugLabel: '${key.artworkId}-${key.profile}',
    );
  }

  Future<ui.Codec> _decode(
    ArtworkImageProvider key,
    ImageDecoderCallback decode,
  ) async {
    final ArtworkLoadResult result = await loader.load(
      key.artworkId,
      key.profile,
    );
    if (result is! ArtworkBytes) throw ArtworkLoadException(result);
    final ui.ImmutableBuffer buffer = await ui.ImmutableBuffer.fromUint8List(
      result.bytes,
    );
    return decode(buffer);
  }

  @override
  bool operator ==(Object other) =>
      other is ArtworkImageProvider &&
      other.artworkId == artworkId &&
      other.profile == profile &&
      other.scale == scale &&
      other.loadGeneration == loadGeneration;

  @override
  int get hashCode => Object.hash(artworkId, profile, scale, loadGeneration);

  @override
  String toString() =>
      'ArtworkImageProvider($artworkId, $profile, $scale, $loadGeneration)';
}
