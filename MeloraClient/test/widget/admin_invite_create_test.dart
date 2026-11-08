// M24a-3 C2: crear una invitación y ver el enlace una sola vez (marcos 02 / 02b
// y D02 / D02b / D02c). El `201` tiene la forma de `m24a-users.md` §4.3 y pasa
// por `fromJson` real.
library;

import 'dart:async';
import 'dart:convert';
import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_invitations_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_invite_create.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart'
    show RoundBackButton;
import 'package:melora_client/state/admin_users.dart'
    show adminInvitationsProvider;
import 'package:melora_client/state/link_sharer.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

const String _code = 'K7Q2-9XMP-4HR3-D7WN-8C2T-6VBQ-ZA';
const String _publicLink = 'https://music.melora.io/invite/$_code';
const String _localLink = 'http://10.0.2.2:8000/invite/$_code';

class _Server {
  int createStatus = 201;
  String? createCode;
  bool usesPublicUrl = true;
  Map<String, dynamic>? lastBody;
  int listRequests = 0;

  /// Si está puesta, el `POST` espera a que se complete: petición en vuelo.
  Completer<void>? createGate;

  Map<String, Object?> _created() => <String, Object?>{
    'id': 'i-new',
    'code': _code,
    'link': usesPublicUrl ? _publicLink : _localLink,
    'expires_at': DateTime.now()
        .toUtc()
        .add(const Duration(days: 7))
        .toIso8601String(),
    'role': (lastBody?['role'] as String?) ?? 'listener',
    'link_uses_public_url': usesPublicUrl,
  };

  ResponseBody _json(Object body, int status) => ResponseBody.fromString(
    jsonEncode(body),
    status,
    headers: <String, List<String>>{
      Headers.contentTypeHeader: <String>['application/json'],
    },
  );

  ResponseBody handle(RequestOptions o) {
    if (o.uri.path == '/api/v1/admin/users') {
      return _json(<String, Object?>{'users': <Object?>[]}, 200);
    }
    if (o.uri.path == '/api/v1/admin/invitations') {
      if (o.method == 'POST') {
        lastBody = o.data as Map<String, dynamic>;
        return createStatus == 201
            ? _json(_created(), 201)
            : _json(<String, Object?>{'code': createCode}, createStatus);
      }
      listRequests++;
      return _json(<String, Object?>{'invitations': <Object?>[]}, 200);
    }
    return ResponseBody.fromString('', 404);
  }
}

class _Adapter implements HttpClientAdapter {
  _Adapter(this.server);
  final _Server server;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    if (options.method == 'POST') {
      await server.createGate?.future;
    }
    return server.handle(options);
  }
}

class _Session extends SessionController {
  _Session(this.role, this.permissions);

  final Role role;
  final Set<Permission> permissions;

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
      id: 'u-joel',
      username: 'joel',
      displayName: 'Joel',
      email: 'joel@melora.test',
      role: role,
      permissions: permissions,
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: permissions,
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}
}

const Set<Permission> _manager = <Permission>{
  Permission.usersRead,
  Permission.invitationsManage,
};

class _Harness {
  _Harness(this.server, this.container);
  final _Server server;
  final ProviderContainer container;

  String? get toast => container.read(toastControllerProvider).message;
}

Future<_Harness> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  Role role = Role.owner,
  Set<Permission> permissions = _manager,
  _Server? server,
  LinkSharer? sharer,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2000)
      : const Size(1400, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Server fake = server ?? _Server();
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      linkSharerProvider.overrideWithValue(sharer ?? (_) async {}),
      sessionControllerProvider.overrideWith(() => _Session(role, permissions)),
      sessionDioProvider.overrideWithValue(
        Dio()..httpClientAdapter = _Adapter(fake),
      ),
    ],
  );
  addTearDown(container.dispose);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => const AdminScreen(section: 'users'),
      ),
      GoRoute(
        path: Routes.adminInviteNew,
        builder: (_, _) => const InviteUserScreen(),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        routerConfig: router,
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return _Harness(fake, container);
}

Finder _key(String name) => find.byKey(ValueKey<String>(name));

Future<void> _open(WidgetTester tester) async {
  await tester.ensureVisible(_key('invite-open'));
  await tester.tap(_key('invite-open'));
  await tester.pumpAndSettle();
}

Future<void> _create(WidgetTester tester) async {
  await tester.tap(_key('invite-create'));
  await tester.pumpAndSettle();
}

void main() {
  const List<MeloraShell> shells = <MeloraShell>[
    MeloraShell.mobile,
    MeloraShell.desktop,
  ];

  test('CreatedInvitation.fromJson lee la forma del 201', () {
    final CreatedInvitation invitation = CreatedInvitation.fromJson(
      jsonDecode(jsonEncode(_Server()._created())) as Map<String, dynamic>,
    );
    expect(invitation.code, _code);
    expect(invitation.role, Role.listener);
    expect(invitation.linkUsesPublicUrl, isTrue);
    expect(invitation.toString(), isNot(contains(_code)));
  });

  for (final MeloraShell shell in shells) {
    group(shell.name, () {
      testWidgets('el botón no aparece sin invitations.manage', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          permissions: const <Permission>{Permission.usersRead},
        );
        expect(_key('invite-open'), findsNothing);
      });

      testWidgets('el botón aparece con invitations.manage', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell);
        expect(_key('invite-open'), findsOneWidget);
        expect(find.text(AppStrings.inviteCreateButton), findsOneWidget);
      });

      testWidgets('«Admin» no se ofrece a un Admin', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, role: Role.admin);
        await _open(tester);
        expect(_key('invite-role-user'), findsOneWidget);
        expect(_key('invite-role-admin'), findsNothing);
        expect(find.text(AppStrings.inviteRoleAdmin), findsNothing);
      });

      testWidgets('«Admin» sí se ofrece a un Owner y cambia la pista', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell);
        await _open(tester);
        expect(find.text(AppStrings.inviteRoleUserHint), findsOneWidget);
        await tester.tap(_key('invite-role-admin'));
        await tester.pump();
        expect(find.text(AppStrings.inviteRoleAdminHint), findsOneWidget);
        expect(find.text(AppStrings.inviteRoleUserHint), findsNothing);
      });

      testWidgets('el cuerpo lleva rol, días y client_base_url', (
        WidgetTester tester,
      ) async {
        final _Harness h = await _pump(tester, shell);
        await _open(tester);
        await tester.tap(_key('invite-role-admin'));
        await tester.tap(_key('invite-expiry-30'));
        await tester.pump();
        await _create(tester);
        expect(h.server.lastBody, <String, Object?>{
          'role': 'admin',
          'expires_in_days': 30,
          'client_base_url': 'http://melora.test',
        });
      });

      testWidgets('por defecto: User y 7 días', (WidgetTester tester) async {
        final _Harness h = await _pump(tester, shell);
        await _open(tester);
        await _create(tester);
        expect(h.server.lastBody?['role'], 'listener');
        expect(h.server.lastBody?['expires_in_days'], 7);
      });

      testWidgets('con URL pública: aviso de revocar, sin dirección local', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell);
        await _open(tester);
        await _create(tester);
        expect(find.text(AppStrings.inviteShownOnce), findsOneWidget);
        expect(find.text(_publicLink), findsOneWidget);
        expect(find.text(AppStrings.inviteRevokeHint), findsOneWidget);
        expect(
          find.textContaining('Link uses this server address'),
          findsNothing,
        );
        expect(find.text(AppStrings.inviteExpiresSingleUse(7)), findsOneWidget);
      });

      testWidgets('sin URL pública: enseña host:puerto del enlace', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, server: _Server()..usesPublicUrl = false);
        await _open(tester);
        await _create(tester);
        expect(find.text(_localLink), findsOneWidget);
        expect(
          find.text('Link uses this server address: 10.0.2.2:8000'),
          findsOneWidget,
        );
        expect(find.text(AppStrings.inviteRevokeHint), findsNothing);
      });

      testWidgets('copiar pone el enlace en el portapapeles y avisa', (
        WidgetTester tester,
      ) async {
        String? clipboard;
        tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          SystemChannels.platform,
          (MethodCall call) async {
            if (call.method == 'Clipboard.setData') {
              clipboard =
                  (call.arguments as Map<Object?, Object?>)['text'] as String?;
            }
            return null;
          },
        );
        addTearDown(
          () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
            SystemChannels.platform,
            null,
          ),
        );
        final _Harness h = await _pump(tester, shell);
        await _open(tester);
        await _create(tester);
        expect(h.toast, isNull);
        await tester.tap(_key('invite-copy-link'));
        await tester.pumpAndSettle();
        expect(clipboard, _publicLink);
        expect(h.toast, AppStrings.inviteLinkCopied);
      });

      testWidgets('cada error tiene su texto y ninguno parece éxito', (
        WidgetTester tester,
      ) async {
        final _Server server = _Server();
        await _pump(tester, shell, server: server);
        await _open(tester);
        final List<(int, String?, String)> cases = <(int, String?, String)>[
          (400, 'invitations.base_url_invalid', AppStrings.inviteErrorBaseUrl),
          (
            403,
            'invitations.role_not_offerable',
            AppStrings.inviteErrorRoleNotOfferable,
          ),
          (503, 'journal.unavailable', AppStrings.inviteErrorUnavailable),
          (500, null, AppStrings.inviteErrorFailed),
        ];
        for (final (int status, String? code, String text) in cases) {
          server
            ..createStatus = status
            ..createCode = code;
          await _create(tester);
          expect(find.text(text), findsOneWidget, reason: '$status $code');
          expect(find.text(AppStrings.inviteShownOnce), findsNothing);
          expect(find.text(_publicLink), findsNothing);
          // El error se queda y el formulario sigue ahí para reintentar.
          expect(_key('invite-create'), findsOneWidget);
        }
      });

      testWidgets('tras crear se vuelve a pedir la lista', (
        WidgetTester tester,
      ) async {
        final _Harness h = await _pump(tester, shell);
        final int before = h.server.listRequests;
        await _open(tester);
        await _create(tester);
        await tester.tap(_key('invite-done'));
        await tester.pumpAndSettle();
        expect(h.server.listRequests, greaterThan(before));
      });

      testWidgets('el resultado no se puede volver a abrir', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell);
        await _open(tester);
        await _create(tester);
        expect(find.text(_publicLink), findsOneWidget);
        await tester.tap(_key('invite-done'));
        await tester.pumpAndSettle();
        expect(find.text(_publicLink), findsNothing);
        await _open(tester);
        expect(find.text(_publicLink), findsNothing);
        expect(find.text(_code), findsNothing);
        expect(_key('invite-create'), findsOneWidget);
      });
    });
  }

  group('Share (ADR-0041)', () {
    testWidgets('móvil: Share comparte exactamente el enlace', (
      WidgetTester tester,
    ) async {
      final List<String> shared = <String>[];
      await _pump(
        tester,
        MeloraShell.mobile,
        sharer: (t) async => shared.add(t),
      );
      await _open(tester);
      await _create(tester);
      await tester.tap(_key('invite-share'));
      await tester.pumpAndSettle();
      expect(shared, <String>[_publicLink]);
      expect(find.text(AppStrings.inviteShareFailed), findsNothing);
    });

    testWidgets('móvil: terminar sin excepción no muestra error', (
      WidgetTester tester,
    ) async {
      int calls = 0;
      // La costura no mira `status`: si termina sin lanzar, no hay error.
      await _pump(tester, MeloraShell.mobile, sharer: (_) async => calls++);
      await _open(tester);
      await _create(tester);
      await tester.tap(_key('invite-share'));
      await tester.pumpAndSettle();
      expect(calls, 1);
      expect(find.text(AppStrings.inviteShareFailed), findsNothing);
      expect(find.text(_publicLink), findsOneWidget);
    });

    testWidgets('móvil: si compartir lanza, error visible y el enlace sigue', (
      WidgetTester tester,
    ) async {
      await _pump(
        tester,
        MeloraShell.mobile,
        sharer: (_) async => throw StateError('sin hoja'),
      );
      await _open(tester);
      await _create(tester);
      await tester.tap(_key('invite-share'));
      await tester.pumpAndSettle();
      expect(find.text(AppStrings.inviteShareFailed), findsOneWidget);
      expect(find.text(_publicLink), findsOneWidget);
    });

    testWidgets('móvil: pulsar Share con la hoja en curso no abre otra', (
      WidgetTester tester,
    ) async {
      int calls = 0;
      final Completer<void> sheet = Completer<void>();
      await _pump(
        tester,
        MeloraShell.mobile,
        sharer: (_) {
          calls++;
          return sheet.future;
        },
      );
      await _open(tester);
      await _create(tester);
      await tester.tap(_key('invite-share'));
      await tester.pump();
      await tester.tap(_key('invite-share'));
      await tester.pump();
      expect(calls, 1);

      sheet.complete();
      await tester.pumpAndSettle();
      await tester.tap(_key('invite-share'));
      await tester.pumpAndSettle();
      expect(calls, 2);
    });

    testWidgets('escritorio: no hay botón Share', (WidgetTester tester) async {
      await _pump(tester, MeloraShell.desktop);
      await _open(tester);
      await _create(tester);
      expect(_key('invite-share'), findsNothing);
      expect(find.text(AppStrings.inviteShare), findsNothing);
    });

    testWidgets('móvil: Copy y Share van en la misma fila y al mismo ancho', (
      WidgetTester tester,
    ) async {
      await _pump(tester, MeloraShell.mobile);
      await _open(tester);
      await _create(tester);
      final Rect copy = tester.getRect(_key('invite-copy-link'));
      final Rect share = tester.getRect(_key('invite-share'));
      expect(share.top, copy.top);
      expect((share.width - copy.width).abs(), lessThan(1));
      expect(share.left, greaterThan(copy.right));
    });

    testWidgets('móvil: orden vertical del marco 02b', (
      WidgetTester tester,
    ) async {
      await _pump(tester, MeloraShell.mobile);
      await _open(tester);
      await _create(tester);
      final double link = tester.getTopLeft(_key('invite-link')).dy;
      final double row = tester.getTopLeft(_key('invite-copy-link')).dy;
      final double card = tester
          .getTopLeft(find.text(AppStrings.inviteExpiresSingleUse(7)))
          .dy;
      final double hint = tester
          .getTopLeft(find.text(AppStrings.inviteRevokeHint))
          .dy;
      final double done = tester.getTopLeft(_key('invite-done')).dy;
      expect(link, lessThan(row));
      expect(row, lessThan(card));
      expect(card, lessThan(hint));
      expect(hint, lessThan(done));
    });

    testWidgets('móvil: el error de Share queda bajo la fila y Copy lo quita', (
      WidgetTester tester,
    ) async {
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
        SystemChannels.platform,
        (MethodCall call) async => null,
      );
      addTearDown(
        () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          SystemChannels.platform,
          null,
        ),
      );
      await _pump(
        tester,
        MeloraShell.mobile,
        sharer: (_) async => throw StateError('sin hoja'),
      );
      await _open(tester);
      await _create(tester);
      await tester.tap(_key('invite-share'));
      await tester.pumpAndSettle();
      final double banner = tester
          .getTopLeft(find.text(AppStrings.inviteShareFailed))
          .dy;
      expect(banner, greaterThan(tester.getRect(_key('invite-share')).bottom));
      expect(
        banner,
        lessThan(tester.getTopLeft(find.text(AppStrings.inviteRevokeHint)).dy),
      );

      await tester.tap(_key('invite-copy-link'));
      await tester.pumpAndSettle();
      expect(find.text(AppStrings.inviteShareFailed), findsNothing);
    });
  });

  testWidgets('móvil: la flecha no cierra con la petición en vuelo (M1)', (
    WidgetTester tester,
  ) async {
    final _Server server = _Server()..createGate = Completer<void>();
    final _Harness h = await _pump(tester, MeloraShell.mobile, server: server);
    // La pantalla de debajo está fuera de vista y Riverpod pausa sus escuchas;
    // un oyente propio hace observable la invalidación.
    final ProviderSubscription<Object?> keepAlive = h.container.listen(
      adminInvitationsProvider,
      (_, _) {},
    );
    addTearDown(keepAlive.close);
    await tester.pumpAndSettle();
    final int before = server.listRequests;
    await _open(tester);
    await tester.tap(_key('invite-create'));
    await tester.pump();

    await tester.tap(find.byType(RoundBackButton));
    await tester.pumpAndSettle();
    expect(find.byType(InviteUserScreen), findsOneWidget);

    server.createGate!.complete();
    await tester.pumpAndSettle();
    expect(find.byType(InviteUserScreen), findsOneWidget);
    expect(find.text(_code), findsNothing);
    expect(find.text(_publicLink), findsOneWidget);
    expect(find.text(AppStrings.inviteShownOnce), findsOneWidget);
    // La lista se pide de nuevo aunque el Admin siga en la pantalla.
    expect(server.listRequests, greaterThan(before));
    expect(h.toast, isNull);

    // Con el resultado en pantalla la flecha vuelve a cerrar.
    await tester.tap(find.byType(RoundBackButton));
    await tester.pumpAndSettle();
    expect(find.byType(InviteUserScreen), findsNothing);
  });

  testWidgets('escritorio: fila «Code» con «Copy code»', (
    WidgetTester tester,
  ) async {
    String? clipboard;
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
      SystemChannels.platform,
      (MethodCall call) async {
        if (call.method == 'Clipboard.setData') {
          clipboard =
              (call.arguments as Map<Object?, Object?>)['text'] as String?;
        }
        return null;
      },
    );
    addTearDown(
      () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
        SystemChannels.platform,
        null,
      ),
    );
    final _Harness h = await _pump(tester, MeloraShell.desktop);
    await _open(tester);
    await _create(tester);
    expect(find.text(_code), findsOneWidget);
    await tester.tap(_key('invite-copy-code'));
    await tester.pumpAndSettle();
    expect(clipboard, _code);
    expect(h.toast, AppStrings.inviteCodeCopied);
  });
}
