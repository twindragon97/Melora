/// Repositorio de `/api/v1/me/bulk-downloads…` (M14 C1,
/// `m14-download-all.md` §4 y ADR-0011 §10.8 con la enmienda M14).
///
/// Solo capa de API: crear (o unirse a) un lote, previsualizarlo sin efectos,
/// leer los lotes propios y cancelar. Nada de controlador ni de interfaz.
///
/// Decodificación **tolerante**: las claves desconocidas se ignoran y un valor
/// de enumeración desconocido cae a un valor seguro ([BulkState.inProgress],
/// [BulkSourceKind.unknown]) en vez de invalidar la respuesta. Lo único que
/// invalida un cuerpo es lo que impide actuar: un `result` que no se conoce o
/// un lote sin `id`.
///
/// El id de la fuente viaja en el **cuerpo** JSON, y el `bulk_id` en la ruta
/// va escapado (`Uri.encodeComponent`), como pide el contrato del §4.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'active_bulk.dart';
import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_responses.dart' show DownloadSummaryResponse;

export 'active_bulk.dart';

/// Tipo de lista que se descarga entera (§4).
enum BulkSourceKind {
  playlist('playlist'),
  album('album'),

  /// Canciones que te gustan; el id es el literal `liked`.
  liked('liked'),

  /// Álbum del proveedor; el id es el `browseId` de YouTube Music.
  externalAlbum('external_album'),

  /// Un `kind` que este cliente no conoce. Solo se lee, nunca se envía.
  unknown('');

  const BulkSourceKind(this.wire);

  final String wire;

  static BulkSourceKind fromWire(Object? value) {
    for (final BulkSourceKind kind in values) {
      if (kind != unknown && kind.wire == value) {
        return kind;
      }
    }
    return unknown;
  }
}

/// Origen de un lote: `{kind, id}`.
class BulkSource {
  const BulkSource({required this.kind, required this.id});

  /// La fuente de "Canciones que te gustan": `id` es el literal `liked`.
  const BulkSource.liked() : kind = BulkSourceKind.liked, id = 'liked';

  factory BulkSource.fromJson(Map<String, dynamic> json) {
    final Object? id = json['id'];
    return BulkSource(
      kind: BulkSourceKind.fromWire(json['kind']),
      id: id is String ? id : '',
    );
  }

  final BulkSourceKind kind;
  final String id;

  Map<String, Object?> toJson() => <String, Object?>{
    'kind': kind.wire,
    'id': id,
  };
}

/// `bulk = {id, source, state, created_at, item_count, download_summary,
/// revision}` (§4).
class BulkSummary {
  const BulkSummary({
    required this.id,
    required this.source,
    required this.state,
    required this.createdAt,
    required this.itemCount,
    required this.downloadSummary,
    required this.revision,
  });

  /// Solo `id` es imprescindible; el resto se lee con valores seguros.
  factory BulkSummary.fromJson(Map<String, dynamic> json) {
    final Object? id = json['id'];
    if (id is! String || id.isEmpty) {
      throw const FormatException('BulkSummary: falta id');
    }
    final Object? source = json['source'];
    final Object? createdAt = json['created_at'];
    final Object? itemCount = json['item_count'];
    final Object? revision = json['revision'];
    return BulkSummary(
      id: id,
      source: source is Map<String, dynamic>
          ? BulkSource.fromJson(source)
          : const BulkSource(kind: BulkSourceKind.unknown, id: ''),
      state: BulkState.fromWire(json['state']),
      createdAt: createdAt is String
          ? DateTime.tryParse(createdAt)?.toUtc()
          : null,
      itemCount: itemCount is int ? itemCount : 0,
      downloadSummary: DownloadSummaryResponse.tryParse(
        json['download_summary'],
      ),
      revision: revision is int ? revision : null,
    );
  }

  final String id;
  final BulkSource source;
  final BulkState state;
  final DateTime? createdAt;
  final int itemCount;
  final DownloadSummaryResponse? downloadSummary;
  final int? revision;
}

/// Cómo terminó pedir un lote.
sealed class StartBulkOutcome {
  const StartBulkOutcome();
}

/// `201 created`: lote nuevo.
class BulkCreated extends StartBulkOutcome {
  const BulkCreated(this.bulk);

  final BulkSummary bulk;
}

/// `200 joined`: había un lote activo de la misma lista y el usuario se unió
/// a él (mismo `bulk.id`, D-217).
class BulkJoined extends StartBulkOutcome {
  const BulkJoined(this.bulk);

  final BulkSummary bulk;
}

/// `200 nothing_missing`: todo estaba ya en el servidor; no se creó nada.
class BulkNothingMissing extends StartBulkOutcome {
  const BulkNothingMissing(this.downloadSummary);

  final DownloadSummaryResponse? downloadSummary;
}

/// `200` de `POST /me/bulk-downloads/preview`, sin efectos (§4).
///
/// [fitsToday] y [later] solo los calcula el servidor para álbumes externos
/// (D-219); en las demás fuentes pueden venir `null`.
class BulkPreview {
  const BulkPreview({
    required this.wouldJoin,
    required this.total,
    required this.missing,
    required this.externalMissing,
    required this.fitsToday,
    required this.later,
  });

  factory BulkPreview.fromJson(Map<String, dynamic> json) {
    final Object? wouldJoin = json['would_join'];
    return BulkPreview(
      wouldJoin: wouldJoin is bool && wouldJoin,
      total: _intOr(json['total'], 0),
      missing: _intOr(json['missing'], 0),
      externalMissing: _intOr(json['external_missing'], 0),
      fitsToday: _optionalInt(json['fits_today']),
      later: _optionalInt(json['later']),
    );
  }

  final bool wouldJoin;
  final int total;
  final int missing;
  final int externalMissing;
  final int? fitsToday;
  final int? later;
}

/// Cuerpo del `409 bulk.deferral_not_acknowledged`: cuántas canciones caben
/// hoy en el tope diario y cuántas se aplazan (D-219).
class BulkDeferral {
  const BulkDeferral({required this.fitsToday, required this.later});

  final int fitsToday;
  final int later;
}

enum BulkDownloadsErrorCode {
  /// 403: la sesión no tiene `downloads.request`.
  forbidden,

  /// 404: la lista no es visible o el lote no existe o es ajeno (uniforme).
  notFound,

  /// 429: límite de ritmo.
  rateLimited,

  /// 422: cuerpo mal formado (p. ej. `item_order` distinto de `null`).
  validation,

  /// 409 `bulk.deferral_not_acknowledged`: hay que avisar al usuario y
  /// reintentar con `acknowledge_deferral: true`. El detalle va en
  /// [BulkDownloadsFailure.deferral].
  deferralNotAcknowledged,

  /// Sin respuesta del servidor: sin conexión, timeout o corte.
  network,

  /// El servidor contestó algo que el cliente no distingue (409 con otro
  /// código, 5xx…).
  unexpected,

  /// 2xx con un cuerpo que no encaja con el contrato.
  invalidResponse,
}

sealed class BulkDownloadsResult<T> {
  const BulkDownloadsResult();
}

class BulkDownloadsSuccess<T> extends BulkDownloadsResult<T> {
  const BulkDownloadsSuccess(this.value);

  final T value;
}

class BulkDownloadsFailure<T> extends BulkDownloadsResult<T> {
  const BulkDownloadsFailure(this.code, {this.deferral});

  final BulkDownloadsErrorCode code;

  /// Solo con [BulkDownloadsErrorCode.deferralNotAcknowledged].
  final BulkDeferral? deferral;
}

const String _deferralWireCode = 'bulk.deferral_not_acknowledged';

abstract class BulkDownloadsRepository {
  /// `POST /me/bulk-downloads`. [acknowledgeDeferral] solo se pone a `true`
  /// tras enseñar el aviso del tope diario (D-219).
  Future<BulkDownloadsResult<StartBulkOutcome>> start({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  });

  /// `POST /me/bulk-downloads/preview`: mismo cuerpo, sin efectos.
  Future<BulkDownloadsResult<BulkPreview>> preview({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  });

  /// `GET /me/bulk-downloads`: lotes activos y terminales dentro de retención.
  Future<BulkDownloadsResult<List<BulkSummary>>> list({
    required String baseUrl,
  });

  /// `GET /me/bulk-downloads/{bulk_id}`.
  Future<BulkDownloadsResult<BulkSummary>> get({
    required String baseUrl,
    required String bulkId,
  });

  /// `POST /me/bulk-downloads/{bulk_id}/cancel`: idempotente.
  Future<BulkDownloadsResult<BulkSummary>> cancel({
    required String baseUrl,
    required String bulkId,
  });
}

class DioBulkDownloadsRepository implements BulkDownloadsRepository {
  const DioBulkDownloadsRepository(this._dio);

  final Dio _dio;

  @override
  Future<BulkDownloadsResult<StartBulkOutcome>> start({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  }) {
    final Map<String, Object?>? body = _requestBody(
      source,
      acknowledgeDeferral,
    );
    if (body == null) {
      return Future<BulkDownloadsResult<StartBulkOutcome>>.value(
        const BulkDownloadsFailure<StartBulkOutcome>(
          BulkDownloadsErrorCode.validation,
        ),
      );
    }
    return _read<StartBulkOutcome>(
      () => _dio.post<dynamic>(_root(baseUrl), data: body),
      _parseStart,
    );
  }

  @override
  Future<BulkDownloadsResult<BulkPreview>> preview({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  }) {
    final Map<String, Object?>? body = _requestBody(
      source,
      acknowledgeDeferral,
    );
    if (body == null) {
      return Future<BulkDownloadsResult<BulkPreview>>.value(
        const BulkDownloadsFailure<BulkPreview>(
          BulkDownloadsErrorCode.validation,
        ),
      );
    }
    return _read<BulkPreview>(
      () => _dio.post<dynamic>('${_root(baseUrl)}/preview', data: body),
      BulkPreview.fromJson,
    );
  }

  @override
  Future<BulkDownloadsResult<List<BulkSummary>>> list({
    required String baseUrl,
  }) {
    return _read<List<BulkSummary>>(() => _dio.get<dynamic>(_root(baseUrl)), (
      Map<String, dynamic> body,
    ) {
      final Object? rawItems = body['items'];
      if (rawItems is! List<dynamic>) {
        throw const FormatException('BulkDownloads: falta items');
      }
      return <BulkSummary>[
        for (final Object? raw in rawItems)
          BulkSummary.fromJson(_map(raw, 'lote')),
      ];
    });
  }

  @override
  Future<BulkDownloadsResult<BulkSummary>> get({
    required String baseUrl,
    required String bulkId,
  }) {
    return _read<BulkSummary>(
      () => _dio.get<dynamic>(_bulkPath(baseUrl, bulkId)),
      _parseBulkEnvelope,
    );
  }

  @override
  Future<BulkDownloadsResult<BulkSummary>> cancel({
    required String baseUrl,
    required String bulkId,
  }) {
    return _read<BulkSummary>(
      () => _dio.post<dynamic>('${_bulkPath(baseUrl, bulkId)}/cancel'),
      _parseBulkEnvelope,
    );
  }

  /// `item_order` va siempre `null`: el orden lo da el servidor y arrastrar
  /// es M15 (cualquier otro valor da 422). `null` si [source] no se puede
  /// enviar (`kind` desconocido o id vacío).
  Map<String, Object?>? _requestBody(
    BulkSource source,
    bool acknowledgeDeferral,
  ) {
    if (source.kind == BulkSourceKind.unknown || source.id.isEmpty) {
      return null;
    }
    return <String, Object?>{
      'source': source.toJson(),
      'item_order': null,
      'scope': 'missing',
      'acknowledge_deferral': acknowledgeDeferral,
    };
  }

  StartBulkOutcome _parseStart(Map<String, dynamic> body) {
    switch (body['result']) {
      case 'created':
        return BulkCreated(BulkSummary.fromJson(_map(body['bulk'], 'bulk')));
      case 'joined':
        return BulkJoined(BulkSummary.fromJson(_map(body['bulk'], 'bulk')));
      case 'nothing_missing':
        return BulkNothingMissing(
          DownloadSummaryResponse.tryParse(body['download_summary']),
        );
    }
    throw const FormatException('BulkDownloads: result desconocido');
  }

  /// `{bulk: {...}}` según el §4; si el servidor devolviera el lote desnudo
  /// (`{id, ...}`) también se acepta.
  BulkSummary _parseBulkEnvelope(Map<String, dynamic> body) {
    final Object? nested = body['bulk'];
    return BulkSummary.fromJson(nested is Map<String, dynamic> ? nested : body);
  }

  Future<BulkDownloadsResult<T>> _read<T>(
    Future<Response<dynamic>> Function() request,
    T Function(Map<String, dynamic> body) parse,
  ) async {
    try {
      final Object? body = (await request()).data;
      if (body is! Map<String, dynamic>) {
        return BulkDownloadsFailure<T>(BulkDownloadsErrorCode.invalidResponse);
      }
      return BulkDownloadsSuccess<T>(parse(body));
    } on DioException catch (exception) {
      return _failure<T>(exception);
    } on FormatException {
      return BulkDownloadsFailure<T>(BulkDownloadsErrorCode.invalidResponse);
    }
  }

  BulkDownloadsFailure<T> _failure<T>(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return BulkDownloadsFailure<T>(BulkDownloadsErrorCode.network);
    }
    final Object? body = response.data;
    final Map<String, dynamic>? problem = body is Map<String, dynamic>
        ? body
        : null;
    if (problem?['code'] == _deferralWireCode) {
      final BulkDeferral? deferral = _deferral(problem!);
      return deferral == null
          ? BulkDownloadsFailure<T>(BulkDownloadsErrorCode.invalidResponse)
          : BulkDownloadsFailure<T>(
              BulkDownloadsErrorCode.deferralNotAcknowledged,
              deferral: deferral,
            );
    }
    return BulkDownloadsFailure<T>(switch (response.statusCode) {
      403 => BulkDownloadsErrorCode.forbidden,
      404 => BulkDownloadsErrorCode.notFound,
      422 => BulkDownloadsErrorCode.validation,
      429 => BulkDownloadsErrorCode.rateLimited,
      _ => BulkDownloadsErrorCode.unexpected,
    });
  }

  /// `fits_today` y `later` van en la raíz del problema o, por tolerancia, en
  /// un objeto `details`.
  BulkDeferral? _deferral(Map<String, dynamic> problem) {
    final Object? details = problem['details'];
    for (final Map<String, dynamic> holder in <Map<String, dynamic>>[
      problem,
      if (details is Map<String, dynamic>) details,
    ]) {
      final Object? fitsToday = holder['fits_today'];
      final Object? later = holder['later'];
      if (fitsToday is int && later is int) {
        return BulkDeferral(fitsToday: fitsToday, later: later);
      }
    }
    return null;
  }

  String _bulkPath(String baseUrl, String bulkId) =>
      '${_root(baseUrl)}/${Uri.encodeComponent(bulkId)}';

  String _root(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/me/bulk-downloads';
  }
}

Map<String, dynamic> _map(Object? value, String what) {
  if (value is! Map<String, dynamic>) {
    throw FormatException('BulkDownloads: $what no es objeto');
  }
  return value;
}

int _intOr(Object? value, int fallback) => value is int ? value : fallback;

int? _optionalInt(Object? value) => value is int ? value : null;

final Provider<BulkDownloadsRepository> bulkDownloadsRepositoryProvider =
    Provider<BulkDownloadsRepository>((Ref ref) {
      return DioBulkDownloadsRepository(ref.watch(sessionDioProvider));
    });
