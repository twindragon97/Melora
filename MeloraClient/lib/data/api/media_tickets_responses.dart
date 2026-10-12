/// Modelos de `POST /api/v1/media/tickets` (ADR-0011 §7.2, M17 P7).
///
/// Mismo patrón de parseo tolerante a mano que `downloads_responses.dart`:
/// sin generación de código, y un campo con forma inesperada cae al valor
/// más conservador en vez de lanzar.
///
/// El `ticket` nunca se escribe en un log (ADR-0006 §9): es una credencial,
/// no un dato de depuración.
library;

class MediaTicketResponse {
  const MediaTicketResponse({
    required this.assetId,
    required this.profile,
    required this.ticket,
    required this.url,
    required this.expiresAt,
  });

  factory MediaTicketResponse.fromJson(Map<String, dynamic> json) {
    return MediaTicketResponse(
      assetId: _requireString(json, 'asset_id', 'MediaTicketResponse'),
      profile: _requireString(json, 'profile', 'MediaTicketResponse'),
      ticket: _requireString(json, 'ticket', 'MediaTicketResponse'),
      // Ya trae el prefijo `/api/v1` y el `ticket` en la query (ADR-0011
      // §7.2): se usa tal cual, nunca se reconstruye a mano (el defecto que
      // costó M13 en otra ruta).
      url: _requireString(json, 'url', 'MediaTicketResponse'),
      expiresAt: _requireString(json, 'expires_at', 'MediaTicketResponse'),
    );
  }

  final String assetId;
  final String profile;
  final String ticket;
  final String url;
  final String expiresAt;
}

/// Cuerpo `200` de `POST /api/v1/media/tickets`. El lote es parcial a
/// propósito (§7.2): `tickets` puede venir vacío aunque la petición entera
/// sea válida, y eso no es un error, es la respuesta honesta a un lote
/// donde ningún asset era servible.
class MediaTicketsResponse {
  const MediaTicketsResponse({
    required this.tickets,
    required this.unavailableAssetIds,
  });

  factory MediaTicketsResponse.fromJson(Map<String, dynamic> json) {
    final Object? rawTickets = json['tickets'];
    if (rawTickets is! List) {
      throw const FormatException('MediaTicketsResponse: falta tickets');
    }
    return MediaTicketsResponse(
      tickets: rawTickets
          .map(
            (Object? item) => MediaTicketResponse.fromJson(
              item is Map<String, dynamic>
                  ? item
                  : throw const FormatException(
                      'MediaTicketsResponse.tickets[]: elemento que no es un objeto',
                    ),
            ),
          )
          .toList(growable: false),
      unavailableAssetIds: _assetIdsFromUnavailable(json['unavailable']),
    );
  }

  final List<MediaTicketResponse> tickets;

  /// Solo el `asset_id` de cada entrada de `unavailable[]`: §7.2 dice que no
  /// distingue "no existe" de "no disponible", así que este cliente no
  /// necesita guardar más que eso para saber qué referencia no obtuvo
  /// ticket.
  final List<String> unavailableAssetIds;

  /// El ticket para [assetId], o `null` si esta respuesta no trae uno (cayó
  /// en `unavailable`, o nunca se pidió).
  MediaTicketResponse? ticketFor(String assetId) {
    for (final MediaTicketResponse ticket in tickets) {
      if (ticket.assetId == assetId) {
        return ticket;
      }
    }
    return null;
  }
}

List<String> _assetIdsFromUnavailable(Object? value) {
  if (value is! List) {
    return const <String>[];
  }
  final List<String> assetIds = <String>[];
  for (final Object? item in value) {
    if (item is Map<String, dynamic> && item['asset_id'] is String) {
      assetIds.add(item['asset_id'] as String);
    }
  }
  return List.unmodifiable(assetIds);
}

String _requireString(Map<String, dynamic> json, String field, String context) {
  final Object? value = json[field];
  if (value is String) {
    return value;
  }
  throw FormatException('$context: falta o no es texto ($field)');
}
