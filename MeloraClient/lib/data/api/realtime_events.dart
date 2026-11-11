/// Eventos del canal `GET /api/v1/events` (`docs/specifications/m19-realtime.md`
/// §2), ya interpretados.
///
/// Las filas y los lotes se entregan como mapas JSON sin tipar: convertirlos
/// en `DownloadListRow` es el trabajo del almacén (C2), que además tiene que
/// leer `attempt` y `progress_seq`, que el modelo REST no conoce. Mantenerlos
/// aquí como mapas evita tocar los parsers REST (un campo nuevo ya rompió una
/// vez al cliente instalado).
library;

import 'dart:convert';

import 'package:flutter/foundation.dart';

import '../../domain/server_artwork.dart';
import 'admin_downloads_queue_repository.dart';

sealed class RealtimeEvent {
  const RealtimeEvent();
}

/// `admin.downloads_queue.changed`: su `data` es el cuerpo completo de
/// `GET /admin/downloads/queue`. Solo lo recibe un admin que leyó la cola hace
/// menos de 90 s.
class AdminDownloadsQueueChangedEvent extends RealtimeEvent {
  const AdminDownloadsQueueChangedEvent(this.queue);

  final AdminDownloadsQueue queue;
}

/// `admin.downloads_account.changed`: el cuerpo de la ficha de una cuenta
/// (§4.3). Su `artwork` viene sin `url` ni `expires_at`.
class AdminDownloadsAccountChangedEvent extends RealtimeEvent {
  const AdminDownloadsAccountChangedEvent(this.queue);

  final AdminAccountQueue queue;
}

/// `admin.download.progress`: progreso de un job en `downloading` de una
/// ficha vigilada. Sin `version`; el orden es `(attempt, seq)`.
class AdminDownloadProgressEvent extends RealtimeEvent {
  const AdminDownloadProgressEvent({
    required this.jobId,
    required this.attempt,
    required this.seq,
    required this.bytesDone,
    required this.bytesTotal,
    required this.phase,
  });

  final String jobId;
  final int attempt;
  final int seq;
  final int bytesDone;

  /// `null` mientras el servidor no sabe el tamaño.
  final int? bytesTotal;
  final String? phase;
}

class RealtimeHello extends RealtimeEvent {
  const RealtimeHello({
    required this.sessionId,
    required this.heartbeatSeconds,
    required this.streamTtlSeconds,
  });

  final String sessionId;
  final int heartbeatSeconds;

  /// Vida restante del access token con el que se abrió el canal (tope 3600).
  final int streamTtlSeconds;
}

class DownloadsSnapshotEvent extends RealtimeEvent {
  const DownloadsSnapshotEvent({
    required this.version,
    required this.rows,
    required this.summary,
    required this.bulks,
    this.pausedByYou,
  });

  final int version;
  final List<Map<String, Object?>> rows;
  final Map<String, Object?> summary;
  final List<Map<String, Object?>> bulks;

  /// S8: `null` si el servidor no lo manda; entonces la etiqueta no cambia.
  final bool? pausedByYou;
}

class DownloadsChangedEvent extends RealtimeEvent {
  const DownloadsChangedEvent({
    required this.version,
    required this.upserts,
    required this.removed,
    required this.bulks,
    required this.summary,
    this.pausedByYou,
  });

  final int version;
  final List<Map<String, Object?>> upserts;

  /// Se aplica **antes** que [upserts].
  final List<Map<String, Object?>> removed;
  final List<Map<String, Object?>> bulks;
  final Map<String, Object?> summary;

  /// S8: `null` si el servidor no lo manda; entonces la etiqueta no cambia.
  final bool? pausedByYou;
}

/// No lleva `version`: va fuera del suelo (§3, regla 5).
class DownloadProgressEvent extends RealtimeEvent {
  const DownloadProgressEvent({
    required this.jobId,
    required this.trackId,
    required this.externalVideoId,
    required this.variantKey,
    required this.attempt,
    required this.progressSeq,
    required this.phase,
    required this.bytesDone,
    required this.bytesTotal,
    required this.percent,
    this.speedBps,
    this.etaS,
  });

  final String jobId;
  final String? trackId;
  final String? externalVideoId;
  final String? variantKey;
  final int? attempt;
  final int? progressSeq;
  final String? phase;
  final int? bytesDone;
  final int? bytesTotal;
  final double? percent;

  /// M16 §1.3: `null` si el servidor no la tiene todavía, o es anterior y no
  /// manda la clave. Un valor que no sea entero se descarta.
  final int? speedBps;
  final int? etaS;
}

/// `artwork.changed` (m27-artwork §2.5). Efímero y sin repetición (ADR-0009).
class ArtworkChangedEvent extends RealtimeEvent {
  const ArtworkChangedEvent(this.items);

  /// Solo los elementos que se pudieron leer: uno malformado se descarta y no
  /// tira a los demás.
  final List<ServerArtwork> items;
}

/// `playlist_import.changed` (m20 §1.9). Sólo **avisa**: no lleva datos de
/// progreso; el cliente relee `GET /me/spotify-imports/{id}`.
class PlaylistImportChangedEvent extends RealtimeEvent {
  const PlaylistImportChangedEvent({
    required this.importId,
    required this.playlistId,
    required this.state,
  });

  final String importId;
  final String? playlistId;

  /// Tal cual el cable: un estado que este cliente no conoce no descarta el
  /// aviso, porque la relectura es la que manda.
  final String? state;
}

/// `account.link_changed` (m21 §1). Sólo **avisa**: no lleva datos de la cuenta;
/// el cliente relee el estado del vínculo.
class AccountLinkChangedEvent extends RealtimeEvent {
  const AccountLinkChangedEvent({required this.provider, required this.state});

  final String provider;

  /// Tal cual el cable: la relectura es la que manda.
  final String? state;
}

/// `lastfm.scrobbling_changed` (M22 §2.6): `data: {}`. Sólo **avisa**; el
/// cliente relee los recuentos y las escuchas recientes.
class LastFmScrobblingChangedEvent extends RealtimeEvent {
  const LastFmScrobblingChangedEvent();
}

/// `lastfm.loved_sync.changed` (M22b §4.3): `data: {state}`. Sólo **avisa**: el
/// estado que se pinta sale de releer `GET .../lastfm`, así que no se guarda el
/// `state` del cable.
class LovedSyncChangedEvent extends RealtimeEvent {
  const LovedSyncChangedEvent();
}

/// `personalization.status_changed` (M23a): `data: {state, reason_code}`. Sólo
/// **avisa**: el estado que se pinta sale de releer `GET .../lastfm`, no del
/// aviso (es efímero y no tiene historial).
class PersonalizationStatusChangedEvent extends RealtimeEvent {
  const PersonalizationStatusChangedEvent();
}

enum PersonalizationScope { mixes, all }

/// `personalization.invalidated` (M23b §9): `data: {scope, mix_ids}`. Sólo
/// **avisa**: el cliente relee mixes y recomendaciones.
class PersonalizationInvalidatedEvent extends RealtimeEvent {
  const PersonalizationInvalidatedEvent({
    required this.scope,
    required this.mixIds,
  });

  final PersonalizationScope scope;

  /// Vacío con [PersonalizationScope.all].
  final List<String> mixIds;
}

/// `account.status_changed` (M24a-2 S5): `data: {status}`. El servidor cierra
/// después todos los canales del usuario. Es una optimización: el cierre puede
/// ganar la carrera, así que la verdad es la siguiente petición autenticada.
class AccountStatusChangedEvent extends RealtimeEvent {
  const AccountStatusChangedEvent({required this.status});

  final String status;

  bool get isDisabled => status == 'disabled';
}

/// `account.permissions_changed` (M24a-2 S5): `data: {permissions_version}`.
/// Sólo **avisa**: el cliente relee `/me/bootstrap`.
class AccountPermissionsChangedEvent extends RealtimeEvent {
  const AccountPermissionsChangedEvent({required this.permissionsVersion});

  final int permissionsVersion;
}

/// `session.revoked` (M24a-2 S5): llega a todos los canales del usuario; el
/// servidor sólo cierra el de [sessionId].
class SessionRevokedEvent extends RealtimeEvent {
  const SessionRevokedEvent({
    required this.sessionId,
    required this.reasonCode,
  });

  final String sessionId;

  /// Tal cual el cable (`account_disabled`, `password_changed`,
  /// `user_revoked`, `user_revoked_others`, `user_revoked_all`...): uno que
  /// este cliente no conoce sólo cambia el texto.
  final String? reasonCode;
}

enum ReauthorizeReason { tokenExpired, sessionInvalid }

class ReauthorizeRequiredEvent extends RealtimeEvent {
  const ReauthorizeRequiredEvent(this.reason);

  final ReauthorizeReason reason;
}

class StreamClosingEvent extends RealtimeEvent {
  const StreamClosingEvent({required this.reason, required this.retryable});

  final String reason;
  final bool retryable;

  bool get isSuperseded => reason == 'superseded';
}

/// Interpreta un mensaje SSE. Devuelve `null` para un tipo desconocido (los
/// servidores nuevos pueden añadir eventos) y para un cuerpo mal formado,
/// que se anota y se descarta sin romper el canal.
RealtimeEvent? parseRealtimeEvent(String eventName, String rawData) {
  try {
    final Object? decoded = jsonDecode(rawData);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('el sobre no es un objeto');
    }
    final Object? payloadRaw = decoded['data'];
    if (payloadRaw is! Map<String, dynamic>) {
      throw const FormatException('falta el objeto data');
    }
    final Map<String, dynamic> payload = payloadRaw;
    switch (eventName) {
      case 'hello':
        return RealtimeHello(
          sessionId: payload['session_id'] as String,
          heartbeatSeconds: payload['heartbeat_s'] as int,
          streamTtlSeconds: payload['stream_ttl_s'] as int,
        );
      case 'downloads.snapshot':
        return DownloadsSnapshotEvent(
          version: payload['version'] as int,
          rows: _maps(payload['rows']),
          summary: _map(payload['summary']),
          bulks: _maps(payload['bulks']),
          pausedByYou: _optionalBool(payload['paused_by_you']),
        );
      case 'downloads.changed':
        return DownloadsChangedEvent(
          version: payload['version'] as int,
          upserts: _maps(payload['upserts']),
          removed: _maps(payload['removed']),
          bulks: _maps(payload['bulks']),
          summary: _map(payload['summary']),
          pausedByYou: _optionalBool(payload['paused_by_you']),
        );
      case 'download.progress':
        return DownloadProgressEvent(
          jobId: payload['job_id'] as String,
          trackId: payload['track_id'] as String?,
          externalVideoId: payload['external_video_id'] as String?,
          variantKey: payload['variant_key'] as String?,
          attempt: payload['attempt'] as int?,
          progressSeq: payload['progress_seq'] as int?,
          phase: payload['phase'] as String?,
          bytesDone: payload['bytes_done'] as int?,
          bytesTotal: payload['bytes_total'] as int?,
          percent: (payload['percent'] as num?)?.toDouble(),
          speedBps: _intOrNull(payload['speed_bps']),
          etaS: _intOrNull(payload['eta_s']),
        );
      case 'artwork.changed':
        final Object? rawItems = payload['items'];
        if (rawItems is! List) {
          throw const FormatException('falta la lista items');
        }
        return ArtworkChangedEvent(<ServerArtwork>[
          for (final Object? item in rawItems)
            if (ServerArtwork.tryParse(item) case final ServerArtwork parsed)
              parsed,
        ]);
      case 'playlist_import.changed':
        return PlaylistImportChangedEvent(
          importId: payload['import_id'] as String,
          playlistId: payload['playlist_id'] as String?,
          state: payload['state'] as String?,
        );
      case 'account.link_changed':
        return AccountLinkChangedEvent(
          provider: payload['provider'] as String,
          state: payload['state'] as String?,
        );
      case 'lastfm.scrobbling_changed':
        return const LastFmScrobblingChangedEvent();
      case 'lastfm.loved_sync.changed':
        return const LovedSyncChangedEvent();
      case 'personalization.status_changed':
        return const PersonalizationStatusChangedEvent();
      case 'personalization.invalidated':
        final Object? rawIds = payload['mix_ids'];
        return PersonalizationInvalidatedEvent(
          // Un alcance que este cliente no conoce se trata como `all`: releer
          // de más es inocuo, perder un aviso deja el mix viejo.
          // Ausente es lo mismo; un tipo que no es texto sí es una carga rota.
          scope: switch (payload['scope']) {
            'mixes' => PersonalizationScope.mixes,
            null || String() => PersonalizationScope.all,
            _ => throw const FormatException('scope no es texto'),
          },
          mixIds: <String>[
            if (rawIds is List)
              for (final Object? id in rawIds)
                if (id is String) id,
          ],
        );
      case 'account.status_changed':
        return AccountStatusChangedEvent(status: payload['status'] as String);
      case 'account.permissions_changed':
        return AccountPermissionsChangedEvent(
          permissionsVersion: payload['permissions_version'] as int,
        );
      case 'session.revoked':
        return SessionRevokedEvent(
          sessionId: payload['session_id'] as String,
          reasonCode: payload['reason_code'] as String?,
        );
      case 'reauthorize_required':
        return ReauthorizeRequiredEvent(switch (payload['reason']) {
          'token_expired' => ReauthorizeReason.tokenExpired,
          'session_invalid' => ReauthorizeReason.sessionInvalid,
          _ => throw const FormatException('reason desconocido'),
        });
      case 'stream_closing':
        return StreamClosingEvent(
          reason: payload['reason'] as String,
          retryable: payload['retryable'] as bool,
        );
      case 'admin.downloads_queue.changed':
        return AdminDownloadsQueueChangedEvent(
          AdminDownloadsQueue.fromJson(payload),
        );
      case 'admin.downloads_account.changed':
        return AdminDownloadsAccountChangedEvent(
          AdminAccountQueue.fromJson(payload),
        );
      case 'admin.download.progress':
        return AdminDownloadProgressEvent(
          jobId: payload['job_id'] as String,
          attempt: payload['attempt'] as int,
          seq: payload['seq'] as int,
          bytesDone: payload['bytes_done'] as int,
          bytesTotal: payload['bytes_total'] as int?,
          phase: payload['phase'] as String?,
        );
      default:
        return null;
    }
  } on Object catch (error) {
    // Un evento roto no debe tirar el canal, pero tampoco pasar en silencio.
    // Solo el tipo del error: `FormatException.toString()` cita el texto
    // fuente, que viene de la red.
    debugPrint(
      'RealtimeChannel: evento "${loggableEventName(eventName)}" descartado '
      '(${error.runtimeType})',
    );
    return null;
  }
}

/// Longitud máxima del nombre de un evento en el registro: viene de la red.
const int kLoggedEventNameLength = 64;

final RegExp _controlCharacters = RegExp(r'[\u0000-\u001F\u007F-\u009F]');

/// El nombre de un evento para el registro: sin caracteres de control (un
/// salto de línea falsificaría una entrada) y recortado a
/// [kLoggedEventNameLength] unidades UTF-16 sin partir un par sustituto.
String loggableEventName(String eventName) {
  final String clean = eventName.replaceAll(_controlCharacters, '?');
  if (clean.length <= kLoggedEventNameLength) {
    return clean;
  }
  int end = kLoggedEventNameLength;
  final int lastUnit = clean.codeUnitAt(end - 1);
  if (lastUnit >= 0xD800 && lastUnit <= 0xDBFF) {
    end--;
  }
  return '${clean.substring(0, end)}…';
}

/// Un opcional que no es booleano (o falta) cuenta como ausente: no descarta
/// el evento.
bool? _optionalBool(Object? value) => value is bool ? value : null;

int? _intOrNull(Object? value) => value is int ? value : null;

Map<String, Object?> _map(Object? value) =>
    Map<String, Object?>.from(value! as Map<dynamic, dynamic>);

List<Map<String, Object?>> _maps(Object? value) => <Map<String, Object?>>[
  for (final Object? item in value! as List<dynamic>)
    Map<String, Object?>.from(item! as Map<dynamic, dynamic>),
];
