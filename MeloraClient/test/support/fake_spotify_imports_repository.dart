// Doble de `SpotifyImportsRepository` para las pruebas de la importación (M20
// C3). Cada llamada se resuelve con un manejador que la prueba sustituye; por
// defecto la vista previa y el sondeo no responden nunca, así la prueba decide
// cuándo avanza el flujo.

import 'dart:async';

import 'package:melora_client/data/api/spotify_imports_repository.dart';

typedef PreviewHandler =
    Future<SpotifyImportResult<SpotifyImportPreview>> Function(String url);
typedef CreateHandler =
    Future<SpotifyImportResult<SpotifyImport>> Function({
      required String url,
      required bool download,
      required bool allowDuplicate,
    });
typedef GetHandler =
    Future<SpotifyImportResult<SpotifyImport>> Function(String importId);

class FakeSpotifyImportsRepository implements SpotifyImportsRepository {
  PreviewHandler onPreview = (_) => Completer<Never>().future;
  CreateHandler onCreate =
      ({required url, required download, required allowDuplicate}) =>
          Completer<Never>().future;
  GetHandler onGet = (_) => Completer<Never>().future;

  /// Registro de llamadas, en orden: `preview`, `create`, `get`.
  final List<String> calls = <String>[];

  /// Parámetros del último `create`.
  bool? lastDownload;
  bool? lastAllowDuplicate;

  @override
  Future<SpotifyImportResult<SpotifyImportPreview>> preview({
    required String baseUrl,
    required String url,
  }) {
    calls.add('preview');
    return onPreview(url);
  }

  @override
  Future<SpotifyImportResult<SpotifyImport>> create({
    required String baseUrl,
    required String url,
    required bool download,
    bool allowDuplicate = false,
  }) {
    calls.add('create');
    lastDownload = download;
    lastAllowDuplicate = allowDuplicate;
    return onCreate(
      url: url,
      download: download,
      allowDuplicate: allowDuplicate,
    );
  }

  @override
  Future<SpotifyImportResult<SpotifyImport>> get({
    required String baseUrl,
    required String importId,
  }) {
    calls.add('get');
    return onGet(importId);
  }

  /// Por defecto no hay importaciones activas.
  Future<SpotifyImportResult<List<SpotifyImport>>> Function() onListActive =
      () async =>
          const SpotifyImportSuccess<List<SpotifyImport>>(<SpotifyImport>[]);

  @override
  Future<SpotifyImportResult<List<SpotifyImport>>> listActive({
    required String baseUrl,
  }) {
    calls.add('listActive');
    return onListActive();
  }

  /// Por defecto el enlace de álbum no responde nunca.
  Future<SpotifyImportResult<SpotifyAlbumLinkOutcome>> Function(String url)
  onLinkAlbum = (_) => Completer<Never>().future;

  @override
  Future<SpotifyImportResult<SpotifyAlbumLinkOutcome>> linkAlbum({
    required String baseUrl,
    required String url,
  }) {
    calls.add('linkAlbum');
    return onLinkAlbum(url);
  }

  /// Por defecto el enlace de canción no responde nunca.
  Future<SpotifyImportResult<SpotifyTrackLinkOutcome>> Function(String url)
  onLinkTrack = (_) => Completer<Never>().future;

  @override
  Future<SpotifyImportResult<SpotifyTrackLinkOutcome>> linkTrack({
    required String baseUrl,
    required String url,
  }) {
    calls.add('linkTrack');
    return onLinkTrack(url);
  }
}

SpotifyImportPreview samplePreview({
  bool isPersonalizedMix = false,
  bool canDownload = true,
  int skippedLocal = 0,
  int skippedEpisode = 0,
  bool nameTruncated = false,
  List<AlreadyImportedPlaylist> alreadyImported = const [],
}) => SpotifyImportPreview(
  spotifyId: '37i9dQZF1DX4UtSsGT1Sbe',
  name: 'All Out 80s',
  nameTruncated: nameTruncated,
  descriptionTruncated: false,
  ownerName: 'Spotify',
  total: 150,
  skippedLocal: skippedLocal,
  skippedEpisode: skippedEpisode,
  isPersonalizedMix: isPersonalizedMix,
  sample: const [
    SpotifySampleTrack(
      title: 'Take On Me',
      artists: ['a-ha'],
      durationMs: 225000,
    ),
  ],
  alreadyImported: alreadyImported,
  canDownload: canDownload,
);

SpotifyImport sampleJob({
  SpotifyImportState state = SpotifyImportState.reading,
  SpotifyImportFailure? failure,
  SpotifyImportCounts counts = const SpotifyImportCounts(),
  String? playlistId,
}) => SpotifyImport(
  id: 'imp-1',
  state: state,
  failureClass: failure,
  spotifyId: '37i9dQZF1DX4UtSsGT1Sbe',
  spotifyUrl: 'https://open.spotify.com/playlist/37i9dQZF1DX4UtSsGT1Sbe',
  playlistId: playlistId,
  name: 'All Out 80s',
  downloadRequested: true,
  isPersonalizedMix: false,
  counts: counts,
  createdAt: DateTime.utc(2026, 10, 29),
);
