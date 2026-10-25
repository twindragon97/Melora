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

import '../../domain/track.dart' show Availability;
import '../../domain/server_artwork.dart';
import 'active_bulk.dart';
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
    this.downloadState = Availability.notAvailable,
    this.artwork,
  });

  factory ExternalTrackRow.fromJson(Map<String, dynamic> json) {
    return ExternalTrackRow(
      videoId: _requireIdentity(json, 'video_id', 'ExternalTrackRow'),
      title: _requireString(json, 'title', 'ExternalTrackRow'),
      artists: _stringList(json['artists']),
      albumTitle: _optionalText(json['album_title']),
      // D-112: puede ser `null`.
      durationMs: _optionalWholeNumber(json['duration_ms']),
      explicit: json['explicit'] == true,
      downloadState: _providerRowDownloadState(json['download_state']),
      artwork: ServerArtwork.tryParse(json['artwork']),
    );
  }

  final String videoId;
  final String title;
  final List<String> artists;
  final String? albumTitle;
  final int? durationMs;
  final bool explicit;

  /// `download_state` de las filas del álbum externo (M14 §4): `queued`,
  /// `matching`, `needs_pick`, `failed` o `not_available`. Ausente o
  /// desconocido es `not_available`.
  final Availability downloadState;

  /// Carátula del servidor (m27 §3.1); `null` si falta o no es un objeto.
  final ServerArtwork? artwork;
}

class ExternalArtistRow {
  const ExternalArtistRow({
    required this.browseId,
    required this.name,
    this.catalogArtistId,
    this.artwork,
  });

  factory ExternalArtistRow.fromJson(Map<String, dynamic> json) {
    final Object? rawCatalogArtistId = json['catalog_artist_id'];
    return ExternalArtistRow(
      browseId: _requireIdentity(json, 'browse_id', 'ExternalArtistRow'),
      artwork: ServerArtwork.tryParse(json['artwork']),
      name: _requireString(json, 'name', 'ExternalArtistRow'),
      // Aditivo (M10 v2 §8.3) y opcional: un servidor anterior no lo manda.
      catalogArtistId:
          rawCatalogArtistId is String && rawCatalogArtistId.isNotEmpty
          ? rawCatalogArtistId
          : null,
    );
  }

  final String browseId;
  final String name;

  /// Artista del catálogo al que ya resuelve este canal, si el servidor lo dice.
  final String? catalogArtistId;

  /// Carátula del servidor (m27 §3.1); `null` si falta o no es un objeto.
  final ServerArtwork? artwork;
}

class ExternalAlbumRow {
  const ExternalAlbumRow({
    required this.browseId,
    required this.title,
    required this.artists,
    required this.year,
    this.artwork,
  });

  factory ExternalAlbumRow.fromJson(Map<String, dynamic> json) {
    return ExternalAlbumRow(
      browseId: _requireIdentity(json, 'browse_id', 'ExternalAlbumRow'),
      title: _requireString(json, 'title', 'ExternalAlbumRow'),
      artists: _stringList(json['artists']),
      year: _optionalWholeNumber(json['year']),
      artwork: ServerArtwork.tryParse(json['artwork']),
    );
  }

  final String browseId;
  final String title;
  final List<String> artists;

  /// Entero (`1980`) o `null`; cualquier otra forma se lee como `null`.
  final int? year;

  /// Carátula del servidor (m27 §3.1); `null` si falta o no es un objeto.
  final ServerArtwork? artwork;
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
      artists: _withoutRepeatedArtists(
        _bucket<ArtistSummaryResponse, ExternalArtistRow>(
          _requireMap(json, 'artists', 'SearchResponse'),
          ArtistSummaryResponse.fromJson,
          ExternalArtistRow.fromJson,
        ),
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

/// El servidor ya no repite un artista en las dos listas; esto cubre un
/// servidor que sí lo haga: manda la fila externa, que lleva el canal.
SearchBucket<ArtistSummaryResponse, ExternalArtistRow> _withoutRepeatedArtists(
  SearchBucket<ArtistSummaryResponse, ExternalArtistRow> bucket,
) {
  final Set<String> resolvedIds = <String>{
    for (final ExternalArtistRow row in bucket.notOnYourServerYet)
      ?row.catalogArtistId,
  };
  return SearchBucket<ArtistSummaryResponse, ExternalArtistRow>(
    onYourServer: bucket.onYourServer
        .where(
          (ArtistSummaryResponse artist) => !resolvedIds.contains(artist.id),
        )
        .toList(growable: false),
    notOnYourServerYet: bucket.notOnYourServerYet,
  );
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

/// Campo que da identidad (`video_id`, `browse_id`): vacío o solo espacios cuenta
/// como ausente, igual que una clave que falta ('FormatException'), porque con
/// '' se navegaría a una página sin id.
String _requireIdentity(
  Map<String, dynamic> json,
  String field,
  String context,
) {
  final String value = _requireString(json, field, context);
  if (value.trim().isEmpty) {
    throw FormatException('$context: identidad vacía ($field)');
  }
  return value;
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

String? _nonBlankText(Object? value) =>
    value is String && value.trim().isNotEmpty ? value.trim() : null;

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

// --- Páginas externas de artista y álbum (M7 §3.1.1, D-155) ---

/// Pista de `top_tracks` / `tracks`: o la fila del catálogo (reproducible) o la
/// fila externa (Download). Se distinguen por la clave `track`, que sólo trae
/// la del catálogo: desde S1b ésta también lleva `video_id`, así que ya no
/// sirve como discriminante.
sealed class ExternalPageTrack {
  const ExternalPageTrack();

  factory ExternalPageTrack.fromJson(Map<String, dynamic> json) {
    return json.containsKey('track')
        ? ExternalPageTrackOnServer(TrackListItemResponse.fromJson(json))
        : ExternalPageTrackFromProvider(ExternalTrackRow.fromJson(json));
  }
}

class ExternalPageTrackOnServer extends ExternalPageTrack {
  const ExternalPageTrackOnServer(this.row);

  final TrackListItemResponse row;
}

class ExternalPageTrackFromProvider extends ExternalPageTrack {
  const ExternalPageTrackFromProvider(this.row);

  final ExternalTrackRow row;
}

class ExternalArtistHeader {
  const ExternalArtistHeader({
    required this.browseId,
    required this.name,
    required this.monthlyListeners,
    this.description,
    this.artwork,
  });

  factory ExternalArtistHeader.fromJson(Map<String, dynamic> json) {
    return ExternalArtistHeader(
      browseId: _requireIdentity(json, 'browse_id', 'ExternalArtistHeader'),
      name: _requireString(json, 'name', 'ExternalArtistHeader'),
      monthlyListeners: _optionalText(json['monthly_listeners']),
      description: _nonBlankText(json['description']),
      artwork: ServerArtwork.tryParse(json['artwork']),
    );
  }

  final String browseId;
  final String name;

  /// Texto tal cual lo manda el proveedor (D-52) o `null`.
  final String? monthlyListeners;

  /// Texto plano de «About» (párrafos separados por una línea en blanco), o
  /// `null`.
  final String? description;

  /// Carátula del servidor (m27 §3.1); `null` si falta o no es un objeto.
  final ServerArtwork? artwork;
}

/// Bloque aditivo `on_your_server` de la página externa de un artista.
class ExternalArtistOnServer {
  const ExternalArtistOnServer({
    required this.tracks,
    required this.albums,
    required this.totalTracks,
  });

  /// Es un añadido opcional: un bloque que no es un objeto, o filas que no
  /// se pueden leer, no deben tirar la página entera, así que se descartan
  /// (la sección se oculta si no queda nada).
  static ExternalArtistOnServer? tryParse(Object? value) {
    if (value is! Map<String, dynamic>) {
      return null;
    }
    final Object? rawTotal = value['total_tracks'];
    return ExternalArtistOnServer(
      tracks: _readableRows(value['tracks'], TrackListItemResponse.fromJson),
      albums: _readableRows(value['albums'], AlbumSummaryResponse.fromJson),
      totalTracks: rawTotal is int ? rawTotal : 0,
    );
  }

  final List<TrackListItemResponse> tracks;
  final List<AlbumSummaryResponse> albums;
  final int totalTracks;

  bool get isEmpty => tracks.isEmpty && albums.isEmpty;
}

List<Row> _readableRows<Row>(
  Object? value,
  Row Function(Map<String, dynamic>) parse,
) {
  if (value is! List) {
    return <Row>[];
  }
  final List<Row> rows = <Row>[];
  for (final Object? raw in value) {
    if (raw is! Map<String, dynamic>) {
      continue;
    }
    try {
      rows.add(parse(raw));
    } on FormatException {
      continue;
    }
  }
  return rows;
}

/// `GET /api/v1/external/artists/{browse_id}`. Con [externalStatus] distinto
/// de `ok` el servidor responde `200` con el cuerpo vacío: [artist] es `null`
/// y las listas vienen vacías.
class ExternalArtistPage {
  const ExternalArtistPage({
    required this.artist,
    required this.topTracks,
    required this.albums,
    required this.singles,
    required this.related,
    required this.externalStatus,
    this.canFollowArtist = false,
    this.isFollowed = false,
    this.onYourServer,
  });

  factory ExternalArtistPage.fromJson(Map<String, dynamic> json) {
    final ExternalStatus status = ExternalStatus.fromWire(
      _requireMap(json, 'external', 'ExternalArtistPage')['status'],
    );
    // M10 §7.3: aditivos y opcionales; sin ellos no hay botón.
    final Object? rawActions = json['available_actions'];
    final Object? rawUserState = json['user_state'];
    final Object? rawIsFollowed = rawUserState is Map<String, dynamic>
        ? rawUserState['is_followed']
        : null;
    final Object? artistJson = json['artist'];
    if (artistJson is! Map<String, dynamic> && status == ExternalStatus.ok) {
      throw const FormatException('ExternalArtistPage: falta artist');
    }
    return ExternalArtistPage(
      artist: artistJson is Map<String, dynamic>
          ? ExternalArtistHeader.fromJson(artistJson)
          : null,
      topTracks: _pageRows(json, 'top_tracks', ExternalPageTrack.fromJson),
      albums: _pageRows(json, 'albums', ExternalAlbumRow.fromJson),
      singles: _pageRows(json, 'singles', ExternalAlbumRow.fromJson),
      related: _pageRows(json, 'related', ExternalArtistRow.fromJson),
      externalStatus: status,
      canFollowArtist:
          rawActions is List<dynamic> && rawActions.contains('follow_artist'),
      isFollowed: rawIsFollowed is bool && rawIsFollowed,
      onYourServer: ExternalArtistOnServer.tryParse(json['on_your_server']),
    );
  }

  /// El servidor anuncia `follow_artist`: sin la acción, el botón no se pinta.
  final bool canFollowArtist;

  /// `user_state.is_followed` al servir la página (por identidad, §7.3).
  final bool isFollowed;

  /// Lo que el catálogo ya tiene de este artista (M10 v2 B.5), o `null` si el
  /// servidor no lo manda (página degradada o servidor anterior).
  final ExternalArtistOnServer? onYourServer;

  final ExternalArtistHeader? artist;
  final List<ExternalPageTrack> topTracks;
  final List<ExternalAlbumRow> albums;
  final List<ExternalAlbumRow> singles;
  final List<ExternalArtistRow> related;
  final ExternalStatus externalStatus;
}

class ExternalAlbumHeader {
  const ExternalAlbumHeader({
    required this.browseId,
    required this.title,
    required this.artists,
    required this.year,
    this.artwork,
  });

  factory ExternalAlbumHeader.fromJson(Map<String, dynamic> json) {
    return ExternalAlbumHeader(
      browseId: _requireIdentity(json, 'browse_id', 'ExternalAlbumHeader'),
      title: _requireString(json, 'title', 'ExternalAlbumHeader'),
      artists: _stringList(json['artists']),
      year: _optionalWholeNumber(json['year']),
      artwork: ServerArtwork.tryParse(json['artwork']),
    );
  }

  final String browseId;
  final String title;
  final List<String> artists;

  /// Entero o `null` (§3.1.1).
  final int? year;

  /// Carátula del servidor (m27 §3.1); `null` si falta o no es un objeto.
  final ServerArtwork? artwork;
}

/// `GET /api/v1/external/albums/{browse_id}`; mismo criterio de cuerpo vacío
/// que [ExternalArtistPage].
class ExternalAlbumPage {
  const ExternalAlbumPage({
    required this.album,
    required this.tracks,
    required this.externalStatus,
    this.activeBulk,
    this.supportsBulkDownload = false,
    this.downloadSummary,
    this.canSaveAlbum = false,
    this.isSaved = false,
  });

  factory ExternalAlbumPage.fromJson(Map<String, dynamic> json) {
    final ExternalStatus status = ExternalStatus.fromWire(
      _requireMap(json, 'external', 'ExternalAlbumPage')['status'],
    );
    // M10 §7.13: aditivos y opcionales; sin ellos no hay botón.
    final Object? rawActions = json['available_actions'];
    final Object? rawUserState = json['user_state'];
    final Object? rawIsSaved = rawUserState is Map<String, dynamic>
        ? rawUserState['is_saved']
        : null;
    final Object? albumJson = json['album'];
    if (albumJson is! Map<String, dynamic> && status == ExternalStatus.ok) {
      throw const FormatException('ExternalAlbumPage: falta album');
    }
    return ExternalAlbumPage(
      album: albumJson is Map<String, dynamic>
          ? ExternalAlbumHeader.fromJson(albumJson)
          : null,
      tracks: _pageRows(json, 'tracks', ExternalPageTrack.fromJson),
      externalStatus: status,
      activeBulk: activeBulkFromListBody(json),
      supportsBulkDownload: supportsBulkDownloadFromListBody(json),
      downloadSummary: DownloadSummaryResponse.tryParse(
        json['download_summary'],
      ),
      canSaveAlbum:
          rawActions is List<dynamic> && rawActions.contains('save_album'),
      isSaved: rawIsSaved is bool && rawIsSaved,
    );
  }

  /// `active_bulk` y `download_summary` de M14 §4; `null` si el servidor no
  /// los emite.
  final ActiveBulk? activeBulk;
  final bool supportsBulkDownload;
  final DownloadSummaryResponse? downloadSummary;

  /// El servidor anuncia `save_album`: sin la acción, el botón no se pinta.
  final bool canSaveAlbum;

  /// `user_state.is_saved` al servir la página.
  final bool isSaved;

  final ExternalAlbumHeader? album;
  final List<ExternalPageTrack> tracks;
  final ExternalStatus externalStatus;
}

/// `GET /api/v1/genres/{genre}` (§3.1.3). Sin cabecera propia: el nombre del
/// género lo pone el cliente. Con [externalStatus] distinto de `ok` el
/// servidor responde `200` con `tracks: []`.
class ExternalGenrePage {
  const ExternalGenrePage({
    required this.genre,
    required this.tracks,
    required this.externalStatus,
  });

  factory ExternalGenrePage.fromJson(Map<String, dynamic> json) {
    return ExternalGenrePage(
      genre: _requireString(json, 'genre', 'ExternalGenrePage'),
      tracks: _pageRows(json, 'tracks', ExternalPageTrack.fromJson),
      externalStatus: ExternalStatus.fromWire(
        _requireMap(json, 'external', 'ExternalGenrePage')['status'],
      ),
    );
  }

  final String genre;
  final List<ExternalPageTrack> tracks;
  final ExternalStatus externalStatus;
}

/// Una lista ausente se lee como vacía (el cuerpo vacío de `unavailable`);
/// un elemento que no es objeto es un cuerpo roto.
List<Row> _pageRows<Row>(
  Map<String, dynamic> json,
  String field,
  Row Function(Map<String, dynamic>) parse,
) {
  final Object? value = json[field];
  if (value == null) {
    return <Row>[];
  }
  if (value is! List) {
    throw FormatException('página externa: $field no es una lista');
  }
  return value
      .map((Object? row) {
        if (row is! Map<String, dynamic>) {
          throw FormatException('página externa: $field[] no es un objeto');
        }
        return parse(row);
      })
      .toList(growable: false);
}

/// Solo los estados que una fila del proveedor puede traer; `available` y
/// `downloading` no existen aquí (la fila ya sería del catálogo) y, como
/// cualquier valor desconocido, caen a `not_available`.
Availability _providerRowDownloadState(Object? raw) {
  final Availability? parsed = raw is String
      ? Availability.fromWire(raw)
      : null;
  return switch (parsed) {
    Availability.queued ||
    Availability.matching ||
    Availability.needsPick ||
    Availability.failed => parsed!,
    _ => Availability.notAvailable,
  };
}
