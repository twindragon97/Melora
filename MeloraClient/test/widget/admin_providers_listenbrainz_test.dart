// Fila de ListenBrainz en Administración -> Providers, en móvil y escritorio.
// Los cuerpos copian la forma que emite el servidor.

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
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/state/admin_providers_provider.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';

class _AdminSession extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: <Permission>{
      Permission.usersRead,
      Permission.serverStatusRead,
      Permission.serverMaintenanceRun,
    },
  );
}

class _NoStats implements ServerStatsRepository {
  @override
  Future<ServerStatsResult> fetchStats({required String baseUrl}) async =>
      const ServerStatsFailure();
}

class _FakeProviders implements AdminProvidersRepository {
  _FakeProviders(this.body);

  Object? body;
  ProviderTestOutcome testOutcome = const ProviderTestUnreachable();
  Completer<void>? testGate;
  final List<ProviderKind> tested = <ProviderKind>[];

  @override
  Future<AdminProvidersResult> fetchProviders({
    required String baseUrl,
  }) async =>
      AdminProvidersApplied.fromJson(body) ?? const AdminProvidersFailure();

  @override
  Future<ProviderTestOutcome> testProvider({
    required String baseUrl,
    required ProviderKind kind,
  }) async {
    tested.add(kind);
    await testGate?.future;
    return testOutcome;
  }
}

const List<String> _capabilityIds = <String>[
  'similar_artists',
  'artist_tags',
  'artist_top_tracks',
  'tag_tracks',
  'track_duration',
];

Map<String, dynamic> _listenbrainz({
  required bool token,
  Map<String, String> states = const <String, String>{},
  String fallbackState = 'ok',
}) => <String, dynamic>{
  'token_configured': token,
  'capabilities': <Map<String, dynamic>>[
    for (final String id in _capabilityIds)
      <String, dynamic>{'id': id, 'state': states[id] ?? fallbackState},
  ],
};

Map<String, dynamic> _body({Map<String, dynamic>? listenbrainz}) =>
    <String, dynamic>{
      'providers': <Map<String, dynamic>>[
        <String, dynamic>{
          'id': 'youtube_music',
          'configuration': 'not_required',
          'last_failure': null,
          'last_success_at': null,
        },
        <String, dynamic>{
          'id': 'spotify_import',
          'configuration': 'not_required',
          'last_failure': null,
          'last_success_at': null,
        },
        <String, dynamic>{
          'id': 'lastfm',
          'configuration': 'configured',
          'gate': <String, dynamic>{
            'stop_reason': null,
            'stopped_at': null,
            'rate_limited_until': null,
            'pro_required_since': null,
          },
          'links_needing_reconnect': 0,
        },
      ],
      'listenbrainz': ?listenbrainz,
    };

ProviderTestOutcome _testOutcome(String result, {String? reason}) =>
    ProviderTestDone.fromJson(<String, dynamic>{
      'provider': 'listenbrainz',
      'result': result,
      'reason': reason,
      'latency_ms': 4200,
      'checked_at': '2026-12-19T12:00:00Z',
      'token_configured': true,
    })!;

Future<_FakeProviders> _pump(
  WidgetTester tester,
  MeloraShell shell,
  Map<String, dynamic> body,
) async {
  final _FakeProviders repo = _FakeProviders(body);
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2400)
      : const Size(1500, 2000);
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(shell),
    sessionControllerProvider.overrideWith(_AdminSession.new),
    adminProvidersRepositoryProvider.overrideWithValue(repo),
    serverStatsRepositoryProvider.overrideWithValue(_NoStats()),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        home: const AdminScreen(section: 'providers'),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return repo;
}

void main() {
  setUp(() {
    FakeSignedInSession.userId = 'user-a';
  });

  test('el cuerpo sin la clave listenbrainz no trae fila ni falla', () {
    final AdminProvidersApplied? applied = AdminProvidersApplied.fromJson(
      _body(),
    );
    expect(applied, isNotNull);
    expect(applied!.providers, hasLength(3));
    expect(applied.listenbrainz, isNull);
  });

  test('el bloque listenbrainz se lee con la forma del servidor', () {
    final AdminProvidersApplied applied = AdminProvidersApplied.fromJson(
      _body(
        listenbrainz: <String, dynamic>{
          'token_configured': true,
          'capabilities': <Map<String, dynamic>>[
            <String, dynamic>{'id': 'similar_artists', 'state': 'ok'},
            <String, dynamic>{'id': 'artist_tags', 'state': 'failing'},
            <String, dynamic>{'id': 'artist_top_tracks', 'state': 'unknown'},
            <String, dynamic>{'id': 'tag_tracks', 'state': 'ok'},
            <String, dynamic>{'id': 'track_duration', 'state': 'ok'},
          ],
        },
      ),
    )!;
    final ListenbrainzReport report = applied.listenbrainz!;
    expect(report.isTokenConfigured, isTrue);
    expect(report.capabilities.map((c) => c.id), _capabilityIds);
    expect(report.capabilities[1].state, ListenbrainzCapabilityState.failing);
    expect(report.capabilities[2].state, ListenbrainzCapabilityState.unknown);
  });

  test('un bloque listenbrainz mal formado no tira el resto del cuerpo', () {
    final AdminProvidersApplied? applied = AdminProvidersApplied.fromJson(
      _body(listenbrainz: <String, dynamic>{'token_configured': 'yes'}),
    );
    expect(applied, isNotNull);
    expect(applied!.listenbrainz, isNull);
  });

  test(
    'una capacidad rota o desconocida se ignora y las demás se conservan',
    () {
      final AdminProvidersApplied applied = AdminProvidersApplied.fromJson(
        _body(
          listenbrainz: <String, dynamic>{
            'token_configured': true,
            'capabilities': <Object?>[
              <String, dynamic>{'id': 'similar_artists', 'state': 'failing'},
              <String, dynamic>{
                'id': 'capability_from_the_future',
                'state': 'ok',
              },
              <String, dynamic>{'state': 'ok'},
              'basura',
              <String, dynamic>{'id': 'tag_tracks', 'state': 'ok'},
            ],
          },
        ),
      )!;
      final ListenbrainzReport report = applied.listenbrainz!;
      expect(report.capabilities.map((c) => c.id), <String>[
        'similar_artists',
        'tag_tracks',
      ]);
      expect(listenbrainzChip(report), ProviderChip.havingProblems);
    },
  );

  test('ListenBrainz con problemas suma al contador de atención', () {
    final AdminProvidersApplied failing = AdminProvidersApplied.fromJson(
      _body(
        listenbrainz: _listenbrainz(
          token: true,
          states: <String, String>{'artist_tags': 'failing'},
        ),
      ),
    )!;
    final AdminProvidersApplied calm = AdminProvidersApplied.fromJson(
      _body(listenbrainz: _listenbrainz(token: true)),
    )!;
    final AdminProvidersApplied noData = AdminProvidersApplied.fromJson(
      _body(listenbrainz: _listenbrainz(token: true, fallbackState: 'unknown')),
    )!;
    expect(
      providersNeedingAttention(
        failing.providers,
        listenbrainz: failing.listenbrainz,
      ),
      1,
    );
    expect(providersNeedingAttention(failing.providers), 0);
    expect(
      providersNeedingAttention(
        calm.providers,
        listenbrainz: calm.listenbrainz,
      ),
      0,
    );
    expect(
      providersNeedingAttention(
        noData.providers,
        listenbrainz: noData.listenbrainz,
      ),
      0,
    );
  });

  for (final MeloraShell shell in <MeloraShell>[
    MeloraShell.mobile,
    MeloraShell.desktop,
  ]) {
    group('ListenBrainz en ${shell.name}', () {
      testWidgets('sin la clave no hay fila', (tester) async {
        await _pump(tester, shell, _body());
        expect(find.text('ListenBrainz'), findsNothing);
        expect(find.text('Last.fm'), findsOne);
      });

      testWidgets('con token: lo dice y no enseña cómo ponerlo', (
        tester,
      ) async {
        await _pump(
          tester,
          shell,
          _body(listenbrainz: _listenbrainz(token: true)),
        );
        expect(find.text('ListenBrainz'), findsOne);
        expect(
          find.text(AppStrings.providersListenbrainzToken(isConfigured: true)),
          findsOne,
        );
        expect(find.text(AppStrings.providersListenbrainzSetup), findsNothing);
      });

      testWidgets('sin token: lo dice y explica la variable de entorno', (
        tester,
      ) async {
        await _pump(
          tester,
          shell,
          _body(listenbrainz: _listenbrainz(token: false)),
        );
        expect(
          find.text(AppStrings.providersListenbrainzToken(isConfigured: false)),
          findsOne,
        );
        expect(
          find.text(AppStrings.providersListenbrainzToken(isConfigured: true)),
          findsNothing,
        );
        expect(find.text(AppStrings.providersListenbrainzSetup), findsOne);
      });

      testWidgets('alguna capacidad con fallos: Having problems', (
        tester,
      ) async {
        await _pump(
          tester,
          shell,
          _body(
            listenbrainz: _listenbrainz(
              token: true,
              states: <String, String>{'artist_tags': 'failing'},
            ),
          ),
        );
        final String label = AppStrings.providerChipLabel(
          ProviderChip.havingProblems,
        );
        expect(
          find.text(shell == MeloraShell.desktop ? '⚠ $label' : label),
          findsOne,
        );
      });

      testWidgets('todas desconocidas: sin datos aún', (tester) async {
        await _pump(
          tester,
          shell,
          _body(
            listenbrainz: _listenbrainz(token: true, fallbackState: 'unknown'),
          ),
        );
        final String label = AppStrings.providerChipLabel(ProviderChip.noData);
        expect(
          find.text(shell == MeloraShell.desktop ? '– $label' : label),
          findsOne,
        );
      });

      testWidgets('Test correcto: prueba listenbrainz y dice Working', (
        tester,
      ) async {
        final _FakeProviders repo = await _pump(
          tester,
          shell,
          _body(listenbrainz: _listenbrainz(token: true)),
        );
        repo.testOutcome = _testOutcome('ok');
        repo.testGate = Completer<void>();
        await tester.tap(find.text(AppStrings.providersTest).at(3));
        await tester.pump();
        expect(find.text(AppStrings.providersTesting), findsOne);
        expect(find.text(AppStrings.providersListenbrainzSlowTest), findsOne);

        repo.testGate!.complete();
        await tester.pump();
        await tester.pump();
        expect(repo.tested, <ProviderKind>[ProviderKind.listenbrainz]);
        expect(find.text(AppStrings.providersTestWorking(4200)), findsOne);
        expect(
          find.text(AppStrings.providersListenbrainzSlowTest),
          findsNothing,
        );
      });

      for (final (String reason, String text) in <(String, String)>[
        ('labs_unavailable', 'ListenBrainz Labs is not responding'),
        ('token_rejected', 'ListenBrainz rejected the token'),
        ('rate_limited', 'ListenBrainz rate limit'),
      ]) {
        testWidgets('Test fallido con $reason: motivo traducido', (
          tester,
        ) async {
          final _FakeProviders repo = await _pump(
            tester,
            shell,
            _body(listenbrainz: _listenbrainz(token: true)),
          );
          repo.testOutcome = _testOutcome('failed', reason: reason);
          await tester.tap(find.text(AppStrings.providersTest).at(3));
          await tester.pump();
          await tester.pump();
          expect(find.text(AppStrings.providersTestFailed(text)), findsOne);
        });
      }

      testWidgets('Test limitado (429): cuenta atrás en el botón', (
        tester,
      ) async {
        final _FakeProviders repo = await _pump(
          tester,
          shell,
          _body(listenbrainz: _listenbrainz(token: true)),
        );
        repo.testOutcome = const ProviderTestCoolingDown(90);
        await tester.tap(find.text(AppStrings.providersTest).at(3));
        await tester.pump();
        await tester.pump();
        expect(
          find.text(
            shell == MeloraShell.desktop
                ? AppStrings.providersTestAgainDesktop(90)
                : AppStrings.providersTestAgainMobile(90),
          ),
          findsOne,
        );
        await tester.pumpWidget(const SizedBox.shrink());
      });
    });
  }
}
