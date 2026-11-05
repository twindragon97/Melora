// M23c C4: «Save as playlist» en la pantalla de mix, en las dos shells.
// Una pulsación = una `Idempotency-Key`; los reintentos de esa pulsación la
// reutilizan; el error deja marca y aviso con «Retry»; con éxito, el botón
// confirma y el aviso ofrece «Open».

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/state/listen_accumulator.dart'
    show listenIdGeneratorProvider;
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/fake_playlists_repository.dart';
import '../../support/quiet_downloads_sync.dart';

const String _mixId = '9b1d2f64-3c0e-4f0a-9a57-8d3e5c1a6b22';

final User _user = User(
  id: 'u1',
  username: 'u1',
  displayName: 'Joel',
  email: 'u1@melora.test',
  role: Role.listener,
  permissions: const <Permission>{Permission.downloadsRequest},
  avatarArtworkId: null,
  memberSince: DateTime.utc(2026, 1, 1),
  trackCount: 0,
);

class _Session extends SessionController {
  @override
  SessionState build() => SessionState(
    phase: ConnectionPhase.authenticated,
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    user: _user,
    permissions: const <Permission>{Permission.downloadsRequest},
    rememberDevice: false,
    activeSessions: const <Session>[],
  );

  void signOutLocally() =>
      state = state.copyWith(phase: ConnectionPhase.authRequired);
}

/// Registra las claves y responde lo que se le programe; con [gate] retiene la
/// respuesta para ver el botón esperando.
class _SavingRepository extends FakePlaylistsRepository {
  final List<String> keys = <String>[];
  final List<int> generations = <int>[];
  final List<PlaylistsResult<PlaylistSummary>> script =
      <PlaylistsResult<PlaylistSummary>>[];
  Completer<void>? gate;

  @override
  Future<PlaylistsResult<PlaylistSummary>> saveMixAsPlaylist({
    required String baseUrl,
    required String mixId,
    required int generation,
    required String localDate,
    required String idempotencyKey,
  }) async {
    keys.add(idempotencyKey);
    generations.add(generation);
    await gate?.future;
    if (script.isNotEmpty) {
      return script.removeAt(0);
    }
    return PlaylistsSuccess<PlaylistSummary>(
      FakePlaylistsRepository.summary('saved-${keys.length}'),
    );
  }
}

/// Generación que sirve el mix; una prueba la cambia para simular una recarga.
int? _servedGeneration = 7;

MixDetail _detail({int? generation}) => MixDetail(
  summary: MixSummary.tryParse(<String, dynamic>{
    'id': _mixId,
    'kind': 'daily',
    'slot': 1,
    'generated_at': '2026-11-03T12:00:00Z',
    'item_count': 0,
  })!,
  version: 1,
  generation: generation,
  items: const [],
);

Future<({ProviderContainer container, _SavingRepository repository})> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  int? generation = 7,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  addTearDown(tester.view.reset);
  _servedGeneration = generation;
  final _SavingRepository repository = _SavingRepository();
  int issued = 0;
  final ProviderContainer container = ProviderContainer(
    overrides: [
      ...quietDownloadRowsReader,
      platformOverrideProvider.overrideWithValue(shell),
      sessionControllerProvider.overrideWith(_Session.new),
      playlistsRepositoryProvider.overrideWithValue(repository),
      listenIdGeneratorProvider.overrideWithValue(() => 'key-${++issued}'),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      mixDetailProvider(
        _mixId,
      ).overrideWith((Ref ref) async => _detail(generation: _servedGeneration)),
    ],
  );
  addTearDown(container.dispose);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => const Scaffold(body: MixScreen(mixId: _mixId)),
      ),
      GoRoute(
        path: '/playlist/:id',
        builder: (_, GoRouterState state) =>
            Scaffold(body: Text('opened ${state.pathParameters['id']}')),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        routerConfig: router,
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return (container: container, repository: repository);
}

Finder _saveButton(MeloraShell shell) => shell == MeloraShell.desktop
    ? find.text(AppStrings.playlistSaveAsPlaylist)
    : find.byTooltip(AppStrings.playlistSaveAsPlaylist);

Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 5; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

void main() {
  test(
    'el repositorio manda Idempotency-Key y el cuerpo del contrato',
    () async {
      final _CapturingAdapter adapter = _CapturingAdapter();
      final Dio dio = Dio()..httpClientAdapter = adapter;

      final PlaylistsResult<PlaylistSummary> result =
          await DioPlaylistsRepository(dio).saveMixAsPlaylist(
            baseUrl: 'http://melora.test/',
            mixId: _mixId,
            generation: 7,
            localDate: '2026-11-05',
            idempotencyKey: 'abc-123',
          );

      expect(adapter.options.method, 'POST');
      expect(
        adapter.options.uri.toString(),
        'http://melora.test/api/v1/me/mixes/$_mixId/save',
      );
      expect(adapter.options.headers['Idempotency-Key'], 'abc-123');
      expect(adapter.sentBody, <String, Object?>{
        'generation': 7,
        'local_date': '2026-11-05',
      });
      expect(result, isA<PlaylistsSuccess<PlaylistSummary>>());
      expect(
        (result as PlaylistsSuccess<PlaylistSummary>).value.id,
        'playlist-1',
      );
    },
  );

  test('409 conflict.mix_generation_gone se distingue de otros 409', () async {
    final Dio dio =
        Dio(BaseOptions(validateStatus: (int? s) => s != null && s < 300))
          ..httpClientAdapter = _CapturingAdapter(
            status: 409,
            body: <String, Object?>{'code': 'conflict.mix_generation_gone'},
          );

    final PlaylistsResult<PlaylistSummary> result =
        await DioPlaylistsRepository(dio).saveMixAsPlaylist(
          baseUrl: 'http://melora.test',
          mixId: _mixId,
          generation: 7,
          localDate: '2026-11-05',
          idempotencyKey: 'k',
        );

    expect(
      (result as PlaylistsFailure<PlaylistSummary>).code,
      PlaylistsErrorCode.mixGenerationGone,
    );
  });

  test('409 conflict.idempotency_key_reused tiene código propio', () async {
    final Dio dio =
        Dio(BaseOptions(validateStatus: (int? s) => s != null && s < 300))
          ..httpClientAdapter = _CapturingAdapter(
            status: 409,
            body: <String, Object?>{'code': 'conflict.idempotency_key_reused'},
          );

    final PlaylistsResult<PlaylistSummary> result =
        await DioPlaylistsRepository(dio).saveMixAsPlaylist(
          baseUrl: 'http://melora.test',
          mixId: _mixId,
          generation: 7,
          localDate: '2026-11-05',
          idempotencyKey: 'k',
        );

    expect(
      (result as PlaylistsFailure<PlaylistSummary>).code,
      PlaylistsErrorCode.idempotencyKeyReused,
    );
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('sin generation (servidor viejo) no hay botón', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, generation: null);

        expect(_saveButton(shell), findsNothing);
      });

      testWidgets('cada pulsación usa una clave nueva y confirma con «Open»', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(tester, shell);
        expect(_saveButton(shell), findsOneWidget);

        await tester.tap(_saveButton(shell));
        await _settle(tester);
        await tester.tap(_saveButton(shell));
        await _settle(tester);

        expect(harness.repository.keys, <String>['key-1', 'key-2']);
        final ToastState toast = harness.container.read(
          toastControllerProvider,
        );
        expect(toast.message, AppStrings.playlistSavedAsPlaylistConfirmation);
        expect(toast.actions.single.label, AppStrings.mixSaveOpen);
        expect(find.byIcon(Icons.check_rounded), findsOneWidget);
      });

      testWidgets('«Open» lleva a la playlist nueva', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(tester, shell);

        await tester.tap(_saveButton(shell));
        await _settle(tester);
        harness.container
            .read(toastControllerProvider)
            .actions
            .single
            .onPressed();
        await _settle(tester);

        expect(find.text('opened saved-1'), findsOneWidget);
      });

      testWidgets('la playlist guardada entra en la lista de la Biblioteca', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(tester, shell);
        // La Biblioteca ya cargó (vacía) antes de guardar.
        await harness.container
            .read(playlistsControllerProvider.notifier)
            .reload();

        await tester.tap(_saveButton(shell));
        await _settle(tester);

        expect(
          harness.container
              .read(playlistsControllerProvider)
              .playlists
              .map((PlaylistSummary playlist) => playlist.id),
          <String>['saved-1'],
        );
      });

      testWidgets('mientras espera enseña espera y no admite otra pulsación', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(tester, shell);
        final Completer<void> gate = Completer<void>();
        harness.repository.gate = gate;

        await tester.tap(_saveButton(shell));
        await tester.pump();
        expect(find.byType(CircularProgressIndicator), findsOneWidget);
        await tester.tap(find.byType(CircularProgressIndicator));
        await tester.pump();

        expect(harness.repository.keys, <String>['key-1']);
        gate.complete();
        await _settle(tester);
        expect(find.byType(CircularProgressIndicator), findsNothing);
      });

      testWidgets('R-c12: un éxito que llega tras cerrar sesión no avisa', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(tester, shell);
        final Completer<void> gate = Completer<void>();
        harness.repository.gate = gate;

        await tester.tap(_saveButton(shell));
        await tester.pump();
        (harness.container.read(sessionControllerProvider.notifier)
                as _Session)
            .signOutLocally();
        await tester.pump();
        gate.complete();
        await _settle(tester);

        expect(harness.container.read(toastControllerProvider).message, isNull);
        expect(find.text(AppStrings.playlistSavedAsPlaylistConfirmation), findsNothing);
      });

      testWidgets('un error deja marca y «Retry» reutiliza la misma clave', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(tester, shell);
        harness.repository.script.add(
          const PlaylistsFailure<PlaylistSummary>(PlaylistsErrorCode.network),
        );

        await tester.tap(_saveButton(shell));
        await _settle(tester);

        expect(find.byIcon(Icons.error_outline_rounded), findsOneWidget);
        final ToastState failed = harness.container.read(
          toastControllerProvider,
        );
        expect(failed.message, AppStrings.mixSaveFailed);
        expect(failed.actions.single.label, AppStrings.mixSaveRetry);

        failed.actions.single.onPressed();
        await _settle(tester);

        expect(harness.repository.keys, <String>['key-1', 'key-1']);
        expect(find.byIcon(Icons.check_rounded), findsOneWidget);
        expect(
          harness.container.read(toastControllerProvider).actions.single.label,
          AppStrings.mixSaveOpen,
        );
      });

      testWidgets('generación caducada: avisa y recarga el mix, sin «Retry»', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(tester, shell);
        harness.repository.script.add(
          const PlaylistsFailure<PlaylistSummary>(
            PlaylistsErrorCode.mixGenerationGone,
          ),
        );

        await tester.tap(_saveButton(shell));
        await _settle(tester);

        final ToastState toast = harness.container.read(
          toastControllerProvider,
        );
        expect(toast.message, AppStrings.mixSaveGenerationGone);
        expect(toast.actions, isEmpty);
        expect(find.byIcon(Icons.error_outline_rounded), findsOneWidget);
      });

      testWidgets('el Retry repite la generación original aunque el mix cambie', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(tester, shell);
        harness.repository.script.add(
          const PlaylistsFailure<PlaylistSummary>(PlaylistsErrorCode.network),
        );
        await tester.tap(_saveButton(shell));
        await _settle(tester);
        final ToastState failed = harness.container.read(
          toastControllerProvider,
        );

        _servedGeneration = 8;
        harness.container.invalidate(mixDetailProvider(_mixId));
        for (int i = 0; i < 5; i++) {
          await tester.pump(const Duration(milliseconds: 50));
        }
        failed.actions.single.onPressed();
        await _settle(tester);

        expect(harness.repository.keys, <String>['key-1', 'key-1']);
        expect(harness.repository.generations, <int>[7, 7]);
      });

      testWidgets('clave reutilizada: aviso honesto y sin «Retry»', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(tester, shell);
        harness.repository.script.add(
          const PlaylistsFailure<PlaylistSummary>(
            PlaylistsErrorCode.idempotencyKeyReused,
          ),
        );

        await tester.tap(_saveButton(shell));
        await _settle(tester);

        final ToastState toast = harness.container.read(
          toastControllerProvider,
        );
        expect(toast.message, AppStrings.mixSaveUnconfirmed);
        expect(toast.actions, isEmpty);
      });

      testWidgets('notFound: sin «Retry»', (WidgetTester tester) async {
        final harness = await _pump(tester, shell);
        harness.repository.script.add(
          const PlaylistsFailure<PlaylistSummary>(PlaylistsErrorCode.notFound),
        );

        await tester.tap(_saveButton(shell));
        await _settle(tester);

        final ToastState toast = harness.container.read(
          toastControllerProvider,
        );
        expect(toast.message, AppStrings.mixSaveFailed);
        expect(toast.actions, isEmpty);
      });

      testWidgets('el Retry con otra petición en vuelo no envía una segunda', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(tester, shell);
        harness.repository.script.add(
          const PlaylistsFailure<PlaylistSummary>(PlaylistsErrorCode.network),
        );
        await tester.tap(_saveButton(shell));
        await _settle(tester);
        final ToastState failed = harness.container.read(
          toastControllerProvider,
        );

        final Completer<void> gate = Completer<void>();
        harness.repository.gate = gate;
        await tester.tap(_saveButton(shell));
        await tester.pump();
        expect(harness.repository.keys, <String>['key-1', 'key-2']);

        failed.actions.single.onPressed();
        await tester.pump();

        expect(harness.repository.keys, <String>['key-1', 'key-2']);
        gate.complete();
        await _settle(tester);
      });
    });
  }
}

class _CapturingAdapter implements HttpClientAdapter {
  _CapturingAdapter({this.status = 201, this.body});

  final int status;
  final Object? body;
  late RequestOptions options;
  Object? sentBody;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    this.options = options;
    sentBody = options.data;
    final Object payload =
        body ??
        <String, Object?>{
          'playlist': <String, Object?>{
            'id': 'playlist-1',
            'name': 'Daily Mix 1 · Nov 5',
            'description': null,
            'track_count': 0,
            'created_at': '2026-11-05T10:00:00Z',
            'updated_at': '2026-11-05T10:00:00Z',
            'revision': 1,
          },
        };
    return ResponseBody.fromString(
      jsonEncode(payload),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }
}
