/// Cuerpo de `GET /api/v1/albums/{ref}` (vista única de álbum, §2.3).
///
/// Las filas de `items` son la unión de la página externa: la del catálogo
/// lleva la clave `track`, la del proveedor no. Hay **un solo parser de filas**
/// ([ExternalPageTrack.fromJson]) y ninguna otra parte decide el tipo de fila.
library;

import '../../domain/server_artwork.dart';
import 'active_bulk.dart';
import 'catalog_responses.dart' show DownloadSummaryResponse;
import 'search_responses.dart' show ExternalPageTrack, ExternalStatus;

/// De dónde sirvió el servidor la página (§2.2). Un valor desconocido no
/// rompe la pantalla: la fuente no decide ninguna acción en el cliente.
enum AlbumPageSource {
  catalog,
  copy,
  youtubeMusic,
  unknown;

  static AlbumPageSource fromWire(Object? value) => switch (value) {
    'catalog' => AlbumPageSource.catalog,
    'copy' => AlbumPageSource.copy,
    'youtube_music' => AlbumPageSource.youtubeMusic,
    _ => AlbumPageSource.unknown,
  };
}

class AlbumPageArtist {
  const AlbumPageArtist({required this.name, this.id, this.browseId});

  final String name;
  final String? id;
  final String? browseId;
}

class AlbumPageHeader {
  const AlbumPageHeader({
    required this.canonicalRef,
    required this.title,
    required this.artists,
    this.albumId,
    this.browseId,
    this.year,
    this.releaseDate,
    this.releaseType,
    this.edition,
    this.totalTracks,
    this.artwork,
  });

  factory AlbumPageHeader.fromJson(Map<String, dynamic> json) {
    final Object? rawArtists = json['artists'];
    final String canonicalRef = _requireIdentity(json, 'canonical_ref');
    final bool isYoutubeMusicRef = canonicalRef.startsWith('ytm:');
    if (isYoutubeMusicRef && _nonBlank(json['browse_id']) == null) {
      throw const FormatException('AlbumPageHeader: ytm: sin browse_id');
    }
    if (!isYoutubeMusicRef && _nonBlank(json['album_id']) == null) {
      throw const FormatException('AlbumPageHeader: UUID sin album_id');
    }
    return AlbumPageHeader(
      canonicalRef: canonicalRef,
      title: _requireText(json, 'title'),
      artists: rawArtists is List
          ? <AlbumPageArtist>[
              for (final Object? raw in rawArtists)
                if (raw is Map<String, dynamic> && raw['name'] is String)
                  AlbumPageArtist(
                    name: raw['name'] as String,
                    id: _nonBlank(raw['id']),
                    browseId: _nonBlank(raw['browse_id']),
                  ),
            ]
          : const <AlbumPageArtist>[],
      albumId: _nonBlank(json['album_id']),
      browseId: _nonBlank(json['browse_id']),
      year: _wholeNumber(json['year']),
      releaseDate: _nonBlank(json['release_date']),
      releaseType: _nonBlank(json['release_type']),
      edition: _nonBlank(json['edition']),
      totalTracks: _wholeNumber(json['total_tracks']),
      artwork: ServerArtwork.tryParse(json['artwork']),
    );
  }

  /// `ytm:{browse_id}` o el UUID (§1.2): la identidad que el servidor da a la
  /// página, que puede no ser la pedida.
  final String canonicalRef;
  final String title;
  final List<AlbumPageArtist> artists;

  /// Copia o álbum del servidor; `null` en vivo.
  final String? albumId;

  /// Copia o vivo; `null` en un álbum sólo del servidor.
  final String? browseId;
  final int? year;
  final String? releaseDate;
  final String? releaseType;
  final String? edition;
  final int? totalTracks;
  final ServerArtwork? artwork;

  String get artistNames =>
      artists.map((AlbumPageArtist artist) => artist.name).join(', ');
}

class AlbumPage {
  const AlbumPage({
    required this.album,
    required this.items,
    required this.externalStatus,
    required this.source,
    this.isSaved = false,
    this.availableActions = const <String>[],
    this.supportsBulkDownload = false,
    this.activeBulk,
    this.downloadSummary,
    this.version,
  });

  factory AlbumPage.fromJson(Map<String, dynamic> json) {
    final Object? external = json['external'];
    if (external is! Map<String, dynamic>) {
      throw const FormatException('AlbumPage: falta external');
    }
    final ExternalStatus status = ExternalStatus.fromWire(external['status']);
    final Object? albumJson = json['album'];
    if (albumJson is! Map<String, dynamic> && status == ExternalStatus.ok) {
      throw const FormatException('AlbumPage: falta album');
    }
    final Object? rawItems = json['items'];
    if (rawItems is! List && status == ExternalStatus.ok) {
      throw const FormatException('AlbumPage: falta items');
    }
    final Object? rawUserState = json['user_state'];
    final Object? rawIsSaved = rawUserState is Map<String, dynamic>
        ? rawUserState['is_saved']
        : null;
    final Object? rawActions = json['available_actions'];
    return AlbumPage(
      album: albumJson is Map<String, dynamic>
          ? AlbumPageHeader.fromJson(albumJson)
          : null,
      items: <ExternalPageTrack>[
        if (rawItems is List)
          for (final Object? raw in rawItems)
            ExternalPageTrack.fromJson(_requireRow(raw)),
      ],
      externalStatus: status,
      source: AlbumPageSource.fromWire(json['source']),
      isSaved: rawIsSaved is bool && rawIsSaved,
      availableActions: rawActions is List
          ? rawActions.whereType<String>().toList(growable: false)
          : const <String>[],
      supportsBulkDownload: supportsBulkDownloadFromListBody(json),
      activeBulk: activeBulkFromListBody(json),
      downloadSummary: DownloadSummaryResponse.tryParse(
        json['download_summary'],
      ),
      version: _wholeNumber(json['version']),
    );
  }

  final AlbumPageHeader? album;
  final List<ExternalPageTrack> items;
  final ExternalStatus externalStatus;
  final AlbumPageSource source;
  final bool isSaved;
  final List<String> availableActions;
  final bool supportsBulkDownload;
  final ActiveBulk? activeBulk;

  /// Resumen de descargas **del servidor** (§2.3); `null` si falta o está roto.
  final DownloadSummaryResponse? downloadSummary;

  /// Versión de «mis descargas» (ADR-0027): la compara el sondeo de filas vivas.
  final int? version;

  /// El servidor decide la acción (D257 §3.2.5); el cliente sólo la lee.
  bool get canSaveAlbum => availableActions.contains('save_album');
}

Map<String, dynamic> _requireRow(Object? raw) {
  if (raw is Map<String, dynamic>) {
    return raw;
  }
  throw const FormatException('AlbumPage.items[]: no es un objeto');
}

String _requireText(Map<String, dynamic> json, String field) {
  final Object? value = json[field];
  if (value is String) {
    return value;
  }
  throw FormatException('AlbumPageHeader: falta o no es texto ($field)');
}

String _requireIdentity(Map<String, dynamic> json, String field) {
  final String value = _requireText(json, field);
  if (value.trim().isEmpty) {
    throw FormatException('AlbumPageHeader: identidad vacía ($field)');
  }
  return value;
}

String? _nonBlank(Object? value) =>
    value is String && value.trim().isNotEmpty ? value : null;

int? _wholeNumber(Object? value) {
  if (value is int) {
    return value;
  }
  if (value is double && value == value.truncateToDouble()) {
    return value.toInt();
  }
  return null;
}
