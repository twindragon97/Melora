/// Repositorio de `/api/v1/me/mixes…` y `/api/v1/me/recommendations/home`
/// (M23b C1, `m23b-generation.md` §8).
///
/// Compatibilidad (§8.1): contra un servidor sin las rutas, un `404` de lista o
/// de recomendaciones es "vacío", no error. Un `kind` desconocido (M23c añadirá
/// más) descarta ese mix; una fila mala descarta sólo esa fila.
library;

import 'package:dio/dio.dart';

import '../../domain/server_artwork.dart';
import 'catalog_responses.dart'
    show AlbumSummaryResponse, TrackListItemResponse;
import 'playlists_repository.dart' show parsePlaylistArtworkTiles;

/// Tipos de mix que este cliente sabe pintar. El cable es `daily`,
/// `discovery`, `deep_cuts`, `artist`, `genre` y `radio` (M23c §5).
enum MixKind {
  daily,
  discovery,
  deepCuts,
  artist,
  genre,
  radio;

  /// `null` para lo que no se reconoce: el llamador descarta ese mix. Es el
  /// único discriminador del tipo: `seed`, `title` y `origin` nunca deciden.
  static MixKind? tryParse(Object? wire) => switch (wire) {
    'daily' => MixKind.daily,
    'discovery' => MixKind.discovery,
    'deep_cuts' => MixKind.deepCuts,
    'artist' => MixKind.artist,
    'genre' => MixKind.genre,
    'radio' => MixKind.radio,
    _ => null,
  };
}

/// `origin` de un mix: los de sistema salen del trabajo periódico, los
/// `on_demand` son radios pedidas por el usuario.
enum MixOrigin {
  system,
  onDemand;

  /// Ausente o desconocido es `system` (servidor viejo).
  static MixOrigin parse(Object? wire) =>
      wire == 'on_demand' ? MixOrigin.onDemand : MixOrigin.system;
}

/// Semilla de un mix de artista, género o radio. `kind` queda como texto: una
/// semilla nueva no debe romper el parseo.
class MixSeed {
  const MixSeed({required this.kind, required this.name});

  /// `null` si no es objeto o le falta un campo: la semilla es decoración y
  /// no descarta la fila.
  static MixSeed? tryParse(Object? raw) {
    if (raw is! Map<String, dynamic>) {
      return null;
    }
    final Object? kind = raw['kind'];
    final Object? name = raw['name'];
    if (kind is! String || name is! String) {
      return null;
    }
    return MixSeed(kind: kind, name: name);
  }

  final String kind;
  final String name;
}

class MixSummary {
  const MixSummary({
    required this.id,
    required this.kind,
    required this.slot,
    required this.generatedAt,
    required this.itemCount,
    required this.artistNames,
    this.artwork = const <ServerArtwork>[],
    this.title,
    this.seed,
    this.origin = MixOrigin.system,
    this.isFilling = false,
  });

  /// `null` si el `kind` no se conoce o falta un campo obligatorio: un mix
  /// raro no debe tirar la lista entera.
  static MixSummary? tryParse(Object? raw) {
    if (raw is! Map<String, dynamic>) {
      return null;
    }
    final MixKind? kind = MixKind.tryParse(raw['kind']);
    final Object? id = raw['id'];
    final Object? slot = raw['slot'];
    final Object? generatedAt = raw['generated_at'];
    final Object? itemCount = raw['item_count'];
    final DateTime? parsedAt = generatedAt is String
        ? DateTime.tryParse(generatedAt)?.toUtc()
        : null;
    if (kind == null ||
        id is! String ||
        slot is! int ||
        parsedAt == null ||
        itemCount is! int) {
      return null;
    }
    final Object? rawNames = raw['artist_names'];
    return MixSummary(
      id: id,
      kind: kind,
      slot: slot,
      generatedAt: parsedAt,
      itemCount: itemCount,
      artistNames: rawNames is List<dynamic>
          ? <String>[
              for (final Object? name in rawNames)
                if (name is String) name,
            ]
          : const <String>[],
      artwork: parsePlaylistArtworkTiles(raw['artwork']),
      title: raw['title'] is String ? raw['title'] as String : null,
      seed: MixSeed.tryParse(raw['seed']),
      origin: MixOrigin.parse(raw['origin']),
      isFilling: raw['is_filling'] == true,
    );
  }

  final String id;
  final MixKind kind;
  final int slot;
  final DateTime generatedAt;
  final int itemCount;
  final List<String> artistNames;

  /// Teselas del mosaico: 0, 1 o 4, como las de una playlist.
  final List<ServerArtwork> artwork;

  /// `null` en filas anteriores a 0051 o con servidor viejo: la reserva es
  /// `mixCardTitle(kind, slot)`.
  final String? title;
  final MixSeed? seed;
  final MixOrigin origin;

  /// La radio aún se está llenando ("Building your radio...").
  final bool isFilling;
}

class MixDetail {
  const MixDetail({
    required this.summary,
    required this.version,
    required this.items,
    this.generation,
  });

  final MixSummary summary;
  final int version;

  /// Generación vigente, la que usa el guardado como playlist (§6); `null`
  /// con servidor viejo.
  final int? generation;

  /// Filas planas (`local_track_row`), sin la envoltura de las playlists.
  final List<TrackListItemResponse> items;
}

class BecauseYouPlayed {
  const BecauseYouPlayed({
    required this.seedArtistName,
    required this.isNew,
    required this.albums,
  });

  /// `null` si falta el artista semilla.
  static BecauseYouPlayed? tryParse(Object? raw) {
    if (raw is! Map<String, dynamic>) {
      return null;
    }
    final Object? name = raw['seed_artist_name'];
    if (name is! String) {
      return null;
    }
    return BecauseYouPlayed(
      seedArtistName: name,
      isNew: raw['is_new'] == true,
      albums: _parseList<AlbumSummaryResponse>(
        raw['albums'],
        AlbumSummaryResponse.fromJson,
      ),
    );
  }

  final String seedArtistName;
  final bool isNew;
  final List<AlbumSummaryResponse> albums;
}

class HomeRecommendations {
  const HomeRecommendations({
    this.quickPicks = const <TrackListItemResponse>[],
    this.becauseYouPlayed,
  });

  static const HomeRecommendations empty = HomeRecommendations();

  final List<TrackListItemResponse> quickPicks;
  final BecauseYouPlayed? becauseYouPlayed;
}

/// Desde qué entidad se pide una radio. C6 sólo usa `track`; álbum y artista
/// son C7.
enum RadioEntryKind {
  track('track'),
  album('album'),
  artist('artist');

  const RadioEntryKind(this.wire);

  final String wire;
}

enum MixesErrorCode {
  /// 404 `mix.not_found` (inexistente o ajeno), o la entidad de una radio.
  notFound,

  /// 409 `conflict.radio_unavailable`: sin Last.fm vinculado.
  radioUnavailable,

  /// 429: demasiadas radios pedidas por minuto.
  rateLimited,

  /// 429 `rate_limit.radio_daily`: tope diario de radios nuevas (D-325.1).
  /// Sin `Retry-After`: reintentar enseguida no sirve.
  radioDailyLimit,
  network,
  unexpected,
  invalidResponse,
}

sealed class MixesResult<T> {
  const MixesResult();
}

class MixesSuccess<T> extends MixesResult<T> {
  const MixesSuccess(this.value);

  final T value;
}

class MixesFailure<T> extends MixesResult<T> {
  const MixesFailure(this.code);

  final MixesErrorCode code;
}

/// Lo que lanzan los proveedores cuando el repositorio devuelve un fallo.
class MixesLoadException implements Exception {
  const MixesLoadException(this.code);

  final MixesErrorCode code;

  @override
  String toString() => 'MixesLoadException($code)';
}

abstract class MixesRepository {
  Future<MixesResult<List<MixSummary>>> listMixes({required String baseUrl});

  Future<MixesResult<MixDetail>> getMix({
    required String baseUrl,
    required String mixId,
  });

  Future<MixesResult<HomeRecommendations>> homeRecommendations({
    required String baseUrl,
  });

  /// `POST /me/radios` (m23c §4.5): el `200` (ya existía y está fresca) y el
  /// `202` (nueva o regenerándose) traen lo mismo, así que no se distinguen.
  Future<MixesResult<MixSummary>> startRadio({
    required String baseUrl,
    required RadioEntryKind entryKind,
    required String entryId,
  });
}

class DioMixesRepository implements MixesRepository {
  const DioMixesRepository(this._dio);

  final Dio _dio;

  @override
  Future<MixesResult<List<MixSummary>>> listMixes({required String baseUrl}) {
    return _send<List<MixSummary>>(
      () => _dio.get<dynamic>('${_root(baseUrl)}/me/mixes'),
      (Map<String, dynamic> body) =>
          _parseList<MixSummary>(body['mixes'], MixSummary.tryParse),
      onNotFound: const <MixSummary>[],
    );
  }

  @override
  Future<MixesResult<MixDetail>> getMix({
    required String baseUrl,
    required String mixId,
  }) {
    return _send<MixDetail>(
      () => _dio.get<dynamic>(
        '${_root(baseUrl)}/me/mixes/${Uri.encodeComponent(mixId)}',
      ),
      (Map<String, dynamic> body) {
        final MixSummary? summary = MixSummary.tryParse(body);
        final Object? version = body['version'];
        if (summary == null || version is! int) {
          throw const FormatException('Mixes: detalle sin resumen o versión');
        }
        return MixDetail(
          summary: summary,
          version: version,
          generation: body['generation'] is int
              ? body['generation'] as int
              : null,
          items: _parseList<TrackListItemResponse>(
            body['items'],
            TrackListItemResponse.fromJson,
          ),
        );
      },
    );
  }

  @override
  Future<MixesResult<HomeRecommendations>> homeRecommendations({
    required String baseUrl,
  }) {
    return _send<HomeRecommendations>(
      () => _dio.get<dynamic>('${_root(baseUrl)}/me/recommendations/home'),
      (Map<String, dynamic> body) => HomeRecommendations(
        quickPicks: _parseList<TrackListItemResponse>(
          body['quick_picks'],
          TrackListItemResponse.fromJson,
        ),
        becauseYouPlayed: BecauseYouPlayed.tryParse(body['because_you_played']),
      ),
      onNotFound: HomeRecommendations.empty,
    );
  }

  @override
  Future<MixesResult<MixSummary>> startRadio({
    required String baseUrl,
    required RadioEntryKind entryKind,
    required String entryId,
  }) {
    return _send<MixSummary>(
      () => _dio.post<dynamic>(
        '${_root(baseUrl)}/me/radios',
        data: <String, String>{
          'entry_kind': entryKind.wire,
          'entry_id': entryId,
        },
      ),
      (Map<String, dynamic> body) {
        final MixSummary? summary = MixSummary.tryParse(body['mix']);
        if (summary == null) {
          throw const FormatException('Mixes: radio sin resumen de mix');
        }
        return summary;
      },
    );
  }

  /// `problem+json` con `code` en la raíz; también se acepta el anidado en
  /// `error`, como en el resto de repositorios.
  String? _problemCode(Object? body) {
    if (body is! Map<String, dynamic>) {
      return null;
    }
    final Object? nested = body['error'];
    final Object? code = nested is Map<String, dynamic>
        ? nested['code']
        : body['code'];
    return code is String ? code : null;
  }

  String _root(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1';
  }

  /// [onNotFound]: si se da, un `404` es ese valor (servidor sin la ruta);
  /// si no, es [MixesErrorCode.notFound].
  Future<MixesResult<T>> _send<T>(
    Future<Response<dynamic>> Function() request,
    T Function(Map<String, dynamic> body) parse, {
    T? onNotFound,
  }) async {
    try {
      final Response<dynamic> response = await request();
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return MixesFailure<T>(MixesErrorCode.invalidResponse);
      }
      return MixesSuccess<T>(parse(body));
    } on DioException catch (exception) {
      final Response<dynamic>? response = exception.response;
      if (response == null) {
        return MixesFailure<T>(MixesErrorCode.network);
      }
      if (response.statusCode == 404) {
        return onNotFound is T
            ? MixesSuccess<T>(onNotFound)
            : MixesFailure<T>(MixesErrorCode.notFound);
      }
      if (response.statusCode == 409 &&
          _problemCode(response.data) == 'conflict.radio_unavailable') {
        return MixesFailure<T>(MixesErrorCode.radioUnavailable);
      }
      if (response.statusCode == 429) {
        if (_problemCode(response.data) == 'rate_limit.radio_daily') {
          return MixesFailure<T>(MixesErrorCode.radioDailyLimit);
        }
        return MixesFailure<T>(MixesErrorCode.rateLimited);
      }
      return MixesFailure<T>(MixesErrorCode.unexpected);
    } on FormatException {
      return MixesFailure<T>(MixesErrorCode.invalidResponse);
    }
  }
}

/// Ausente o no lista ⇒ vacía. Un elemento que no es objeto o que [parse]
/// rechaza (`FormatException` o `null`) se descarta sin tirar los demás.
List<T> _parseList<T extends Object>(
  Object? raw,
  T? Function(Map<String, dynamic> json) parse,
) {
  if (raw is! List<dynamic>) {
    return <T>[];
  }
  final List<T> parsed = <T>[];
  for (final Object? element in raw) {
    if (element is! Map<String, dynamic>) {
      continue;
    }
    try {
      final T? value = parse(element);
      if (value != null) {
        parsed.add(value);
      }
    } on FormatException {
      continue;
    }
  }
  return parsed;
}
