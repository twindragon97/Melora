import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/lastfm_status_response.dart';
import 'package:melora_client/domain/lastfm.dart';

Map<String, dynamic> _body({Object? proRequired, Object? pausedReason}) {
  return <String, dynamic>{
    'state': 'linked',
    'username': 'joel_rocks',
    'linked_at': '2026-10-30T10:00:00Z',
    'pending': null,
    'last_failure': null,
    'instance': <String, dynamic>{
      'state': 'configured',
      'missing_settings': null,
      'pro_required': ?proRequired,
    },
    'manage_apps_url': 'https://www.last.fm/settings/applications',
    'personalization': <String, dynamic>{
      'state': 'insufficient',
      'reason_code': 'lastfm_pro_required',
    },
    'loved_sync': <String, dynamic>{
      'state': 'paused',
      'paused_reason': pausedReason,
      'total': 3,
      'added': 1,
      'pending': 2,
      'needs_pick': 0,
      'not_found': 0,
      'failed': 0,
      'last_synced_at': null,
      'sync_now_available_at': null,
    },
  };
}

void main() {
  test('pro_required true: la instancia sigue configurada', () {
    final LastFmStatus status = parseLastFmStatus(_body(proRequired: true));

    expect(status.instance!.proRequired, isTrue);
    expect(status.instance!.isConfigured, isTrue);
  });

  test('pro_required false', () {
    final LastFmStatus status = parseLastFmStatus(_body(proRequired: false));

    expect(status.instance!.proRequired, isFalse);
  });

  test('un cuerpo antiguo sin la clave se lee como false y no rompe', () {
    final LastFmStatus status = parseLastFmStatus(_body());

    expect(status.instance!.proRequired, isFalse);
    expect(status.instance!.isConfigured, isTrue);
    expect(status.linkState, LastFmLinkState.linked);
  });

  test('un valor que no es booleano se lee como false', () {
    final LastFmStatus status = parseLastFmStatus(_body(proRequired: 'yes'));

    expect(status.instance!.proRequired, isFalse);
  });

  test('paused_reason lastfm_pro_required tiene su propio motivo', () {
    final LastFmStatus status = parseLastFmStatus(
      _body(proRequired: true, pausedReason: 'lastfm_pro_required'),
    );

    expect(
      status.lovedSync!.pausedReason,
      LastFmLovedSyncPausedReason.lastFmProRequired,
    );
  });

  test('la igualdad de la instancia distingue proRequired', () {
    expect(
      const LastFmInstance(isConfigured: true, proRequired: true),
      isNot(const LastFmInstance(isConfigured: true)),
    );
  });
}
