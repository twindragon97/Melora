// Pantalla «Providers» de administración, la
// tabla de verdad del chip y el subtítulo de su fila. Las filas salen de
// `fromJson` sobre la forma exacta de `GET /admin/providers`; nada del mock debe
// ser alcanzable. El botón «Test» y sus cinco resultados.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart' show SystemChannels;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_providers_repository.dart';
import 'package:melora_client/data/api/server_stats_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_providers_view.dart'
    show providersRereadInterval;
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/admin/server_admin_entries.dart';
import 'package:melora_client/state/admin_providers_provider.dart';
import 'package:melora_client/state/provider_test_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';

class _AdminSession extends FakeSignedInSession {
  /// `server.maintenance.run`: lo que habilita el botón «Test».
  static bool canTest = false;

  @override
  SessionState build() => super.build().copyWith(
    permissions: <Permission>{
      Permission.usersRead,
      Permission.serverStatusRead,
      if (canTest) Permission.serverMaintenanceRun,
    },
  );
}

class _FakeProviders implements AdminProvidersRepository {
  Object? body = _body();
  bool fails = false;
  bool forbidden = false;
  Completer<void>? gate;
  int calls = 0;

  /// Lo que contesta el POST del Test, con la forma real del servidor.
  ProviderTestOutcome testOutcome = ProviderTestDone.fromJson(
    _testBody('ok', latencyMs: 312),
  )!;
  Completer<void>? testGate;
  final List<ProviderKind> tested = <ProviderKind>[];
  void Function()? onTested;

  @override
  Future<ProviderTestOutcome> testProvider({
    required String baseUrl,
    required ProviderKind kind,
  }) async {
    tested.add(kind);
    await testGate?.future;
    onTested?.call();
    return testOutcome;
  }

  @override
  Future<AdminProvidersResult> fetchProviders({required String baseUrl}) async {
    calls++;
    await gate?.future;
    if (forbidden) {
      return const AdminProvidersForbidden();
    }
    if (fails) {
      return const AdminProvidersFailure();
    }
    return AdminProvidersApplied.fromJson(body) ??
        const AdminProvidersFailure();
  }
}

/// Resultados de Test ya hechos: el reloj de las pruebas no avanza
/// `DateTime.now()`, así que la antigüedad se siembra.
class _SeededTests extends ProviderTestController {
  _SeededTests(this.entries);

  final Map<ProviderKind, ProviderTestEntry> entries;

  @override
  Map<ProviderKind, ProviderTestEntry> build() {
    super.build();
    return entries;
  }
}

class _NoStats implements ServerStatsRepository {
  @override
  Future<ServerStatsResult> fetchStats({required String baseUrl}) async =>
      const ServerStatsFailure();
}

String _iso(Duration ago) =>
    DateTime.now().toUtc().subtract(ago).toIso8601String();

String _ahead(Duration ahead) =>
    DateTime.now().toUtc().add(ahead).toIso8601String();

String _clock(String iso) {
  final DateTime t = DateTime.parse(iso).toLocal();
  return '${t.hour.toString().padLeft(2, '0')}:'
      '${t.minute.toString().padLeft(2, '0')}';
}

Map<String, dynamic> _yt({
  Map<String, dynamic>? failure,
  String? success,
  Map<String, dynamic>? brake,
}) => <String, dynamic>{
  'id': 'youtube_music',
  'configuration': 'not_required',
  'last_failure': failure,
  'last_success_at': success,
  'brake': ?brake,
};

Map<String, dynamic> _sp({Map<String, dynamic>? failure, String? success}) =>
    <String, dynamic>{
      'id': 'spotify_import',
      'configuration': 'not_required',
      'last_failure': failure,
      'last_success_at': success,
    };

Map<String, dynamic> _fm({
  String configuration = 'configured',
  String? stopReason,
  String? stoppedAt,
  String? limitedUntil,
  String? proRequiredSince,
  int links = 0,
}) => <String, dynamic>{
  'id': 'lastfm',
  'configuration': configuration,
  'gate': <String, dynamic>{
    'stop_reason': stopReason,
    'stopped_at': stoppedAt,
    'rate_limited_until': limitedUntil,
    'pro_required_since': proRequiredSince,
  },
  'links_needing_reconnect': links,
};

Map<String, dynamic> _fail(String failureClass, Duration ago) =>
    <String, dynamic>{'class': failureClass, 'at': _iso(ago)};

Map<String, dynamic> _body({
  Map<String, dynamic>? yt,
  Map<String, dynamic>? sp,
  Map<String, dynamic>? fm,
}) => <String, dynamic>{
  'providers': <Map<String, dynamic>>[yt ?? _yt(), sp ?? _sp(), fm ?? _fm()],
};

/// Cuerpo de `POST /admin/providers/{id}/test`.
Map<String, dynamic> _testBody(
  String result, {
  String? reason,
  int? latencyMs,
}) => <String, dynamic>{
  'provider': 'lastfm',
  'result': result,
  'reason': reason,
  'latency_ms': latencyMs,
  'checked_at': '2026-11-12T12:00:00Z',
};

ProviderTestOutcome _outcome(String result, {String? reason, int? latencyMs}) =>
    ProviderTestDone.fromJson(
      _testBody(result, reason: reason, latencyMs: latencyMs),
    )!;

ProviderReport _report(Map<String, dynamic> json) =>
    ProviderReport.fromJson(json)!;

late _FakeProviders _repo;

Future<void> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  Widget? home,
  bool settle = true,
  List<Override> extraOverrides = const <Override>[],
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2400)
      : const Size(1500, 2000);
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(shell),
    sessionControllerProvider.overrideWith(_AdminSession.new),
    adminProvidersRepositoryProvider.overrideWithValue(_repo),
    serverStatsRepositoryProvider.overrideWithValue(_NoStats()),
    ...extraOverrides,
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        home: home ?? const AdminScreen(section: 'providers'),
      ),
    ),
  );
  if (settle) {
    await tester.pump();
    await tester.pump();
  }
}

void _expectNoMock() {
  expect(find.textContaining('catalog & search'), findsNothing);
  expect(find.textContaining('audio download'), findsNothing);
  expect(find.text('Download sources'), findsNothing);
  expect(find.text('Needs update'), findsNothing);
  expect(find.text('Authentication error'), findsNothing);
}

void main() {
  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    _AdminSession.canTest = false;
    _repo = _FakeProviders();
  });

  group('tabla de verdad del chip', () {
    ProviderChip chip(Map<String, dynamic> json) => providerChip(_report(json));

    test('YouTube Music: brake no nulo -> Slowed down', () {
      final Map<String, dynamic> brake = <String, dynamic>{
        'level': 1,
        'until': _ahead(const Duration(minutes: 20)),
        'reason': 'rate_limited',
      };
      expect(chip(_yt(brake: brake)), ProviderChip.slowedDown);
    });

    test('YouTube Music: upstream_changed posterior al éxito -> Requires '
        'update', () {
      expect(
        chip(
          _yt(
            failure: _fail('upstream_changed', const Duration(hours: 1)),
            success: _iso(const Duration(hours: 2)),
          ),
        ),
        ProviderChip.requiresUpdate,
      );
    });

    test('YouTube Music: otro fallo posterior -> Having problems', () {
      expect(
        chip(
          _yt(
            failure: _fail('rate_limited', const Duration(hours: 1)),
            success: _iso(const Duration(hours: 2)),
          ),
        ),
        ProviderChip.havingProblems,
      );
    });

    test('YouTube Music: un fallo sin ningún éxito cuenta', () {
      expect(
        chip(_yt(failure: _fail('forbidden', const Duration(hours: 1)))),
        ProviderChip.havingProblems,
      );
    });

    test('YouTube Music: fallo anterior al éxito, o ninguno -> Working', () {
      expect(
        chip(
          _yt(
            failure: _fail('upstream_changed', const Duration(hours: 3)),
            success: _iso(const Duration(hours: 1)),
          ),
        ),
        ProviderChip.working,
      );
      expect(chip(_yt()), ProviderChip.working);
    });

    test('Spotify: provider_changed posterior al éxito -> Requires update', () {
      expect(
        chip(
          _sp(
            failure: _fail('provider_changed', const Duration(hours: 1)),
            success: _iso(const Duration(hours: 2)),
          ),
        ),
        ProviderChip.requiresUpdate,
      );
    });

    test('Spotify: otro fallo posterior -> Having problems', () {
      expect(
        chip(_sp(failure: _fail('upstream_timeout', const Duration(hours: 1)))),
        ProviderChip.havingProblems,
      );
    });

    test('Spotify: fallo seguido de un éxito, o ninguno -> Working', () {
      expect(
        chip(
          _sp(
            failure: _fail('upstream_timeout', const Duration(days: 6)),
            success: _iso(const Duration(days: 5)),
          ),
        ),
        ProviderChip.working,
      );
      expect(chip(_sp()), ProviderChip.working);
    });

    test('Last.fm: not_configured -> Not configured', () {
      expect(
        chip(_fm(configuration: 'not_configured')),
        ProviderChip.notConfigured,
      );
    });

    test('Last.fm: invalid_key y bad_signature -> Auth error', () {
      expect(chip(_fm(stopReason: 'invalid_key')), ProviderChip.authError);
      expect(chip(_fm(stopReason: 'bad_signature')), ProviderChip.authError);
    });

    test('Last.fm: suspended -> Suspended', () {
      expect(chip(_fm(stopReason: 'suspended')), ProviderChip.suspended);
    });

    test('Last.fm: rate_limited_until no nulo -> Rate limited', () {
      expect(
        chip(_fm(limitedUntil: _ahead(const Duration(minutes: 5)))),
        ProviderChip.rateLimited,
      );
    });

    test('Last.fm: pro_required_since no nulo -> Pro required, y cuenta', () {
      final Map<String, dynamic> json = _fm(
        proRequiredSince: '2026-11-12T06:30:00Z',
      );
      expect(chip(json), ProviderChip.proRequired);
      expect(providersNeedingAttention(<ProviderReport>[_report(json)]), 1);
    });

    test('Last.fm: una parada o un límite mandan sobre Pro required', () {
      const String since = '2026-11-12T06:30:00Z';
      expect(
        chip(_fm(stopReason: 'suspended', proRequiredSince: since)),
        ProviderChip.suspended,
      );
      expect(
        chip(
          _fm(
            limitedUntil: _ahead(const Duration(minutes: 5)),
            proRequiredSince: since,
          ),
        ),
        ProviderChip.rateLimited,
      );
    });

    test('Last.fm: resto -> Configured', () {
      expect(chip(_fm()), ProviderChip.configured);
    });

    test('el hub cuenta los chips que no son Working, Configured ni Not '
        'configured', () {
      final List<ProviderReport> reports = <ProviderReport>[
        _report(
          _yt(failure: _fail('upstream_changed', const Duration(hours: 1))),
        ),
        _report(_sp()),
        _report(_fm(stopReason: 'suspended')),
      ];
      expect(providersNeedingAttention(reports), 2);
      expect(
        providersNeedingAttention(<ProviderReport>[
          _report(_yt()),
          _report(_sp()),
          _report(_fm(configuration: 'not_configured')),
        ]),
        0,
      );
    });
  });

  group('contrato', () {
    test('un cuerpo sin los tres proveedores no es una lista', () {
      expect(
        AdminProvidersApplied.fromJson(<String, dynamic>{
          'providers': <Map<String, dynamic>>[_yt(), _sp()],
        }),
        isNull,
      );
      expect(AdminProvidersApplied.fromJson('nope'), isNull);
    });

    test('pro_required_since: con fecha, con null y sin la clave', () {
      expect(
        _report(_fm(proRequiredSince: '2026-11-12T06:30:00Z')).proRequiredSince,
        DateTime.utc(2026, 11, 12, 6, 30),
      );
      expect(_report(_fm()).proRequiredSince, isNull);
      // Un servidor anterior manda `gate` sin la clave.
      final Map<String, dynamic> old = _fm();
      (old['gate'] as Map<String, dynamic>).remove('pro_required_since');
      final ProviderReport report = _report(old);
      expect(report.proRequiredSince, isNull);
      expect(providerChip(report), ProviderChip.configured);
    });

    test('un Test con reason pro_required tiene su texto', () {
      expect(
        AppStrings.providerTestFailedReason('pro_required', 'Last.fm'),
        'Last.fm needs Last.fm Pro',
      );
    });

    test('la forma real del servidor se lee entera', () {
      final AdminProvidersApplied applied = AdminProvidersApplied.fromJson(
        _body(
          yt: _yt(
            failure: <String, dynamic>{
              'class': 'rate_limited',
              'at': '2026-11-12T10:00:00Z',
            },
            success: '2026-11-12T11:00:00Z',
            brake: <String, dynamic>{
              'level': 1,
              'until': '2026-11-12T12:00:00Z',
              'reason': 'rate_limited',
            },
          ),
          fm: _fm(links: 2),
        ),
      )!;
      expect(
        applied.providers.map((ProviderReport p) => p.kind),
        <ProviderKind>[
          ProviderKind.youtubeMusic,
          ProviderKind.spotifyImport,
          ProviderKind.lastfm,
        ],
      );
      expect(applied.providers[0].brakeUntil, DateTime.utc(2026, 11, 12, 12));
      expect(applied.providers[2].linksNeedingReconnect, 2);
    });
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Providers (${shell.name})', () {
      final bool isDesktop = shell == MeloraShell.desktop;
      // En escritorio todos los chips llevan glifo.
      const Map<String, String> glyphs = <String, String>{
        'Working': '✓',
        'Configured': '✓',
        'Slowed down': '⏸',
        'Requires update': '✕',
        'Having problems': '⚠',
        'Not configured': '–',
        'Auth error': '✕',
        'Suspended': '⛔',
        'Rate limited': '⏸',
        'Pro required': '⚠',
      };
      String tick(String label, {bool ok = false}) =>
          isDesktop ? '${glyphs[label]} $label' : label;
      final String cantTestSlowed = isDesktop
          ? AppStrings.providersCantTestSlowedDesktop
          : AppStrings.providersCantTestSlowed;
      // En escritorio el detalle va en la misma línea, tras « · ».
      String detail(String text) => isDesktop
          ? '${AppStrings.providersConfiguredOnServer} · $text'
          : text;

      testWidgets('a: cargando, esqueleto y sin cifras', (tester) async {
        _repo.gate = Completer<void>();
        await _pump(tester, shell: shell);

        expect(find.text('YouTube Music'), findsNothing);
        expect(find.text(AppStrings.providersLoadFailed), findsNothing);
        expect(find.text(AppStrings.providersTryAgain), findsNothing);
        _expectNoMock();

        _repo.gate!.complete();
        await tester.pump();
        await tester.pump();
        expect(find.text('YouTube Music'), findsOne);
      });

      testWidgets('b: la lista falla, mensaje y «Try again» que reintenta', (
        tester,
      ) async {
        _repo.fails = true;
        await _pump(tester, shell: shell);

        if (isDesktop) {
          expect(find.text(AppStrings.providersLoadFailedDesktop), findsOne);
        } else {
          expect(find.text(AppStrings.providersLoadFailed), findsOne);
          expect(find.text(AppStrings.providersLoadFailedHint), findsOne);
        }
        expect(find.text('YouTube Music'), findsNothing);

        _repo.fails = false;
        await tester.tap(find.text(AppStrings.providersTryAgain));
        await tester.pump();
        await tester.pump();
        expect(_repo.calls, 2);
        expect(find.text('YouTube Music'), findsOne);
        expect(find.text(AppStrings.providersLoadFailed), findsNothing);
        expect(find.text(AppStrings.providersLoadFailedDesktop), findsNothing);
      });

      testWidgets('c: todo bien, tres filas fijas sin avisos', (tester) async {
        _repo.body = _body(
          sp: _sp(
            failure: _fail('upstream_timeout', const Duration(days: 3)),
            success: _iso(const Duration(days: 2)),
          ),
        );
        await _pump(tester, shell: shell);

        expect(find.text('YouTube Music'), findsOne);
        expect(find.text('Spotify import'), findsOne);
        expect(find.text('Last.fm'), findsOne);
        expect(find.text(tick('Working', ok: true)), findsNWidgets(2));
        expect(find.text(tick('Configured', ok: true)), findsOne);
        expect(find.text(AppStrings.providersNoCredentials), findsNWidgets(2));
        expect(find.text(AppStrings.providersConfiguredOnServer), findsOne);
        expect(find.text(AppStrings.providersNoProblems), findsNWidgets(2));
        expect(find.text(AppStrings.providersTest), findsNWidgets(3));
        expect(find.textContaining("Can't test"), findsNothing);
        expect(find.textContaining('Add source'), findsNothing);
        _expectNoMock();
      });

      testWidgets('d: YouTube Music frenada, hora de reanudación y Test sin '
          'motivo de más', (tester) async {
        final String until = _ahead(const Duration(minutes: 20));
        _repo.body = _body(
          yt: _yt(
            failure: _fail(
              'rate_limited',
              const Duration(minutes: 6, seconds: 10),
            ),
            brake: <String, dynamic>{
              'level': 1,
              'until': until,
              'reason': 'rate_limited',
            },
          ),
        );
        await _pump(tester, shell: shell);

        expect(find.text(tick('Slowed down')), findsOne);
        final String resume = 'Downloads resume around ${_clock(until)}';
        expect(
          find.text(
            isDesktop
                ? '${AppStrings.providersNoCredentials} · $resume'
                : resume,
          ),
          findsOne,
        );
        expect(
          find.text('Last problem: YouTube rate limit · 6 min ago'),
          findsOne,
        );
        expect(find.text(cantTestSlowed), findsOne);
        expect(find.textContaining("Can't test"), findsOne);
      });

      testWidgets('e: YouTube Music «Requires update»', (tester) async {
        _repo.body = _body(
          yt: _yt(
            failure: _fail('upstream_changed', const Duration(hours: 2)),
            success: _iso(const Duration(hours: 5)),
          ),
        );
        await _pump(tester, shell: shell);

        expect(find.text(tick('Requires update')), findsOne);
        expect(
          find.text('Last problem: YouTube changed something · 2 h ago'),
          findsOne,
        );
        expect(find.text(AppStrings.providersUpdateYoutube), findsOne);
        expect(find.textContaining("Can't test"), findsNothing);
      });

      testWidgets('f: Spotify «Requires update» y «Having problems»', (
        tester,
      ) async {
        _repo.body = _body(
          sp: _sp(failure: _fail('provider_changed', const Duration(days: 1))),
          yt: _yt(
            failure: _fail(
              'upstream_timeout',
              const Duration(minutes: 25, seconds: 10),
            ),
          ),
        );
        await _pump(tester, shell: shell);

        expect(find.text(tick('Requires update')), findsOne);
        expect(find.text(tick('Having problems')), findsOne);
        expect(
          find.text('Last problem: Spotify changed something · 1 day ago'),
          findsOne,
        );
        expect(find.text(AppStrings.providersUpdateSpotify), findsOne);
        expect(
          find.text('Last problem: Connection timed out · 25 min ago'),
          findsOne,
        );
      });

      testWidgets('g: Last.fm «Not configured», instrucción y motivo', (
        tester,
      ) async {
        _repo.body = _body(fm: _fm(configuration: 'not_configured'));
        await _pump(tester, shell: shell);

        expect(find.text('Not configured'), findsNWidgets(isDesktop ? 1 : 2));
        if (isDesktop) {
          expect(find.text(tick('Not configured')), findsOne);
        }
        expect(find.text(AppStrings.providersLastfmSetup), findsOne);
        expect(find.text(AppStrings.providersCantTestNotConfigured), findsOne);
        expect(find.text(AppStrings.providersConfiguredOnServer), findsNothing);
      });

      testWidgets('h: Last.fm «Auth error», sin motivo de Test', (
        tester,
      ) async {
        _repo.body = _body(
          fm: _fm(
            stopReason: 'invalid_key',
            stoppedAt: _iso(const Duration(minutes: 40, seconds: 10)),
          ),
        );
        await _pump(tester, shell: shell);

        expect(find.text(tick('Auth error')), findsOne);
        expect(
          find.text(detail(AppStrings.providersAuthErrorDetail)),
          findsOne,
        );
        expect(
          find.text('Last problem: Last.fm rejected the key · 40 min ago'),
          findsOne,
        );
        expect(find.textContaining("Can't test"), findsNothing);
      });

      testWidgets('i: Last.fm «Suspended» con su motivo', (tester) async {
        _repo.body = _body(
          fm: _fm(
            stopReason: 'suspended',
            stoppedAt: _iso(const Duration(days: 1, hours: 1)),
          ),
        );
        await _pump(tester, shell: shell);

        expect(find.text(tick('Suspended')), findsOne);
        expect(
          find.text(detail(AppStrings.providersSuspendedDetail)),
          findsOne,
        );
        expect(
          find.text('Last problem: Last.fm suspended this server · 1 day ago'),
          findsOne,
        );
        expect(find.text(AppStrings.providersCantTestSuspended), findsOne);
      });

      testWidgets('i2: Last.fm «Pro required» enseña chip y banner', (
        tester,
      ) async {
        _repo.body = _body(fm: _fm(proRequiredSince: '2026-11-12T06:30:00Z'));
        await _pump(tester, shell: shell);

        expect(find.text(tick('Pro required')), findsOne);
        expect(find.byKey(const ValueKey<String>('pro-required-banner')),
            findsOne);
        expect(
          find.textContaining('Last.fm needs Last.fm Pro. Since 12 Nov 2026'),
          findsOne,
        );
      });

      testWidgets('i3: con parada no hay banner de Pro required', (
        tester,
      ) async {
        _repo.body = _body(
          fm: _fm(
            stopReason: 'suspended',
            stoppedAt: _iso(const Duration(days: 1, hours: 1)),
            proRequiredSince: '2026-11-12T06:30:00Z',
          ),
        );
        await _pump(tester, shell: shell);

        expect(find.text(tick('Suspended')), findsOne);
        expect(find.byKey(const ValueKey<String>('pro-required-banner')),
            findsNothing);
      });

      testWidgets('j: Last.fm «Rate limited» hasta una hora, con motivo', (
        tester,
      ) async {
        final String until = _ahead(const Duration(minutes: 10));
        _repo.body = _body(fm: _fm(limitedUntil: until));
        await _pump(tester, shell: shell);

        expect(find.text(tick('Rate limited')), findsOne);
        expect(
          find.text(
            detail(
              isDesktop
                  ? 'Rate limited until ${_clock(until)}'
                  : 'Paused until ${_clock(until)}',
            ),
          ),
          findsOne,
        );
        expect(find.text(AppStrings.providersCantTestRateLimited), findsOne);
      });

      testWidgets('j2: Last.fm con la hora del límite ya pasada sigue «Rate '
          'limited», dice «Retrying soon» y Test sigue con motivo', (
        tester,
      ) async {
        _repo.body = _body(
          fm: _fm(limitedUntil: _iso(const Duration(minutes: 3))),
        );
        await _pump(tester, shell: shell);

        expect(find.text(tick('Rate limited')), findsOne);
        expect(find.text(detail(AppStrings.providersRetryingSoon)), findsOne);
        expect(find.textContaining('Paused until'), findsNothing);
        expect(find.textContaining('Rate limited until'), findsNothing);
        expect(find.text(AppStrings.providersCantTestRateLimited), findsOne);
      });

      testWidgets('k: Last.fm con cuentas por reconectar, solo el número', (
        tester,
      ) async {
        _repo.body = _body(fm: _fm(links: 2));
        await _pump(tester, shell: shell);

        expect(find.text('2 accounts need to reconnect Last.fm'), findsOne);
        expect(find.text(tick('Configured', ok: true)), findsOne);
        expect(find.textContaining("Can't test"), findsNothing);
      });

      testWidgets('«Test» está desactivado y no hace nada al pulsarlo', (
        tester,
      ) async {
        await _pump(tester, shell: shell);

        await tester.tap(find.text(AppStrings.providersTest).first);
        await tester.pump();

        expect(_repo.tested, isEmpty);
        expect(
          find.ancestor(
            of: find.text(AppStrings.providersTest).first,
            matching: find.byType(GestureDetector),
          ),
          findsNothing,
        );
      });

      testWidgets('se relee cada 30 s y se para al salir', (tester) async {
        final ValueNotifier<bool> visible = ValueNotifier<bool>(true);
        addTearDown(visible.dispose);
        await _pump(
          tester,
          shell: shell,
          home: ValueListenableBuilder<bool>(
            valueListenable: visible,
            builder: (_, bool show, _) => show
                ? const AdminScreen(section: 'providers')
                : const SizedBox.shrink(),
          ),
        );
        expect(_repo.calls, 1);

        await tester.pump(providersRereadInterval);
        await tester.pump();
        expect(_repo.calls, 2);
        // La relectura no tapa lo que ya se ve con el esqueleto.
        expect(find.text('YouTube Music'), findsOne);

        visible.value = false;
        await tester.pump();
        await tester.pump(providersRereadInterval * 3);
        expect(_repo.calls, 2);
      });

      testWidgets('tapada o en segundo plano no relee; al volver, una vez', (
        tester,
      ) async {
        final ValueNotifier<bool> isTabActive = ValueNotifier<bool>(true);
        addTearDown(isTabActive.dispose);
        await _pump(
          tester,
          shell: shell,
          home: ValueListenableBuilder<bool>(
            valueListenable: isTabActive,
            builder: (_, bool active, _) => TickerMode(
              enabled: active,
              child: const AdminScreen(section: 'providers'),
            ),
          ),
        );
        expect(_repo.calls, 1);

        isTabActive.value = false;
        await tester.pump();
        await tester.pump(providersRereadInterval * 3);
        expect(_repo.calls, 1, reason: 'pestaña tapada: sin lecturas');

        isTabActive.value = true;
        await tester.pump();
        await tester.pump();
        expect(_repo.calls, 2, reason: 'al volver, una lectura');

        for (final AppLifecycleState state in <AppLifecycleState>[
          AppLifecycleState.inactive,
          AppLifecycleState.hidden,
          AppLifecycleState.paused,
        ]) {
          tester.binding.handleAppLifecycleStateChanged(state);
        }
        await tester.pump(providersRereadInterval * 3);
        expect(_repo.calls, 2, reason: 'app en segundo plano: sin lecturas');

        for (final AppLifecycleState state in <AppLifecycleState>[
          AppLifecycleState.hidden,
          AppLifecycleState.inactive,
          AppLifecycleState.resumed,
        ]) {
          tester.binding.handleAppLifecycleStateChanged(state);
        }
        await tester.pump();
        await tester.pump();
        expect(_repo.calls, 3, reason: 'al volver a primer plano, una lectura');
      });

      testWidgets('sin foco (inactive) la ventana sigue a la vista y relee', (
        tester,
      ) async {
        await _pump(tester, shell: shell);
        expect(_repo.calls, 1);

        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.inactive,
        );
        await tester.pump(providersRereadInterval);
        await tester.pump();
        expect(_repo.calls, 2);
      });

      group('relectura que falla con filas ya mostradas', () {
        Finder testButton(int row) =>
            find.text(AppStrings.providersTest).at(row);

        setUp(() => _AdminSession.canTest = true);

        testWidgets('el aviso no parpadea ni se reanuncia en cada tic', (
          tester,
        ) async {
          await _pump(tester, shell: shell);
          _repo.fails = true;
          await tester.pump(providersRereadInterval);
          await tester.pump();
          await tester.pump();
          final Finder notice = find.text(AppStrings.providersRefreshFailed);
          expect(notice, findsOne);
          final Element mounted = tester.element(notice);

          _repo.gate = Completer<void>();
          await tester.pump(providersRereadInterval);
          await tester.pump();
          expect(_repo.calls, 3);
          expect(notice, findsOne, reason: 'relectura periódica en vuelo');
          expect(tester.element(notice), same(mounted));

          _repo.gate!.complete();
          await tester.pump();
          await tester.pump();
          expect(notice, findsOne);
          expect(
            tester.element(notice),
            same(mounted),
            reason: 'sin desmontar, la región viva no vuelve a anunciar',
          );
        });

        testWidgets('con otra cuenta no se ve la lista de la anterior', (
          tester,
        ) async {
          addTearDown(() => FakeSignedInSession.userId = 'user-a');
          await _pump(tester, shell: shell);
          expect(find.text('YouTube Music'), findsOne);

          _repo.fails = true;
          final ProviderContainer container = ProviderScope.containerOf(
            tester.element(find.byType(AdminScreen)),
          );
          (container.read(sessionControllerProvider.notifier)
                  as FakeSignedInSession)
              .signInAs('user-b');
          await tester.pump();
          await tester.pump();
          await tester.pump();

          expect(find.text('YouTube Music'), findsNothing);
          expect(find.text(AppStrings.providersRefreshFailed), findsNothing);
        });

        testWidgets('la marca del Test y la cuenta atrás sobreviven', (
          tester,
        ) async {
          _repo.testOutcome = _outcome('failed', reason: 'invalid_key');
          await _pump(tester, shell: shell);
          await tester.tap(testButton(2));
          await tester.pump();
          await tester.pump();
          await tester.pump();
          expect(find.text('✕ Failed: Last.fm rejected the key'), findsOne);

          _repo.fails = true;
          await tester.pump(providersRereadInterval);
          await tester.pump();
          await tester.pump();

          expect(find.text('✕ Failed: Last.fm rejected the key'), findsOne);
          expect(find.text('YouTube Music'), findsOne);
          expect(find.text(AppStrings.providersRefreshFailed), findsOne);
          expect(find.text(AppStrings.providersLoadFailed), findsNothing);

          _repo.fails = false;
          await tester.tap(find.text(AppStrings.providersTryAgain));
          await tester.pump();
          await tester.pump();
          await tester.pump();
          expect(find.text('✕ Failed: Last.fm rejected the key'), findsOne);
          expect(find.text(AppStrings.providersRefreshFailed), findsNothing);
        });

        testWidgets('un Test en vuelo no se pierde', (tester) async {
          await _pump(tester, shell: shell);
          _repo.testGate = Completer<void>();
          await tester.tap(testButton(0));
          await tester.pump();
          expect(find.text(AppStrings.providersTesting), findsOne);

          _repo.fails = true;
          await tester.pump(providersRereadInterval);
          await tester.pump();
          await tester.pump();
          expect(find.text(AppStrings.providersTesting), findsOne);

          _repo.testGate!.complete();
          await tester.pump();
          await tester.pump();
          expect(find.text('✓ Working · 312 ms'), findsOne);
        });

        testWidgets('sin lista que enseñar sigue el estado de error de lista', (
          tester,
        ) async {
          _repo.fails = true;
          await _pump(tester, shell: shell);
          expect(
            find.text(
              isDesktop
                  ? AppStrings.providersLoadFailedDesktop
                  : AppStrings.providersLoadFailed,
            ),
            findsOne,
          );
          expect(find.text(AppStrings.providersRefreshFailed), findsNothing);
        });

        testWidgets('el tic de 30 s no cambia el error por el esqueleto', (
          tester,
        ) async {
          _repo.fails = true;
          await _pump(tester, shell: shell);
          final Finder failed = find.text(
            isDesktop
                ? AppStrings.providersLoadFailedDesktop
                : AppStrings.providersLoadFailed,
          );
          expect(failed, findsOne);

          _repo.gate = Completer<void>();
          await tester.pump(providersRereadInterval);
          await tester.pump();
          expect(_repo.calls, 2);
          expect(failed, findsOne, reason: 'relectura periódica en vuelo');

          _repo.gate!.complete();
          await tester.pump();
          await tester.pump();
          expect(failed, findsOne);
        });

        testWidgets(
          'con el proveedor ya leído por otro (el hub), la primera '
          'relectura no enseña el esqueleto y, si falla, conserva las filas',
          (tester) async {
            final ValueNotifier<bool> showView = ValueNotifier<bool>(false);
            addTearDown(showView.dispose);
            await _pump(
              tester,
              shell: shell,
              home: Consumer(
                builder: (BuildContext context, WidgetRef ref, Widget? child) {
                  ref.watch(adminProvidersProvider);
                  return ValueListenableBuilder<bool>(
                    valueListenable: showView,
                    builder: (_, bool show, _) =>
                        show ? child! : const SizedBox.shrink(),
                  );
                },
                child: const AdminScreen(section: 'providers'),
              ),
            );
            expect(_repo.calls, 1, reason: 'el hub ya leyó el proveedor');

            showView.value = true;
            await tester.pump();
            await tester.pump();
            expect(find.text('YouTube Music'), findsOne);
            expect(_repo.calls, 2, reason: 'al abrir se relee');

            _repo.gate = Completer<void>();
            await tester.pump(providersRereadInterval);
            await tester.pump();
            expect(_repo.calls, 3);
            expect(
              find.text('YouTube Music'),
              findsOne,
              reason: 'sin esqueleto',
            );

            _repo.fails = true;
            _repo.gate!.complete();
            await tester.pump();
            await tester.pump();
            expect(find.text('YouTube Music'), findsOne);
            expect(find.text(AppStrings.providersRefreshFailed), findsOne);
            expect(find.text(AppStrings.providersLoadFailed), findsNothing);
          },
        );

        testWidgets('un 403 en la relectura quita la lista y muestra el '
            'estado restringido', (tester) async {
          await _pump(tester, shell: shell);
          expect(find.text('YouTube Music'), findsOne);

          _repo.forbidden = true;
          await tester.pump(providersRereadInterval);
          await tester.pump();
          await tester.pump();

          expect(find.text('YouTube Music'), findsNothing);
          expect(find.text(AppStrings.providersRefreshFailed), findsNothing);
          expect(find.text(AppStrings.restrictedStateTitle), findsOne);

          // Si el permiso vuelve, la lista vuelve.
          _repo.forbidden = false;
          await tester.pump(providersRereadInterval);
          await tester.pump();
          await tester.pump();
          expect(find.text('YouTube Music'), findsOne);
          expect(find.text(AppStrings.restrictedStateTitle), findsNothing);
        });

        testWidgets('un Test con 403 dice que la cuenta no puede ejecutarlo', (
          tester,
        ) async {
          _repo.testOutcome = const ProviderTestForbidden();
          await _pump(tester, shell: shell);
          await tester.tap(testButton(0));
          await tester.pump();
          await tester.pump();
          await tester.pump();

          expect(
            find.text(AppStrings.providersTestForbidden(isDesktop: isDesktop)),
            findsOne,
          );
          expect(
            find.text(
              AppStrings.providersTestUnreachable(isDesktop: isDesktop),
            ),
            findsNothing,
          );
        });

        testWidgets('el reintento manual sí enseña la espera', (tester) async {
          _repo.fails = true;
          await _pump(tester, shell: shell);

          _repo.gate = Completer<void>();
          await tester.tap(find.text(AppStrings.providersTryAgain));
          await tester.pump();
          expect(find.text(AppStrings.providersTryAgain), findsNothing);

          _repo.gate!.complete();
          await tester.pump();
          await tester.pump();
        });
      });

      group('botón «Test» (C4)', () {
        String mark(String text) =>
            shell == MeloraShell.desktop && text.startsWith('✕ Couldn')
            ? text.replaceFirst('✕', '⚠')
            : text;

        Finder testButton(int row) =>
            find.text(AppStrings.providersTest).at(row);

        Future<void> tapTest(WidgetTester tester, int row) async {
          await tester.tap(testButton(row));
          await tester.pump();
        }

        Future<void> settleTest(WidgetTester tester) async {
          await tester.pump();
          await tester.pump();
        }

        setUp(() => _AdminSession.canTest = true);

        testWidgets(
          '«Testing…» se ve en el primer fotograma y un segundo toque '
          'se ignora',
          (tester) async {
            _repo.testGate = Completer<void>();
            await _pump(tester, shell: shell);

            await tapTest(tester, 0);

            expect(find.text(AppStrings.providersTesting), findsOne);
            expect(find.byType(CircularProgressIndicator), findsOne);
            await tester.tap(find.text(AppStrings.providersTesting));
            await tester.pump();
            expect(_repo.tested, <ProviderKind>[ProviderKind.youtubeMusic]);

            _repo.testGate!.complete();
            await settleTest(tester);
            expect(find.text(AppStrings.providersTesting), findsNothing);
          },
        );

        testWidgets(
          'a: «Working · n ms» en la fila y «Last checked just now»',
          (tester) async {
            await _pump(tester, shell: shell);
            await tapTest(tester, 0);
            await settleTest(tester);

            expect(find.text('✓ Working · 312 ms'), findsOne);
            expect(find.text('Last checked just now'), findsOne);
            expect(_repo.calls, 1, reason: 'ok no relee la lista');
          },
        );

        testWidgets('b: «Failed: motivo» persiste y relee el chip de Last.fm', (
          tester,
        ) async {
          _repo.testOutcome = _outcome('failed', reason: 'invalid_key');
          await _pump(tester, shell: shell);
          _repo.onTested = () =>
              _repo.body = _body(fm: _fm(stopReason: 'invalid_key'));

          await tapTest(tester, 2);
          await settleTest(tester);

          expect(find.text('✕ Failed: Last.fm rejected the key'), findsOne);
          expect(_repo.calls, 2);
          expect(find.text(tick('Auth error')), findsOne);

          // Persiste a través de la relectura periódica.
          await tester.pump(providersRereadInterval);
          await settleTest(tester);
          expect(find.text('✕ Failed: Last.fm rejected the key'), findsOne);
        });

        testWidgets('c: «Not run: motivo» cuando el servidor no llamó', (
          tester,
        ) async {
          _repo.testOutcome = _outcome('not_run', reason: 'breaker_open');
          await _pump(tester, shell: shell);

          await tapTest(tester, 2);
          await settleTest(tester);

          expect(
            find.text('– Not run: Last.fm is paused for this server'),
            findsOne,
          );
          expect(_repo.calls, 2);
        });

        testWidgets('d: tras un 429 el botón espera y vuelve a activarse', (
          tester,
        ) async {
          _repo.testOutcome = const ProviderTestCoolingDown(3);
          await _pump(tester, shell: shell);

          await tapTest(tester, 0);
          await settleTest(tester);

          final String cooling = shell == MeloraShell.desktop
              ? 'Test again in 3 s'
              : 'Test again in 0:03';
          expect(find.text(cooling), findsOne);
          expect(_repo.tested.length, 1);
          await tester.tap(find.text(cooling));
          await tester.pump();
          expect(_repo.tested.length, 1, reason: 'desactivado en la espera');

          await tester.pump(const Duration(seconds: 2));
          expect(
            find.text(
              shell == MeloraShell.desktop
                  ? 'Test again in 1 s'
                  : 'Test again in 0:01',
            ),
            findsOne,
          );
          await tester.pump(const Duration(seconds: 1));
          expect(find.textContaining('Test again'), findsNothing);

          _repo.testOutcome = _outcome('ok', latencyMs: 90);
          await tapTest(tester, 0);
          await settleTest(tester);
          expect(_repo.tested.length, 2);
          expect(find.text('✓ Working · 90 ms'), findsOne);
        });

        testWidgets('e: error de red, «Couldn\'t reach Melora»', (
          tester,
        ) async {
          _repo.testOutcome = const ProviderTestUnreachable();
          await _pump(tester, shell: shell);

          await tapTest(tester, 0);
          await settleTest(tester);

          expect(find.text(mark("✕ Couldn't reach Melora")), findsOne);
          expect(find.text(AppStrings.providersTest), findsNWidgets(3));
        });

        testWidgets('sin server.maintenance.run el botón no hace nada', (
          tester,
        ) async {
          _AdminSession.canTest = false;
          await _pump(tester, shell: shell);

          await tapTest(tester, 0);

          expect(_repo.tested, isEmpty);
          expect(find.text(AppStrings.providersTesting), findsNothing);
        });

        testWidgets('con freno sigue desactivado y con su motivo', (
          tester,
        ) async {
          _repo.body = _body(
            yt: _yt(
              brake: <String, dynamic>{
                'level': 1,
                'until': _ahead(const Duration(minutes: 5)),
                'reason': 'rate_limited',
              },
            ),
          );
          await _pump(tester, shell: shell);

          await tapTest(tester, 0);

          expect(_repo.tested, isEmpty);
          expect(find.text(cantTestSlowed), findsOne);
        });

        List<String> captureAnnouncements(WidgetTester tester) {
          final List<String> announcements = <String>[];
          tester.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<
            dynamic
          >(SystemChannels.accessibility, (dynamic message) async {
            final Map<Object?, Object?> map = message as Map<Object?, Object?>;
            if (map['type'] == 'announce') {
              final Map<Object?, Object?> data =
                  map['data']! as Map<Object?, Object?>;
              announcements.add(data['message']! as String);
            }
            return null;
          });
          addTearDown(
            () => tester.binding.defaultBinaryMessenger
                .setMockDecodedMessageHandler<dynamic>(
                  SystemChannels.accessibility,
                  null,
                ),
          );
          return announcements;
        }

        testWidgets('el resultado se anuncia sin glifos', (tester) async {
          final List<String> announcements = captureAnnouncements(tester);
          await _pump(tester, shell: shell);

          await tapTest(tester, 0);
          await settleTest(tester);

          expect(announcements, <String>['YouTube Music: Working · 312 ms']);
        });

        testWidgets('tras un 429 se anuncia la cuenta atrás de su shell', (
          tester,
        ) async {
          final List<String> announcements = captureAnnouncements(tester);
          _repo.testOutcome = const ProviderTestCoolingDown(42);
          await _pump(tester, shell: shell);

          await tapTest(tester, 0);
          await settleTest(tester);

          expect(announcements, <String>[
            shell == MeloraShell.desktop
                ? 'YouTube Music: Test again in 42 s'
                : 'YouTube Music: Test again in 0:42',
          ]);
        });

        testWidgets('si la pantalla ya no está, no se anuncia', (tester) async {
          final List<String> announcements = captureAnnouncements(tester);
          _repo.testGate = Completer<void>();
          await _pump(tester, shell: shell);

          await tapTest(tester, 0);
          await tester.pumpWidget(const SizedBox.shrink());
          _repo.testGate!.complete();
          await tester.pump();
          await tester.pump();

          expect(announcements, isEmpty);
        });

        testWidgets('el motivo se lee una sola vez', (tester) async {
          final SemanticsHandle handle = tester.ensureSemantics();
          _repo.body = _body(
            yt: _yt(
              brake: <String, dynamic>{
                'level': 1,
                'until': _ahead(const Duration(minutes: 5)),
                'reason': 'rate_limited',
              },
            ),
          );
          await _pump(tester, shell: shell);

          expect(find.bySemanticsLabel(RegExp('slowed down')), findsOne);
          handle.dispose();
        });

        for (final bool useDisableAnimations in <bool>[true, false]) {
          testWidgets(
            'con movimiento reducido el indicador no gira '
            '(${useDisableAnimations ? 'disableAnimations' : 'reduceMotion'})',
            (tester) async {
              tester.platformDispatcher.accessibilityFeaturesTestValue =
                  FakeAccessibilityFeatures(
                    disableAnimations: useDisableAnimations,
                    reduceMotion: !useDisableAnimations,
                  );
              addTearDown(
                tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
              );
              _repo.testGate = Completer<void>();
              await _pump(tester, shell: shell);

              await tapTest(tester, 0);

              expect(find.text(AppStrings.providersTesting), findsOne);
              expect(find.byType(CircularProgressIndicator), findsNothing);
              expect(
                find.byKey(
                  const ValueKey<String>('provider-test-spinner-still'),
                ),
                findsOne,
              );
              _repo.testGate!.complete();
              await settleTest(tester);
            },
          );
        }
      });

      group('fidelidad a las maquetas (R5b)', () {
        setUp(() => _AdminSession.canTest = true);

        /// Barra izquierda de 3 px de la fila que contiene `title`, si la hay.
        Color? accentBar(WidgetTester tester, String title) {
          for (final DecoratedBox box in tester.widgetList<DecoratedBox>(
            find.ancestor(
              of: find.text(title),
              matching: find.byType(DecoratedBox),
            ),
          )) {
            final Decoration decoration = box.decoration;
            if (decoration is BoxDecoration &&
                decoration.border is Border &&
                (decoration.border! as Border).left.width == 3) {
              return (decoration.border! as Border).left.color;
            }
          }
          return null;
        }

        testWidgets('móvil: la píldora «Test» va al borde derecho de la fila, '
            'con o sin texto de pista', (tester) async {
          _repo.body = _body(
            yt: _yt(
              brake: <String, dynamic>{
                'level': 1,
                'until': _ahead(const Duration(minutes: 5)),
                'reason': 'rate_limited',
              },
            ),
          );
          await _pump(tester, shell: shell);
          if (isDesktop) {
            return;
          }

          // Texto del chip (padding 10) y del botón (padding 12) acaban en el
          // mismo borde derecho de la fila.
          final double chipEdge =
              tester.getTopRight(find.text('Working').first).dx + 10;
          final Finder pills = find.text(AppStrings.providersTest);
          for (int row = 0; row < 3; row++) {
            expect(
              tester.getTopRight(pills.at(row)).dx + 12,
              closeTo(chipEdge, 1),
              reason: 'fila $row',
            );
          }
        });

        testWidgets('escritorio: el motivo de «Test» va antes del chip, en una '
            'columna que parte el texto', (tester) async {
          _repo.body = _body(
            yt: _yt(
              brake: <String, dynamic>{
                'level': 1,
                'until': _ahead(const Duration(minutes: 5)),
                'reason': 'rate_limited',
              },
            ),
          );
          await _pump(tester, shell: shell);
          if (!isDesktop) {
            return;
          }

          expect(
            tester.getTopLeft(find.text(cantTestSlowed)).dx,
            lessThan(tester.getTopLeft(find.text(tick('Slowed down'))).dx),
          );
        });

        testWidgets('escritorio: «Testing…» y un resultado correcto pintan la '
            'fila en azul; Failed, solo barra roja; móvil no cambia', (
          tester,
        ) async {
          _repo.testGate = Completer<void>();
          await _pump(tester, shell: shell);
          await tester.tap(find.text(AppStrings.providersTest).first);
          await tester.pump();

          expect(
            accentBar(tester, 'YouTube Music'),
            isDesktop ? AppColors.blue : isNull,
          );

          _repo.testGate!.complete();
          await tester.pump();
          await tester.pump();
          expect(
            accentBar(tester, 'YouTube Music'),
            isDesktop ? AppColors.blue : AppColors.success,
          );
        });

        testWidgets('escritorio: el azul se apaga en la cuenta atrás y con el '
            'resultado de hace más de un minuto', (tester) async {
          await _pump(
            tester,
            shell: shell,
            extraOverrides: <Override>[
              providerTestControllerProvider.overrideWith(
                () => _SeededTests(<ProviderKind, ProviderTestEntry>{
                  ProviderKind.youtubeMusic: ProviderTestEntry(
                    outcome: _outcome('ok', latencyMs: 312),
                    lastCheckedAt: DateTime.now().subtract(
                      const Duration(minutes: 2),
                    ),
                  ),
                  ProviderKind.spotifyImport: ProviderTestEntry(
                    outcome: _outcome('ok', latencyMs: 312),
                    lastCheckedAt: DateTime.now(),
                    cooldownSeconds: 40,
                  ),
                  ProviderKind.lastfm: ProviderTestEntry(
                    outcome: _outcome('ok', latencyMs: 312),
                    lastCheckedAt: DateTime.now(),
                  ),
                }),
              ),
            ],
          );

          expect(
            accentBar(tester, 'Last.fm'),
            isDesktop ? AppColors.blue : AppColors.success,
          );
          if (!isDesktop) {
            return;
          }
          expect(accentBar(tester, 'YouTube Music'), isNull);
          expect(accentBar(tester, 'Spotify import'), isNull);
        });

        testWidgets('escritorio: un Test fallido deja solo la barra roja', (
          tester,
        ) async {
          _repo.testOutcome = _outcome('failed', reason: 'invalid_key');
          await _pump(tester, shell: shell);
          await tester.tap(find.text(AppStrings.providersTest).at(2));
          await tester.pump();
          await tester.pump();
          await tester.pump();

          expect(
            accentBar(tester, 'Last.fm'),
            isDesktop ? AppColors.deleteBullet : AppColors.errorLight,
          );
        });
      });
    });
  }

  test('«Last checked» por debajo de un minuto cuenta segundos', () {
    expect(AppStrings.providerAgo(const Duration(seconds: 18)), '18 s ago');
    expect(AppStrings.providerAgo(Duration.zero), 'just now');
    expect(AppStrings.providerAgo(const Duration(minutes: 1)), '1 min ago');
  });

  group('subtítulo de la fila en el hub', () {
    Future<void> pumpRow(WidgetTester tester) async {
      await _pump(
        tester,
        shell: MeloraShell.mobile,
        settle: false,
        home: Scaffold(
          body: Consumer(
            builder: (_, WidgetRef ref, _) => Text(providersEntrySubtitle(ref)),
          ),
        ),
      );
      await tester.pump();
      await tester.pump();
    }

    testWidgets('«All working» si nada pide atención', (tester) async {
      await pumpRow(tester);
      expect(find.text(AppStrings.providersAllWorking), findsOne);
    });

    testWidgets('«⚠ n need attention» cuenta los chips con aviso', (
      tester,
    ) async {
      _repo.body = _body(
        yt: _yt(
          brake: <String, dynamic>{
            'level': 1,
            'until': _ahead(const Duration(minutes: 5)),
            'reason': 'rate_limited',
          },
        ),
        fm: _fm(stopReason: 'suspended'),
      );
      await pumpRow(tester);
      expect(find.text('⚠ 2 need attention'), findsOne);
    });

    testWidgets('Not configured no cuenta como aviso', (tester) async {
      _repo.body = _body(fm: _fm(configuration: 'not_configured'));
      await pumpRow(tester);
      expect(find.text(AppStrings.providersAllWorking), findsOne);
    });

    testWidgets('«—» si la lista falla, nunca una cifra de mock', (
      tester,
    ) async {
      _repo.fails = true;
      await pumpRow(tester);
      expect(find.text(AppStrings.providersUnknown), findsOne);
      expect(find.textContaining('configured'), findsNothing);
    });
  });

  group('al abrir', () {
    testWidgets('relee aunque la fila del hub mantenga vivo el proveedor', (
      tester,
    ) async {
      await _pump(
        tester,
        shell: MeloraShell.mobile,
        settle: false,
        home: Scaffold(
          body: Consumer(
            builder: (BuildContext context, WidgetRef ref, _) => Column(
              children: <Widget>[
                // La fila del hub: mantiene vivo `adminProvidersProvider`.
                Text(providersEntrySubtitle(ref)),
                TextButton(
                  onPressed: () => Navigator.of(context).push(
                    MaterialPageRoute<void>(
                      builder: (_) => const AdminScreen(section: 'providers'),
                    ),
                  ),
                  child: const Text('open'),
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump();
      expect(find.text(AppStrings.providersAllWorking), findsOne);
      expect(_repo.calls, 1);

      // El freno aparece en el servidor después de la primera lectura.
      _repo.body = _body(
        yt: _yt(
          brake: <String, dynamic>{
            'level': 1,
            'until': _ahead(const Duration(minutes: 20)),
            'reason': 'rate_limited',
          },
        ),
      );
      await tester.tap(find.text('open'));
      await tester.pump();
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      await tester.pump();

      expect(_repo.calls, 2);
      expect(find.text('Slowed down'), findsOne);
    });
  });
}
