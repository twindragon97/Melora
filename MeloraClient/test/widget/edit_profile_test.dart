// M24a-1b C3: «Edit profile» (nombre y foto) contra `PATCH /me/profile` y
// `PUT`/`DELETE`/`GET /me/avatar`. Las respuestas pasan por el
// `ProfileRepository` real con un adaptador que devuelve `problem+json` con la
// forma que emite el servidor; el selector de imágenes es una costura falsa.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/profile_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/settings/edit_profile.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/avatar_picker.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

/// PNG de 1x1 píxel, decodificable por Flutter.
final Uint8List _png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA'
  '60e6kgAAAABJRU5ErkJggg==',
);

class _Adapter implements HttpClientAdapter {
  _Adapter({this.patch, this.put, this.avatarBytes, this.gate});

  /// Si se da, `PUT` y `PATCH` esperan a que se complete (petición en vuelo).
  final Completer<void>? gate;

  /// `(status, body)` por método; `null` = `204` vacío (`PUT` = `200` con
  /// versión `v2`).
  final (int, Map<String, dynamic>?)? patch;
  final (int, Map<String, dynamic>?)? put;
  final Uint8List? avatarBytes;
  final List<RequestOptions> requests = <RequestOptions>[];

  List<RequestOptions> of(String method) =>
      requests.where((RequestOptions r) => r.method == method).toList();

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    if (options.method == 'PUT' || options.method == 'PATCH') {
      await gate?.future;
    }
    switch (options.method) {
      case 'GET':
        if (avatarBytes == null) {
          return _json(404, _problem(404, 'users.avatar_not_found', 'x'));
        }
        return ResponseBody.fromBytes(
          avatarBytes!,
          200,
          headers: <String, List<String>>{
            Headers.contentTypeHeader: <String>['image/png'],
          },
        );
      case 'PATCH':
        return _reply(patch, 204, null);
      case 'PUT':
        return _reply(put, 200, <String, dynamic>{'avatar_version': 'v2'});
      default:
        return _json(204, null);
    }
  }

  ResponseBody _reply(
    (int, Map<String, dynamic>?)? configured,
    int okStatus,
    Map<String, dynamic>? okBody,
  ) {
    final (int status, Map<String, dynamic>? body) =
        configured ?? (okStatus, okBody);
    return _json(status, body);
  }

  ResponseBody _json(int status, Map<String, dynamic>? body) {
    return ResponseBody.fromString(
      body == null ? '' : jsonEncode(body),
      status,
      headers: <String, List<String>>{
        if (body != null)
          Headers.contentTypeHeader: <String>[
            status >= 400 ? 'application/problem+json' : 'application/json',
          ],
      },
    );
  }
}

/// La forma de `problem_response` del servidor.
Map<String, dynamic> _problem(int status, String code, String detail) =>
    <String, dynamic>{
      'type': 'about:blank',
      'title': 'x',
      'status': status,
      'detail': detail,
      'code': code,
      'request_id': 'req-1',
    };

class _FakePicker implements AvatarPicker {
  _FakePicker(this.result);

  final Uint8List? result;
  int calls = 0;

  @override
  Future<Uint8List?> pick() async {
    calls++;
    return result;
  }
}

class _Session extends SessionController {
  _Session(this.initialAvatarVersion);

  final String? initialAvatarVersion;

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
    user: User(
      id: 'user-a',
      username: 'alice',
      displayName: 'Old Name',
      email: 'a@melora.test',
      role: Role.listener,
      permissions: const <Permission>{},
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
      avatarVersion: initialAvatarVersion,
    ),
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}
}

Future<ProviderContainer> _pump(
  WidgetTester tester,
  MeloraShell shell,
  _Adapter adapter, {
  String? avatarVersion,
  Uint8List? picked,
  bool disableAnimations = false,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2000)
      : const Size(1400, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (BuildContext context, GoRouterState state) =>
            const SettingsSectionScreen(section: 'account'),
      ),
      GoRoute(
        path: Routes.settingsSectionPattern,
        builder: (BuildContext context, GoRouterState state) =>
            SettingsSectionScreen(section: state.pathParameters['section']!),
      ),
    ],
  );
  addTearDown(router.dispose);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(() => _Session(avatarVersion)),
      profileRepositoryProvider.overrideWithValue(
        ProfileRepository(Dio()..httpClientAdapter = adapter),
      ),
      avatarPickerProvider.overrideWithValue(_FakePicker(picked)),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        routerConfig: router,
        builder: (BuildContext context, Widget? child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(disableAnimations: disableAnimations),
          child: child!,
        ),
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
      ),
    ),
  );
  await tester.pumpAndSettle();
  await tester.tap(
    find.text(
      shell == MeloraShell.mobile
          ? AppStrings.accountEditPill
          : AppStrings.profileEditProfile,
    ),
  );
  await tester.pumpAndSettle();
  return container;
}

User _user(ProviderContainer container) =>
    container.read(sessionControllerProvider).user!;

void main() {
  test('repositorio: PATCH /me/profile traduce cada código', () async {
    final Map<(int, String), Type> cases = <(int, String), Type>{
      (400, 'users.display_name_invalid'): ProfileNameInvalid,
      (429, 'rate_limited'): ProfileRateLimited,
      (503, 'unavailable'): ProfileUnavailable,
      (500, 'internal'): ProfileFailure,
    };
    for (final MapEntry<(int, String), Type> entry in cases.entries) {
      final _Adapter adapter = _Adapter(
        patch: (entry.key.$1, _problem(entry.key.$1, entry.key.$2, 'detalle')),
      );
      final ProfileUpdateResult result = await ProfileRepository(
        Dio()..httpClientAdapter = adapter,
      ).updateDisplayName(baseUrl: 'http://melora.test/', displayName: 'x');
      expect(result.runtimeType, entry.value, reason: '${entry.key}');
      expect(
        adapter.requests.single.uri.toString(),
        'http://melora.test/api/v1/me/profile',
      );
    }
    final _Adapter ok = _Adapter();
    final ProfileUpdateResult success = await ProfileRepository(
      Dio()..httpClientAdapter = ok,
    ).updateDisplayName(baseUrl: 'http://melora.test', displayName: null);
    expect(success, isA<ProfileUpdated>());
    expect(ok.requests.single.method, 'PATCH');
    expect(ok.requests.single.data, <String, dynamic>{'display_name': null});
  });

  test('repositorio: avatar PUT, DELETE y GET', () async {
    final Map<(int, String), Type> cases = <(int, String), Type>{
      (413, 'users.avatar_too_large'): AvatarTooLarge,
      (415, 'users.avatar_unsupported'): AvatarUnsupported,
      (422, 'users.avatar_too_many_pixels'): AvatarTooManyPixels,
      (429, 'rate_limited'): AvatarRateLimited,
      (503, 'unavailable'): AvatarUnavailable,
      (500, 'internal'): AvatarFailure,
    };
    for (final MapEntry<(int, String), Type> entry in cases.entries) {
      final _Adapter adapter = _Adapter(
        put: (entry.key.$1, _problem(entry.key.$1, entry.key.$2, 'detalle')),
      );
      final AvatarResult result = await ProfileRepository(
        Dio()..httpClientAdapter = adapter,
      ).uploadAvatar(baseUrl: 'http://melora.test', bytes: _png);
      expect(result.runtimeType, entry.value, reason: '${entry.key}');
      expect(adapter.requests.single.method, 'PUT');
      expect(
        adapter.requests.single.uri.toString(),
        'http://melora.test/api/v1/me/avatar',
      );
    }
    final _Adapter ok = _Adapter(avatarBytes: _png);
    final ProfileRepository repository = ProfileRepository(
      Dio()..httpClientAdapter = ok,
    );
    final AvatarResult uploaded = await repository.uploadAvatar(
      baseUrl: 'http://melora.test',
      bytes: _png,
    );
    expect((uploaded as AvatarUploaded).version, 'v2');
    expect(
      await repository.removeAvatar(baseUrl: 'http://melora.test'),
      isA<AvatarRemoved>(),
    );
    expect(ok.requests.last.method, 'DELETE');
    expect(await repository.fetchAvatar(baseUrl: 'http://melora.test'), _png);
    expect(
      await ProfileRepository(
        Dio()..httpClientAdapter = _Adapter(),
      ).fetchAvatar(baseUrl: 'http://melora.test'),
      isNull,
    );
  });

  for (final (String name, MeloraShell shell) in <(String, MeloraShell)>[
    ('móvil', MeloraShell.mobile),
    ('escritorio', MeloraShell.desktop),
  ]) {
    group(name, () {
      testWidgets('Edit abre la hoja con foto, nombre y guardar', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, _Adapter());
        expect(find.text(AppStrings.editProfileChangePhoto), findsOneWidget);
        expect(find.text(AppStrings.editProfileName), findsOneWidget);
        expect(find.text(AppStrings.editProfileSave), findsOneWidget);
        // Sin foto no se ofrece quitarla.
        expect(find.text(AppStrings.editProfileRemovePhoto), findsNothing);
      });

      testWidgets('guardar el nombre actualiza el hero en el sitio', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter();
        final ProviderContainer container = await _pump(tester, shell, adapter);
        await tester.enterText(find.byType(TextField), '  New Name  ');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();

        expect(adapter.of('PATCH').single.data, <String, dynamic>{
          'display_name': 'New Name',
        });
        expect(_user(container).displayName, 'New Name');
        // La hoja se cerró y el hero sigue en la misma pantalla con el nombre.
        expect(find.text(AppStrings.editProfileSave), findsNothing);
        expect(find.text('New Name'), findsOneWidget);
        expect(find.text('Old Name'), findsNothing);
      });

      testWidgets('nombre vacío restablece al usuario', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter();
        final ProviderContainer container = await _pump(tester, shell, adapter);
        await tester.enterText(find.byType(TextField), '   ');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();

        expect(adapter.of('PATCH').single.data, <String, dynamic>{
          'display_name': null,
        });
        expect(_user(container).displayName, 'alice');
      });

      testWidgets('400: el error queda bajo el campo y el nombre no cambia', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(
          patch: (
            400,
            _problem(400, 'users.display_name_invalid', 'Nombre no válido.'),
          ),
        );
        final ProviderContainer container = await _pump(tester, shell, adapter);
        await tester.enterText(find.byType(TextField), 'Bad');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.editProfileNameInvalid), findsOneWidget);
        expect(_user(container).displayName, 'Old Name');
        await tester.pump(const Duration(seconds: 30));
        expect(find.text(AppStrings.editProfileNameInvalid), findsOneWidget);
      });

      testWidgets('503: aviso persistente y la hoja sigue abierta', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(
          patch: (503, _problem(503, 'unavailable', 'ocupado')),
        );
        await _pump(tester, shell, adapter);
        await tester.enterText(find.byType(TextField), 'Other');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();

        await tester.pump(const Duration(seconds: 30));
        expect(find.text(AppStrings.editProfileUnavailable), findsOneWidget);
        expect(find.text(AppStrings.editProfileSave), findsOneWidget);
      });

      testWidgets('Remove photo sólo prepara: DELETE al guardar', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(avatarBytes: _png);
        final ProviderContainer container = await _pump(
          tester,
          shell,
          adapter,
          avatarVersion: 'v1',
        );
        expect(find.byType(Image), findsWidgets);
        await tester.tap(find.text(AppStrings.editProfileRemovePhoto));
        await tester.pumpAndSettle();

        // Vista previa en la inicial, sin petición ni cambio de sesión.
        expect(adapter.of('DELETE'), isEmpty);
        expect(_user(container).avatarVersion, 'v1');
        // La pantalla de detrás conserva la foto; la hoja ya no la enseña.
        expect(
          find.descendant(
            of: find.byType(EditProfileForm),
            matching: find.byType(Image),
          ),
          findsNothing,
        );
        expect(find.text(AppStrings.editProfileRemovePhoto), findsNothing);
        expect(find.text('O'), findsWidgets);

        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();
        expect(adapter.of('DELETE'), hasLength(1));
        expect(adapter.of('PATCH'), isEmpty);
        expect(_user(container).avatarVersion, isNull);
        expect(find.text(AppStrings.editProfileSave), findsNothing);
      });

      testWidgets('elegir una foto no sube nada hasta Save', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(avatarBytes: _png);
        final ProviderContainer container = await _pump(
          tester,
          shell,
          adapter,
          picked: _png,
        );
        await tester.tap(find.text(AppStrings.editProfileChangePhoto));
        await tester.pumpAndSettle();

        // Vista previa local; sesión y servidor intactos.
        expect(adapter.requests, isEmpty);
        expect(_user(container).avatarVersion, isNull);
        expect(find.text(AppStrings.editProfileRemovePhoto), findsOneWidget);
        expect(
          find.descendant(
            of: find.byType(EditProfileForm),
            matching: find.byType(Image),
          ),
          findsOneWidget,
        );

        await tester.enterText(find.byType(TextField), 'New Name');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();
        expect(adapter.of('PUT'), hasLength(1));
        expect(adapter.of('PATCH'), hasLength(1));
        // El GET es la descarga del avatar nuevo, no una escritura.
        expect(
          adapter.requests
              .map((RequestOptions r) => r.method)
              .where((String m) => m != 'GET')
              .toList(),
          <String>['PUT', 'PATCH'],
        );
        expect(_user(container).avatarVersion, 'v2');
        expect(_user(container).displayName, 'New Name');
        expect(find.text(AppStrings.editProfileSave), findsNothing);
      });

      testWidgets('Cancel tras elegir una foto no envía nada', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter();
        final ProviderContainer container = await _pump(
          tester,
          shell,
          adapter,
          picked: _png,
        );
        await tester.tap(find.text(AppStrings.editProfileChangePhoto));
        await tester.pumpAndSettle();
        await tester.tap(find.text(AppStrings.cancel));
        await tester.pumpAndSettle();

        expect(adapter.requests, isEmpty);
        expect(_user(container).avatarVersion, isNull);
        expect(find.text(AppStrings.editProfileSave), findsNothing);
      });

      testWidgets(
        '415 al guardar: sigue abierta, con vista previa y sin nombre',
        (WidgetTester tester) async {
          final _Adapter adapter = _Adapter(
            put: (415, _problem(415, 'users.avatar_unsupported', 'solo PNG')),
            avatarBytes: _png,
          );
          final ProviderContainer container = await _pump(
            tester,
            shell,
            adapter,
            avatarVersion: 'v1',
            picked: _png,
          );
          await tester.tap(find.text(AppStrings.editProfileChangePhoto));
          await tester.pumpAndSettle();
          await tester.enterText(find.byType(TextField), 'New Name');
          await tester.tap(find.text(AppStrings.editProfileSave));
          await tester.pumpAndSettle();

          expect(
            find.text(AppStrings.editProfilePhotoUnsupported),
            findsOneWidget,
          );
          expect(find.text(AppStrings.editProfileSave), findsOneWidget);
          expect(adapter.of('PATCH'), isEmpty);
          expect(_user(container).avatarVersion, 'v1');
          expect(_user(container).displayName, 'Old Name');
          expect(find.byType(Image), findsWidgets);
          expect(find.text(AppStrings.editProfileRemovePhoto), findsOneWidget);
        },
      );

      testWidgets('foto aplicada y nombre rechazado: la foto queda en sesión', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(
          patch: (
            400,
            _problem(400, 'users.display_name_invalid', 'Nombre no válido.'),
          ),
          avatarBytes: _png,
        );
        final ProviderContainer container = await _pump(
          tester,
          shell,
          adapter,
          picked: _png,
        );
        await tester.tap(find.text(AppStrings.editProfileChangePhoto));
        await tester.pumpAndSettle();
        await tester.enterText(find.byType(TextField), 'Bad');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.editProfileNameInvalid), findsOneWidget);
        expect(_user(container).avatarVersion, 'v2');
        // Un segundo intento no vuelve a subir la foto.
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();
        expect(adapter.of('PUT'), hasLength(1));
        expect(adapter.of('PATCH'), hasLength(2));
      });

      testWidgets(
        'cerrar la hoja con el guardado en vuelo aplica foto y nombre',
        (WidgetTester tester) async {
          final Completer<void> gate = Completer<void>();
          final _Adapter adapter = _Adapter(avatarBytes: _png, gate: gate);
          final ProviderContainer container = await _pump(
            tester,
            shell,
            adapter,
            picked: _png,
          );
          await tester.tap(find.text(AppStrings.editProfileChangePhoto));
          await tester.pumpAndSettle();
          await tester.enterText(find.byType(TextField), 'New Name');
          await tester.tap(find.text(AppStrings.editProfileSave));
          await tester.pump(const Duration(milliseconds: 100));
          expect(adapter.of('PUT'), hasLength(1));

          Navigator.of(tester.element(find.byType(EditProfileForm))).pop();
          await tester.pumpAndSettle();
          expect(find.text(AppStrings.editProfileSave), findsNothing);

          gate.complete();
          await tester.pumpAndSettle();
          // Deja correr la descarga del avatar nuevo que lanza el hero.
          await tester.pump(const Duration(seconds: 1));

          expect(adapter.of('PATCH'), hasLength(1));
          expect(_user(container).avatarVersion, 'v2');
          expect(_user(container).displayName, 'New Name');
          expect(
            container.read(toastControllerProvider).message,
            AppStrings.editProfileDone,
          );
        },
      );

      testWidgets('cerrar la hoja y fallar el guardado: aviso, no silencio', (
        WidgetTester tester,
      ) async {
        final Completer<void> gate = Completer<void>();
        final _Adapter adapter = _Adapter(
          put: (500, _problem(500, 'internal', 'x')),
          avatarBytes: _png,
          gate: gate,
        );
        final ProviderContainer container = await _pump(
          tester,
          shell,
          adapter,
          avatarVersion: 'v1',
          picked: _png,
        );
        await tester.tap(find.text(AppStrings.editProfileChangePhoto));
        await tester.pumpAndSettle();
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pump(const Duration(milliseconds: 100));
        expect(adapter.of('PUT'), hasLength(1));
        Navigator.of(tester.element(find.byType(EditProfileForm))).pop();
        await tester.pumpAndSettle();
        gate.complete();
        await tester.pumpAndSettle();

        expect(_user(container).avatarVersion, 'v1');
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.editProfileFailed,
        );
      });

      Future<void> startSaving(
        WidgetTester tester,
        Completer<void> gate, {
        bool disableAnimations = false,
      }) async {
        await _pump(
          tester,
          shell,
          _Adapter(gate: gate),
          disableAnimations: disableAnimations,
        );
        await tester.enterText(find.byType(TextField), 'New Name');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pump(const Duration(milliseconds: 100));
        expect(find.text(AppStrings.editProfileSaving), findsOneWidget);
      }

      testWidgets('guardando muestra la rueda', (WidgetTester tester) async {
        final Completer<void> gate = Completer<void>();
        await startSaving(tester, gate);
        expect(find.byType(CircularProgressIndicator), findsOneWidget);
        gate.complete();
        await tester.pumpAndSettle();
      });

      testWidgets('disableAnimations: guardando no hay rueda', (
        WidgetTester tester,
      ) async {
        final Completer<void> gate = Completer<void>();
        await startSaving(tester, gate, disableAnimations: true);
        expect(find.byType(CircularProgressIndicator), findsNothing);
        gate.complete();
        await tester.pumpAndSettle();
      });

      testWidgets('reduceMotion de la plataforma: guardando no hay rueda', (
        WidgetTester tester,
      ) async {
        tester.platformDispatcher.accessibilityFeaturesTestValue =
            const FakeAccessibilityFeatures(reduceMotion: true);
        addTearDown(
          tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
        );
        final Completer<void> gate = Completer<void>();
        await startSaving(tester, gate);
        expect(find.byType(CircularProgressIndicator), findsNothing);
        gate.complete();
        await tester.pumpAndSettle();
      });

      testWidgets('Edit y Save exponen rol de botón y estado habilitado', (
        WidgetTester tester,
      ) async {
        final SemanticsHandle handle = tester.ensureSemantics();
        final Completer<void> gate = Completer<void>();
        await _pump(tester, shell, _Adapter(gate: gate));
        expect(
          tester.getSemantics(
            find.bySemanticsLabel(AppStrings.editProfileSave),
          ),
          matchesSemantics(
            label: AppStrings.editProfileSave,
            isButton: true,
            hasEnabledState: true,
            isEnabled: true,
            hasTapAction: true,
          ),
        );
        await tester.enterText(find.byType(TextField), 'New Name');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pump(const Duration(milliseconds: 100));
        expect(
          tester.getSemantics(
            find.bySemanticsLabel(AppStrings.editProfileSaving),
          ),
          matchesSemantics(
            label: AppStrings.editProfileSaving,
            isButton: true,
            hasEnabledState: true,
            isEnabled: false,
          ),
        );
        gate.complete();
        await tester.pumpAndSettle();
        handle.dispose();
      });

      testWidgets('el hero Edit es un botón habilitado', (
        WidgetTester tester,
      ) async {
        final SemanticsHandle handle = tester.ensureSemantics();
        await _pump(tester, shell, _Adapter());
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();
        final String editLabel = shell == MeloraShell.mobile
            ? AppStrings.accountEditPill
            : AppStrings.profileEditProfile;
        // En móvil el botón se fusiona con el nombre y el rol del hero, de ahí
        // el patrón en vez de la etiqueta exacta.
        expect(
          tester.getSemantics(find.bySemanticsLabel(RegExp('$editLabel\$'))),
          isSemantics(
            isButton: true,
            hasEnabledState: true,
            isEnabled: true,
            hasTapAction: true,
          ),
        );
        handle.dispose();
      });

      testWidgets('foto guardada y nombre no: el aviso lo dice', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(
          patch: (500, _problem(500, 'internal', 'x')),
          avatarBytes: _png,
        );
        final ProviderContainer container = await _pump(
          tester,
          shell,
          adapter,
          picked: _png,
        );
        await tester.tap(find.text(AppStrings.editProfileChangePhoto));
        await tester.pumpAndSettle();
        await tester.enterText(find.byType(TextField), 'New Name');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();

        expect(_user(container).avatarVersion, 'v2');
        expect(
          find.text(AppStrings.editProfilePhotoSavedNameNot),
          findsOneWidget,
        );
        expect(find.text(AppStrings.editProfileFailed), findsNothing);
      });

      testWidgets('sólo el nombre falla: el aviso sigue siendo «Not saved»', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(
          patch: (500, _problem(500, 'internal', 'x')),
        );
        await _pump(tester, shell, adapter);
        await tester.enterText(find.byType(TextField), 'New Name');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.editProfileFailed), findsOneWidget);
      });

      testWidgets('cancelar el selector no deja nada preparado', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter();
        await _pump(tester, shell, adapter);
        await tester.tap(find.text(AppStrings.editProfileChangePhoto));
        await tester.pumpAndSettle();
        expect(adapter.requests, isEmpty);
        expect(find.text(AppStrings.editProfileRemovePhoto), findsNothing);
        // Sin cambios, Save cierra sin peticiones.
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();
        expect(adapter.requests, isEmpty);
        expect(find.text(AppStrings.editProfileSave), findsNothing);
      });
    });
  }
}
