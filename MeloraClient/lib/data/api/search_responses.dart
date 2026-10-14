/// Modelos de `GET /api/v1/search?q=&type=` (M7,
/// `docs/specifications/m7-search.md` §3.1, ADR-0020).
///
/// Las filas **del catálogo** reutilizan los modelos de M6 de
/// `catalog_responses.dart` (la misma fila de pista con `track_id`, el mismo
/// resumen de artista y de álbum que ya usan las listas): el contrato lo
/// exige así y duplicarlos haría que un cambio de M6 dejara a la búsqueda con
/// una copia vieja. Las filas **externas** son nuevas y **no tienen
/// `track_id`** (§3.1): su acción es Download, no Play.
///
/// **Todo texto del proveedor es texto plano** (ADR-0020 §1.1): aquí no hay
/// parseo de HTML ni de Markdown, y la pantalla debe pintarlo con `Text`, nunca
/// con un renderizador de marcado.
///
/// Mismo criterio de tolerancia que `catalog_responses.dart`: lo que da
/// identidad a una fila (`video_id`, `browse_id`, `title`, `name`) es
/// obligatorio y su ausencia lanza `FormatException`, que el repositorio
/// traduce a `invalidResponse`; lo opcional por contrato (`album_title`,
/// `duration_ms`, `year`) se lee como `null` si falta o no encaja.
library;

import 'catalog_responses.dart';

/// Chip de la pantalla y valor de `type` en la URL.
enum SearchType {
  all,
  songs,
  artists,
  albums;

  /// El valor del wire coincide letra a letra con el nombre.
  String get wireValue => name;
}

/// `external.status` (§3.1). Con algo distinto de [ok] los bloques
/// `not_on_your_server_yet` vienen vacíos y la respuesta sigue siendo `200`
/// con lo local: la pantalla debe poder decir que lo externo no está.
enum ExternalStatus {
  ok,
  unavailable,
  rateLimited;

  /// Un valor que este cliente no reconoce cae a [unavailable]: afirma menos
  /// que [ok], que sería prometer resultados externos que no se comprobaron.
  static ExternalStatus fromWire(Object? value) {
    switch (value) {
      case 'ok':
        return ExternalStatus.ok;
      case 'rate_limited':
        return ExternalStatus.rateLimited;
      default:
        return ExternalStatus.unavailable;
    }
  }
}

/// Fila externa de pista: algo que el proveedor tiene y el servidor aún no.
class ExternalTrackRow {
  const ExternalTrackRow({
    required this.videoId,
    required this.title,
    required this.artists,
    required this.albumTitle,
    required this.durationMs,
    required this.explicit,
  });

  factory ExternalTrackRow.fromJson(Map<String, dynamic> json) {
    return ExternalTrackRow(
      videoId: _requireString(json, 'video_id', 'ExternalTrackRow'),
      title: _requireString(json, 'title', 'ExternalTrackRow'),
      artists: _stringList(json['artists']),
      albumTitle: _optionalText(json['album_title']),
      // D-112: puede ser `null`.
      durationMs: _optionalWholeNumber(json['duration_ms']),
      explicit: json['explicit'] == true,
    );
  }

  final String videoId;
  final String title;
  final List<String> artists;
  final String? albumTitle;
  final int? durationMs;
  final bool explicit;
}

class ExternalArtistRow {
  const ExternalArtistRow({required this.browseId, required this.name});

  factory ExternalArtistRow.fromJson(Map<String, dynamic> json) {
    return ExternalArtistRow(
      browseId: _requireString(json, 'browse_id', 'ExternalArtistRow'),
      name: _requireString(json, 'name', 'ExternalArtistRow'),
    );
  }

  final String browseId;
  final String name;
}

class ExternalAlbumRow {
  const ExternalAlbumRow({
    required this.browseId,
    required this.title,
    required this.artists,
    required this.year,
  });

  factory ExternalAlbumRow.fromJson(Map<String, dynamic> json) {
    return ExternalAlbumRow(
      browseId: _requireString(json, 'browse_id', 'ExternalAlbumRow'),
      title: _requireString(json, 'title', 'ExternalAlbumRow'),
      artists: _stringList(json['artists']),
      year: _optionalText(json['year']),
    );
  }

  final String browseId;
  final String title;
  final List<String> artists;

  /// Texto tal cual lo manda el servidor (`"1980"`) o `null`.
  final String? year;
}

/// Un bloque de resultados: lo que ya está en el servidor y, aparte, lo que
/// el proveedor tiene y el servidor no (§3.1). Son dos listas con dos
/// acciones distintas, nunca una mezclada.
class SearchBucket<LocalRow, ExternalRow> {
  const SearchBucket({
    required this.onYourServer,
    required this.notOnYourServerYet,
  });

  final List<LocalRow> onYourServer;
  final List<ExternalRow> notOnYourServerYet;

  bool get isEmpty => onYourServer.isEmpty && notOnYourServerYet.isEmpty;
}

enum TopResultKind {
  track,
  artist,
  album;

  static TopResultKind? fromWire(Object? value) {
    for (final TopResultKind kind in TopResultKind.values) {
      if (kind.name == value) {
        return kind;
      }
    }
    return null;
  }
}

/// `top_result` (D-156). [item] es **una de las filas** del contrato, local o
/// externa; qué tipo concreto es sale de [kind] y de la forma de la fila:
///
/// - `track`: [TrackListItemResponse] (local) o [ExternalTrackRow].
/// - `artist`: [ArtistSummaryResponse] (local) o [ExternalArtistRow].
/// - `album`: [AlbumSummaryResponse] (local) o [ExternalAlbumRow].
///
/// El servidor distingue local de externo por la clave de identidad (`id` /
/// `item_id` frente a `browse_id` / `video_id`); este modelo hace lo mismo.
class SearchTopResult {
  const SearchTopResult({required this.kind, required this.item});

  factory SearchTopResult.fromJson(Map<String, dynamic> json) {
    final TopResultKind? kind = TopResultKind.fromWire(json['kind']);
    if (kind == null) {
      throw const FormatException('SearchTopResult: kind desconocido');
    }
    final Map<String, dynamic> item = _requireMap(
      json,
      'item',
      'SearchTopResult',
    );
    final bool isExternal =
        item.containsKey('video_id') || item.containsKey('browse_id');
    final Object parsed = switch (kind) {
      TopResultKind.track =>
        isExternal
            ? ExternalTrackRow.fromJson(item)
            : TrackListItemResponse.fromJson(item),
      TopResultKind.artist =>
        isExternal
            ? ExternalArtistRow.fromJson(item)
            : ArtistSummaryResponse.fromJson(item),
      TopResultKind.album =>
        isExternal
            ? ExternalAlbumRow.fromJson(item)
            : AlbumSummaryResponse.fromJson(item),
    };
    return SearchTopResult(kind: kind, item: parsed);
  }

  final TopResultKind kind;
  final Object item;
}

class SearchResponse {
  const SearchResponse({
    required this.query,
    required this.type,
    required this.topResult,
    required this.tracks,
    required this.artists,
    required this.albums,
    required this.externalStatus,
  });

  factory SearchResponse.fromJson(Map<String, dynamic> json) {
    final Object? topResultJson = json['top_result'];
    return SearchResponse(
      query: _requireString(json, 'query', 'SearchResponse'),
      type: _typeFromWire(json['type']),
      topResult: topResultJson is Map<String, dynamic>
          ? SearchTopResult.fromJson(topResultJson)
          : null,
      tracks: _bucket<TrackListItemResponse, ExternalTrackRow>(
        _requireMap(json, 'tracks', 'SearchResponse'),
        TrackListItemResponse.fromJson,
        ExternalTrackRow.fromJson,
      ),
      artists: _bucket<ArtistSummaryResponse, ExternalArtistRow>(
        _requireMap(json, 'artists', 'SearchResponse'),
        ArtistSummaryResponse.fromJson,
        ExternalArtistRow.fromJson,
      ),
      albums: _bucket<AlbumSummaryResponse, ExternalAlbumRow>(
        _requireMap(json, 'albums', 'SearchResponse'),
        AlbumSummaryResponse.fromJson,
        ExternalAlbumRow.fromJson,
      ),
      externalStatus: ExternalStatus.fromWire(
        _requireMap(json, 'external', 'SearchResponse')['status'],
      ),
    );
  }

  final String query;
  final SearchType type;
  final SearchTopResult? topResult;
  final SearchBucket<TrackListItemResponse, ExternalTrackRow> tracks;
  final SearchBucket<ArtistSummaryResponse, ExternalArtistRow> artists;
  final SearchBucket<AlbumSummaryResponse, ExternalAlbumRow> albums;
  final ExternalStatus externalStatus;

  /// No hay nada que enseñar en ningún bloque, local ni externo.
  bool get hasNoResults => tracks.isEmpty && artists.isEmpty && albums.isEmpty;
}

SearchType _typeFromWire(Object? value) {
  for (final SearchType type in SearchType.values) {
    if (type.wireValue == value) {
      return type;
    }
  }
  return SearchType.all;
}

SearchBucket<LocalRow, ExternalRow> _bucket<LocalRow, ExternalRow>(
  Map<String, dynamic> json,
  LocalRow Function(Map<String, dynamic>) parseLocal,
  ExternalRow Function(Map<String, dynamic>) parseExternal,
) {
  return SearchBucket<LocalRow, ExternalRow>(
    onYourServer: _rows(json, 'on_your_server', parseLocal),
    notOnYourServerYet: _rows(json, 'not_on_your_server_yet', parseExternal),
  );
}

List<Row> _rows<Row>(
  Map<String, dynamic> json,
  String field,
  Row Function(Map<String, dynamic>) parse,
) {
  final Object? value = json[field];
  if (value is! List) {
    throw FormatException('SearchResponse: falta o no es una lista ($field)');
  }
  return value
      .map((Object? row) {
        if (row is! Map<String, dynamic>) {
          throw FormatException('SearchResponse.$field[]: no es un objeto');
        }
        return parse(row);
      })
      .toList(growable: false);
}

// Los helpers de `catalog_responses.dart` son privados de ese fichero; estos
// son los pocos que la búsqueda necesita.

String _requireString(Map<String, dynamic> json, String field, String context) {
  final Object? value = json[field];
  if (value is String) {
    return value;
  }
  throw FormatException('$context: falta o no es texto ($field)');
}

Map<String, dynamic> _requireMap(
  Map<String, dynamic> json,
  String field,
  String context,
) {
  final Object? value = json[field];
  if (value is Map<String, dynamic>) {
    return value;
  }
  throw FormatException('$context: falta o no es un objeto ($field)');
}

String? _optionalText(Object? value) => value is String ? value : null;

/// `duration_ms` puede llegar como `200000.0` desde un serializador que
/// escribe floats; un número sin parte decimal se acepta.
int? _optionalWholeNumber(Object? value) {
  if (value is int) {
    return value;
  }
  if (value is double && value == value.truncateToDouble()) {
    return value.toInt();
  }
  return null;
}

List<String> _stringList(Object? value) {
  if (value is! List) {
    return const <String>[];
  }
  return value.whereType<String>().toList(growable: false);
}
