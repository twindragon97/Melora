/// Modelos de pista. Dart puro: prohibido importar Flutter en `domain/`.
library;

/// Estado de disponibilidad **global** de una pista en la pool de audio
/// compartida. Es un eje independiente de la biblioteca privada del usuario
/// (likes, guardados, seguidos) y del estado de reproducción.
///
/// Sus siete miembros son también el vocabulario de
/// `track_list_item.availability` (ADR-0011 §10.2, M6 §4): `wireValue`
/// fija esa correspondencia. **No** es el vocabulario del recurso
/// compartido `track.availability` (ADR-0011 §8: `metadata_only` /
/// `available` / `unavailable`, tres valores distintos, sin estado en
/// vuelo) -- ese vive en `data/api/catalog_responses.dart`, porque ningún
/// modelo de dominio de M0 tiene un campo para él.
enum Availability {
  notAvailable('not_available'),
  matching('matching'),
  needsPick('needs_pick'),
  queued('queued'),
  downloading('downloading'),
  available('available'),
  failed('failed');

  const Availability(this.wireValue);

  /// El valor que usa la API para la fila de `TrackListItem`.
  final String wireValue;

  /// El valor de fila que le corresponde a [value], o `null` si el
  /// servidor manda algo que este cliente no reconoce todavía.
  ///
  /// Mismo patrón que `Role.fromWire`/`Permission.fromWire`
  /// (`domain/user.dart`): quien llama decide el valor por defecto. En
  /// `catalog_responses.dart` ese valor es siempre [notAvailable], nunca
  /// [available] -- ADR-0011 §1 exige tolerar valores futuros sin
  /// romperse, y la dirección segura aquí es "no hay audio", porque lo
  /// contrario le daría por hecho a una fila un estado que nadie confirmó.
  static Availability? fromWire(String value) {
    for (final Availability availability in Availability.values) {
      if (availability.wireValue == value) {
        return availability;
      }
    }
    return null;
  }
}

/// Estado de reproducción de una pista. Eje independiente de [Availability].
enum PlaybackState { idle, loading, playing, paused, error }

/// Fases (`JobPhase`) en las que el avance no es medible aunque haya bytes:
/// sondeo, posproceso, ingesta y validación.
const Set<String> _unmeasurableDownloadPhases = <String>{
  'probing',
  'postprocessing',
  'ingesting',
  'validating',
};

/// Fracción 0-1 de una barra de descarga, o `null` si no hay progreso medible
/// (D-225) y toca la barra indeterminada. Único criterio de las filas de
/// Descargas y de las filas de listas.
///
/// [percentFraction] ya viene en 0-1. Si falta o no es finito se usa
/// `bytesDone / bytesTotal` cuando `bytesTotal > 0`.
double? measurableDownloadFraction({
  required String? phase,
  required String? state,
  required double? percentFraction,
  required int? bytesDone,
  required int? bytesTotal,
}) {
  if (state == 'validating' || _unmeasurableDownloadPhases.contains(phase)) {
    return null;
  }
  if (percentFraction != null && percentFraction.isFinite) {
    return percentFraction.clamp(0.0, 1.0);
  }
  if (bytesTotal != null && bytesTotal > 0 && bytesDone != null) {
    return (bytesDone / bytesTotal).clamp(0.0, 1.0);
  }
  return null;
}

/// Progreso de una descarga en curso. Todos los campos son opcionales:
/// el cliente nunca inventa un dato que el mock (o, más adelante, el
/// servidor) no proporcione.
class DownloadProgress {
  const DownloadProgress({
    this.percent,
    this.downloadedBytes,
    this.totalBytes,
    this.bytesPerSecond,
    this.etaSeconds,
    this.phase,
    this.state,
  });

  /// De 0 a 1.
  final double? percent;
  final int? downloadedBytes;
  final int? totalBytes;
  final double? bytesPerSecond;
  final int? etaSeconds;

  /// Fase y estado del trabajo; sólo sirven para decidir si la barra es
  /// medible.
  final String? phase;
  final String? state;

  /// Fracción de la barra, o `null` si es indeterminada (ver
  /// [measurableDownloadFraction]).
  double? get determinateFraction => measurableDownloadFraction(
    phase: phase,
    state: state,
    percentFraction: percent,
    bytesDone: downloadedBytes,
    bytesTotal: totalBytes,
  );

  DownloadProgress copyWith({
    double? percent,
    int? downloadedBytes,
    int? totalBytes,
    double? bytesPerSecond,
    int? etaSeconds,
    String? phase,
    String? state,
  }) {
    return DownloadProgress(
      percent: percent ?? this.percent,
      downloadedBytes: downloadedBytes ?? this.downloadedBytes,
      totalBytes: totalBytes ?? this.totalBytes,
      bytesPerSecond: bytesPerSecond ?? this.bytesPerSecond,
      etaSeconds: etaSeconds ?? this.etaSeconds,
      phase: phase ?? this.phase,
      state: state ?? this.state,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is DownloadProgress &&
        other.percent == percent &&
        other.downloadedBytes == downloadedBytes &&
        other.totalBytes == totalBytes &&
        other.bytesPerSecond == bytesPerSecond &&
        other.etaSeconds == etaSeconds &&
        other.phase == phase &&
        other.state == state;
  }

  @override
  int get hashCode => Object.hash(
    percent,
    downloadedBytes,
    totalBytes,
    bytesPerSecond,
    etaSeconds,
    phase,
    state,
  );

  @override
  String toString() =>
      'DownloadProgress(percent: $percent, downloadedBytes: $downloadedBytes, '
      'totalBytes: $totalBytes, bytesPerSecond: $bytesPerSecond, '
      'etaSeconds: $etaSeconds, phase: $phase, state: $state)';
}

/// Ficha técnica honesta de un archivo de audio: solo lo que la fuente
/// realmente da, nunca una promesa de calidad que no se puede cumplir
/// (`D-37`).
class AudioFormatInfo {
  const AudioFormatInfo({
    required this.codec,
    required this.bitrateKbps,
    required this.sampleRateHz,
    required this.channels,
    required this.container,
    required this.fileSizeBytes,
  });

  final String codec;
  final int bitrateKbps;
  final int sampleRateHz;
  final int channels;
  final String container;
  final int fileSizeBytes;

  AudioFormatInfo copyWith({
    String? codec,
    int? bitrateKbps,
    int? sampleRateHz,
    int? channels,
    String? container,
    int? fileSizeBytes,
  }) {
    return AudioFormatInfo(
      codec: codec ?? this.codec,
      bitrateKbps: bitrateKbps ?? this.bitrateKbps,
      sampleRateHz: sampleRateHz ?? this.sampleRateHz,
      channels: channels ?? this.channels,
      container: container ?? this.container,
      fileSizeBytes: fileSizeBytes ?? this.fileSizeBytes,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is AudioFormatInfo &&
        other.codec == codec &&
        other.bitrateKbps == bitrateKbps &&
        other.sampleRateHz == sampleRateHz &&
        other.channels == channels &&
        other.container == container &&
        other.fileSizeBytes == fileSizeBytes;
  }

  @override
  int get hashCode => Object.hash(
    codec,
    bitrateKbps,
    sampleRateHz,
    channels,
    container,
    fileSizeBytes,
  );

  @override
  String toString() =>
      'AudioFormatInfo(codec: $codec, bitrateKbps: $bitrateKbps, '
      'sampleRateHz: $sampleRateHz, channels: $channels, '
      'container: $container, fileSizeBytes: $fileSizeBytes)';
}

/// Una pista del catálogo global.
class Track {
  const Track({
    required this.id,
    required this.title,
    required this.artistId,
    required this.artistName,
    required this.albumId,
    required this.albumName,
    required this.duration,
    required this.artworkId,
    required this.trackNumber,
    required this.isExplicit,
    required this.variantKey,
    this.format,
    this.assetId,
  });

  final String id;
  final String title;
  final String artistId;
  final String artistName;

  /// `null` en una pista sin álbum (ADR-0020 §1.1: las dadas de alta desde la
  /// búsqueda nunca lo tienen). Es `null` y no `''` para que "sin álbum" no
  /// pueda confundirse con un álbum real ni navegar a una ruta vacía. Solo
  /// [albumId] decide si hay a dónde navegar; una fila externa puede traer
  /// [albumName] (texto informativo) sin [albumId].
  final String? albumId;
  final String? albumName;
  final Duration duration;
  /// `null` cuando el servidor no manda carátula: nunca el id de la pista.
  /// Las pistas de la maqueta siempre lo traen.
  final String? artworkId;
  final int trackNumber;
  final bool isExplicit;

  /// Mitad de la clave de convergencia `(track_id, variant_key)` que el
  /// servidor usa para decidir si una descarga ya existe o hay que crearla
  /// (M13). Sin esto no se puede pedir una descarga de verdad: `track.dart`
  /// lo descartaba al traducir `TrackResponse` (`catalog_responses.dart`,
  /// que sí lo recibe) y nadie lo notó hasta que hizo falta mandarlo de
  /// vuelta en `POST /me/downloads`.
  final String variantKey;
  final AudioFormatInfo? format;

  /// `track.audio.asset_id` (ADR-0011 §7.1): a qué asset de la pool
  /// compartida pedir el ticket de reproducción. `null` cuando no hay bytes
  /// a los que apuntar -- el catálogo simulado de M0 nunca lo rellena, y el
  /// real lo manda `null` para cualquier pista que no esté `available`.
  final String? assetId;

  /// `true` para una pista del proveedor externo, que no tiene id de catálogo
  /// (su [id] es el `video_id`). Se reconoce por [variantKey] vacío: el
  /// servidor exige `variant_key` en toda `TrackResponse` y el catálogo
  /// simulado lo rellena, mientras que `externalTrackListItem` lo deja `''`.
  /// Sin id de catálogo no hay a qué dar like (D-188).
  bool get isExternal => variantKey.isEmpty;

  /// "Artista · Álbum", o solo el artista si la pista no tiene álbum.
  String get artistAndAlbumLabel =>
      albumName == null ? artistName : '$artistName · $albumName';

  /// Texto del que `ArtworkImage` deriva las iniciales y el color cuando la
  /// pista no trae carátula: el álbum, o el título si no lo hay.
  String get artworkFallbackText => albumName ?? title;

  Track copyWith({
    String? id,
    String? title,
    String? artistId,
    String? artistName,
    String? albumId,
    String? albumName,
    Duration? duration,
    String? artworkId,
    int? trackNumber,
    bool? isExplicit,
    String? variantKey,
    AudioFormatInfo? format,
    String? assetId,
  }) {
    return Track(
      id: id ?? this.id,
      title: title ?? this.title,
      artistId: artistId ?? this.artistId,
      artistName: artistName ?? this.artistName,
      albumId: albumId ?? this.albumId,
      albumName: albumName ?? this.albumName,
      duration: duration ?? this.duration,
      artworkId: artworkId ?? this.artworkId,
      trackNumber: trackNumber ?? this.trackNumber,
      isExplicit: isExplicit ?? this.isExplicit,
      variantKey: variantKey ?? this.variantKey,
      format: format ?? this.format,
      assetId: assetId ?? this.assetId,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Track &&
        other.id == id &&
        other.title == title &&
        other.artistId == artistId &&
        other.artistName == artistName &&
        other.albumId == albumId &&
        other.albumName == albumName &&
        other.duration == duration &&
        other.artworkId == artworkId &&
        other.trackNumber == trackNumber &&
        other.isExplicit == isExplicit &&
        other.variantKey == variantKey &&
        other.format == format &&
        other.assetId == assetId;
  }

  @override
  int get hashCode => Object.hash(
    id,
    title,
    artistId,
    artistName,
    albumId,
    albumName,
    duration,
    artworkId,
    trackNumber,
    isExplicit,
    variantKey,
    format,
    assetId,
  );

  @override
  String toString() => 'Track(id: $id, title: $title)';
}
