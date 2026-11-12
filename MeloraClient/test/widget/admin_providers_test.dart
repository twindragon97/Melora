// M24b C3: pantalla «Providers» de administración (marcos 04a-04k / D04), la
// tabla de verdad del chip (§3.4) y el subtítulo de su fila. Las filas salen de
// `fromJson` sobre la forma exacta de `GET /admin/providers`; nada del mock debe
// ser alcanzable. El botón «Test» no tiene acción hasta C4.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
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
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';

class _AdminSession extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{
      Permission.usersRead,
      Permission.serverStatusRead,
    },
  );
}

class _FakeProviders implements AdminProvidersRepository {
  Object? body = _body();
  bool fails = false;
  Completer<void>? gate;
  int calls = 0;

  @override
  Future<AdminProvidersResult> fetchProviders({required String baseUrl}) async {
    calls++;
    await gate?.future;
    if (fails) {
      return const AdminProvidersFailure();
    }
    return AdminProvidersApplied.fromJson(body) ??
        const AdminProvidersFailure();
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
  int links = 0,
}) => <String, dynamic>{
  'id': 'lastfm',
  'configuration': configuration,
  'gate': <String, dynamic>{
    'stop_reason': stopReason,
    'stopped_at': stoppedAt,
    'rate_limited_until': limitedUntil,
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

ProviderReport _report(Map<String, dynamic> json) =>
    ProviderReport.fromJson(json)!;

late _FakeProviders _repo;

Future<void> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  Widget? home,
  bool settle = true,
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
    _repo = _FakeProviders();
  });

  group('tabla de verdad del chip (§3.4)', () {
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
      String tick(String label, {bool ok = false}) =>
          shell == MeloraShell.desktop && ok ? '✓ $label' : label;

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

        expect(find.text(AppStrings.providersLoadFailed), findsOne);
        expect(find.text(AppStrings.providersLoadFailedHint), findsOne);
        expect(find.text('YouTube Music'), findsNothing);

        _repo.fails = false;
        await tester.tap(find.text(AppStrings.providersTryAgain));
        await tester.pump();
        await tester.pump();
        expect(_repo.calls, 2);
        expect(find.text('YouTube Music'), findsOne);
        expect(find.text(AppStrings.providersLoadFailed), findsNothing);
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

        expect(find.text('Slowed down'), findsOne);
        expect(find.text('Downloads resume around ${_clock(until)}'), findsOne);
        expect(
          find.text('Last problem: YouTube rate limit · 6 min ago'),
          findsOne,
        );
        expect(find.text(AppStrings.providersCantTestSlowed), findsOne);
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

        expect(find.text('Requires update'), findsOne);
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

        expect(find.text('Requires update'), findsOne);
        expect(find.text('Having problems'), findsOne);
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

        expect(find.text('Not configured'), findsNWidgets(2));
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

        expect(find.text('Auth error'), findsOne);
        expect(find.text(AppStrings.providersAuthErrorDetail), findsOne);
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

        expect(find.text('Suspended'), findsOne);
        expect(find.text(AppStrings.providersSuspendedDetail), findsOne);
        expect(
          find.text('Last problem: Last.fm suspended this server · 1 day ago'),
          findsOne,
        );
        expect(find.text(AppStrings.providersCantTestSuspended), findsOne);
      });

      testWidgets('j: Last.fm «Rate limited» hasta una hora, con motivo', (
        tester,
      ) async {
        final String until = _ahead(const Duration(minutes: 10));
        _repo.body = _body(fm: _fm(limitedUntil: until));
        await _pump(tester, shell: shell);

        expect(find.text('Rate limited'), findsOne);
        expect(find.text('Paused until ${_clock(until)}'), findsOne);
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

        expect(find.text('Rate limited'), findsOne);
        expect(find.text(AppStrings.providersRetryingSoon), findsOne);
        expect(find.textContaining('Paused until'), findsNothing);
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
        final int callsBefore = _repo.calls;

        await tester.tap(find.text(AppStrings.providersTest).first);
        await tester.pump();

        expect(_repo.calls, callsBefore);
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
    });
  }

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
}
