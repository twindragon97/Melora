import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/lastfm_status_response.dart';
import 'package:melora_client/domain/lastfm.dart';

/// Cuerpos con la forma literal de `docs/specifications/m21-lastfm-link.md`
/// §1.1: todas las claves están siempre, a `null` si no aplican.
Map<String, dynamic> _body({
  required String state,
  String? username,
  String? linkedAt,
  Map<String, dynamic>? pending,
  String? lastFailure,
  String instanceState = 'configured',
  List<String>? missingSettings,
}) => <String, dynamic>{
  'state': state,
  'username': username,
  'linked_at': linkedAt,
  'pending': pending,
  'last_failure': lastFailure,
  'instance': <String, dynamic>{
    'state': instanceState,
    'missing_settings': missingSettings,
  },
  'manage_apps_url': 'https://www.last.fm/settings/applications',
};

void main() {
  group('personalization (M23a)', () {
    PersonalizationReadiness readinessOf(Object? personalization) =>
        parseLastFmStatus(<String, dynamic>{
          'state': 'linked',
          'username': 'joel',
          'personalization': ?personalization,
        }).readiness;

    Map<String, dynamic> personalization(String state, String reason) =>
        <String, dynamic>{
          'state': state,
          'reason_code': reason,
          'evaluated_at': '2026-10-29T12:00:00.000000Z',
        };

    test('cada estado del contrato', () {
      expect(
        readinessOf(personalization('insufficient', 'insufficient_signals')),
        PersonalizationReadiness.insufficient,
      );
      expect(
        readinessOf(personalization('warming', 'generation_not_available')),
        PersonalizationReadiness.warming,
      );
      expect(
        readinessOf(personalization('ready', 'ready')),
        PersonalizationReadiness.ready,
      );
    });

    test('sin vínculo y evaluated_at nulo', () {
      final LastFmStatus status = parseLastFmStatus(<String, dynamic>{
        'state': 'not_linked',
        'personalization': <String, dynamic>{
          'state': 'insufficient',
          'reason_code': 'not_linked',
          'evaluated_at': null,
        },
      });
      expect(status.readiness, PersonalizationReadiness.insufficient);
    });

    test('clave ausente o de tipo inesperado cae a insufficient', () {
      expect(readinessOf(null), PersonalizationReadiness.insufficient);
      expect(readinessOf('warming'), PersonalizationReadiness.insufficient);
      expect(
        readinessOf(<String, dynamic>{}),
        PersonalizationReadiness.insufficient,
      );
    });

    test('valor de state desconocido cae a insufficient', () {
      expect(
        readinessOf(personalization('brand_new', 'whatever')),
        PersonalizationReadiness.insufficient,
      );
    });
  });

  group('scrobbling (M22 §2.1)', () {
    Map<String, dynamic> linked(Object? scrobbling, {bool withKey = true}) =>
        <String, dynamic>{
          ..._body(state: 'linked', username: 'joel_rocks'),
          if (withKey) 'scrobbling': scrobbling,
        };

    test('forma literal de §2.1', () {
      final LastFmStatus status = parseLastFmStatus(
        linked(<String, dynamic>{
          'unconfirmed': 3,
          'discarded': 1,
          'undelivered': 5,
        }),
      );
      expect(status.linkState, LastFmLinkState.linked);
      expect(
        status.scrobbling,
        const LastFmScrobbling(unconfirmed: 3, discarded: 1, undelivered: 5),
      );
    });

    test('not_linked con scrobbling null (forma literal de §2.1)', () {
      final LastFmStatus status = parseLastFmStatus(<String, dynamic>{
        ..._body(state: 'not_linked'),
        'scrobbling': null,
      });
      expect(status.linkState, LastFmLinkState.notLinked);
      expect(status.scrobbling, isNull);
    });

    test('un servidor sin la clave no rompe y el estado sigue mandando', () {
      final LastFmStatus status = parseLastFmStatus(
        linked(null, withKey: false),
      );
      expect(status.linkState, LastFmLinkState.linked);
      expect(status.username, 'joel_rocks');
      expect(status.scrobbling, isNull);
    });

    test('un state sin scrobbling y uno con él se distinguen por state', () {
      // Con la clave presente pero state not_linked, sigue siendo not_linked.
      final LastFmStatus status = parseLastFmStatus(<String, dynamic>{
        ..._body(state: 'not_linked'),
        'scrobbling': <String, dynamic>{
          'unconfirmed': 1,
          'discarded': 0,
          'undelivered': 1,
        },
      });
      expect(status.linkState, LastFmLinkState.notLinked);
    });

    for (final (String, Object?) odd in <(String, Object?)>[
      ('cadena', 'x'),
      ('lista', <int>[1, 2, 3]),
      (
        'recuento como cadena',
        <String, dynamic>{'unconfirmed': '3', 'discarded': 1, 'undelivered': 5},
      ),
      (
        'recuento negativo',
        <String, dynamic>{'unconfirmed': -1, 'discarded': 1, 'undelivered': 5},
      ),
      (
        'recuento decimal',
        <String, dynamic>{'unconfirmed': 1.5, 'discarded': 1, 'undelivered': 5},
      ),
      (
        'falta un recuento',
        <String, dynamic>{'unconfirmed': 3, 'discarded': 1},
      ),
    ]) {
      test('tipos raros (${odd.$1}) dan null sin lanzar', () {
        final LastFmStatus status = parseLastFmStatus(linked(odd.$2));
        expect(status.linkState, LastFmLinkState.linked);
        expect(status.scrobbling, isNull);
      });
    }
  });

  test('not_configured, con missing_settings para quien administra', () {
    final LastFmStatus status = parseLastFmStatus(
      _body(
        state: 'not_configured',
        instanceState: 'not_configured',
        missingSettings: <String>['MELORA_LASTFM_API_KEY'],
      ),
    );
    expect(status.linkState, LastFmLinkState.notConfigured);
    expect(status.instance!.isConfigured, isFalse);
    expect(status.instance!.missingSettings, <String>['MELORA_LASTFM_API_KEY']);
    expect(status.pending, isNull);
    expect(status.manageAppsUrl, 'https://www.last.fm/settings/applications');
  });

  test('not_linked, con y sin last_failure', () {
    final LastFmStatus plain = parseLastFmStatus(_body(state: 'not_linked'));
    expect(plain.linkState, LastFmLinkState.notLinked);
    expect(plain.lastFailure, isNull);
    expect(plain.instance!.isConfigured, isTrue);
    expect(plain.instance!.missingSettings, isNull);

    final Map<String, LastFmLinkFailure> failures = <String, LastFmLinkFailure>{
      'expired': LastFmLinkFailure.expired,
      'already_linked_elsewhere': LastFmLinkFailure.alreadyLinkedElsewhere,
      'rejected': LastFmLinkFailure.rejected,
      'provider_error': LastFmLinkFailure.providerError,
      'otra_cosa_nueva': LastFmLinkFailure.unknown,
    };
    failures.forEach((String wire, LastFmLinkFailure expected) {
      final LastFmStatus status = parseLastFmStatus(
        _body(state: 'not_linked', lastFailure: wire),
      );
      expect(status.linkState, LastFmLinkState.notLinked);
      expect(status.lastFailure, expected);
    });
  });

  test('pending trae authorize_url, expires_at y callback_available', () {
    final LastFmStatus status = parseLastFmStatus(
      _body(
        state: 'pending',
        pending: <String, dynamic>{
          'authorize_url': 'https://www.last.fm/api/auth/?api_key=k&token=t',
          'expires_at': '2026-10-29T12:00:00Z',
          'callback_available': true,
        },
      ),
    );
    expect(status.linkState, LastFmLinkState.pending);
    expect(
      status.pending,
      LastFmPending(
        authorizeUrl: 'https://www.last.fm/api/auth/?api_key=k&token=t',
        expiresAt: DateTime.utc(2026, 10, 29, 12),
        callbackAvailable: true,
      ),
    );
  });

  test('linked y auth_error traen username y linked_at', () {
    for (final (String wire, LastFmLinkState expected)
        in <(String, LastFmLinkState)>[
          ('linked', LastFmLinkState.linked),
          ('auth_error', LastFmLinkState.authError),
        ]) {
      final LastFmStatus status = parseLastFmStatus(
        _body(
          state: wire,
          username: 'joelrocks99',
          linkedAt: '2026-10-01T08:30:00Z',
        ),
      );
      expect(status.linkState, expected);
      expect(status.username, 'joelrocks99');
      expect(status.linkedAt, DateTime.utc(2026, 10, 1, 8, 30));
      expect(status.pending, isNull);
    }
  });

  test('un state desconocido es unknown y no lanza', () {
    final LastFmStatus status = parseLastFmStatus(_body(state: 'suspended'));
    expect(status.linkState, LastFmLinkState.unknown);
  });

  test('state ausente o de otro tipo es unknown', () {
    expect(
      parseLastFmStatus(<String, dynamic>{}).linkState,
      LastFmLinkState.unknown,
    );
    expect(
      parseLastFmStatus(<String, dynamic>{'state': 7}).linkState,
      LastFmLinkState.unknown,
    );
  });

  test('el tipo lo decide state, no la presencia de claves', () {
    // `username` presente pero state not_linked: sigue siendo not_linked.
    final LastFmStatus status = parseLastFmStatus(
      _body(state: 'not_linked', username: 'fantasma'),
    );
    expect(status.linkState, LastFmLinkState.notLinked);
  });

  test('las claves extra se ignoran', () {
    final Map<String, dynamic> body = _body(state: 'not_linked')
      ..['campo_futuro'] = <String, dynamic>{'x': 1}
      ..['otro'] = 3;
    (body['instance'] as Map<String, dynamic>)['extra'] = true;
    final LastFmStatus status = parseLastFmStatus(body);
    expect(status.linkState, LastFmLinkState.notLinked);
  });

  test('claves a null o con tipo inesperado no lanzan', () {
    final LastFmStatus status = parseLastFmStatus(<String, dynamic>{
      'state': 'linked',
      'username': null,
      'linked_at': 'no es una fecha',
      'pending': 'texto',
      'last_failure': 5,
      'instance': null,
      'manage_apps_url': null,
    });
    expect(status.linkState, LastFmLinkState.linked);
    expect(status.username, isNull);
    expect(status.linkedAt, isNull);
    expect(status.pending, isNull);
    expect(status.lastFailure, isNull);
    expect(status.instance, isNull);
    expect(status.manageAppsUrl, isNull);
  });
}
