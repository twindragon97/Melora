/// Modelo del cuerpo `200` de `GET /api/v1/me/sessions`
/// (`docs/specifications/m4-sessions.md` §7.4). Parseo tolerante a mano
/// (ADR-0016 punto 9, ADR-0011 §1), igual que el resto de modelos de M4: un
/// campo que este modelo no lee se ignora, y cualquier campo con un tipo
/// inesperado cae a un valor por defecto seguro en vez de lanzar.
library;

class SessionListItemResponse {
  const SessionListItemResponse({
    required this.id,
    required this.deviceName,
    required this.platform,
    required this.createdAt,
    required this.lastSeenAt,
    required this.rememberDevice,
    required this.isCurrent,
  });

  factory SessionListItemResponse.fromJson(Map<String, dynamic> json) {
    return SessionListItemResponse(
      id: _stringOr(json['id']),
      deviceName: _stringOr(json['device_name']),
      platform: _stringOr(json['platform']),
      createdAt: _dateTimeOr(json['created_at']),
      lastSeenAt: _dateTimeOr(json['last_seen_at']),
      rememberDevice: json['remember_device'] == true,
      isCurrent: json['is_current'] == true,
    );
  }

  final String id;
  final String deviceName;
  final String platform;
  final DateTime createdAt;
  final DateTime lastSeenAt;
  final bool rememberDevice;
  final bool isCurrent;

  /// Una fila sin identificador no se puede revocar ni distinguir de otra:
  /// no es una sesión utilizable, aunque el resto del objeto parseara.
  bool get isWellFormed => id.isNotEmpty;
}

class SessionListResponse {
  const SessionListResponse({required this.items});

  factory SessionListResponse.fromJson(Map<String, dynamic> json) {
    final Object? rawItems = json['items'];
    if (rawItems is! List<dynamic>) {
      return const SessionListResponse(items: <SessionListItemResponse>[]);
    }
    final List<SessionListItemResponse> items = rawItems
        .whereType<Map<String, dynamic>>()
        .map(SessionListItemResponse.fromJson)
        .where((SessionListItemResponse item) => item.isWellFormed)
        .toList();
    return SessionListResponse(items: items);
  }

  final List<SessionListItemResponse> items;
}

String _stringOr(Object? value, [String fallback = '']) {
  return value is String ? value : fallback;
}

DateTime _dateTimeOr(Object? value) {
  if (value is String) {
    final DateTime? parsed = DateTime.tryParse(value);
    if (parsed != null) {
      return parsed;
    }
  }
  return DateTime.fromMillisecondsSinceEpoch(0, isUtc: true);
}
