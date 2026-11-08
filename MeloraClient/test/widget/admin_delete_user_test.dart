// M24a-5 C1a: DELETE /admin/users/{id} y su confirmación (07 / D07). Los
// cuerpos de error son problem+json con `code`, como los emite el servidor.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_users_repository.dart';
import 'package:melora_client/features/admin/admin_delete_user.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _Adapter implements HttpClientAdapter {
  _Adapter(this.status, [this.code]);

  final int status;
  final String? code;
  final List<RequestOptions> calls = <RequestOptions>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    calls.add(options);
    if (status == 204) {
      return ResponseBody.fromString('', 204);
    }
    return ResponseBody.fromString(
      jsonEncode(<String, Object?>{'code': code, 'title': code}),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/problem+json'],
      },
    );
  }
}

Future<DeleteUserResult> _delete(_Adapter adapter) => AdminUsersRepository(
  Dio()..httpClientAdapter = adapter,
).deleteUser(baseUrl: 'http://melora.test/', userId: 'u-luis');

Future<void> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required Future<String?> Function(BuildContext) onConfirm,
  required VoidCallback onCancel,
}) {
  return tester.pumpWidget(
    ProviderScope(
      overrides: [meloraShellProvider.overrideWithValue(shell)],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: Scaffold(
          body: SingleChildScrollView(
            child: DeleteUserConfirmView(
              name: 'luis',
              onConfirm: onConfirm,
              onCancel: onCancel,
            ),
          ),
        ),
      ),
    ),
  );
}

const Key _confirmKey = ValueKey<String>('delete-user-confirm');
const Key _cancelKey = ValueKey<String>('delete-user-cancel');

void main() {
  group('deleteUser', () {
    test('204 es borrado y llama a DELETE en la ruta del usuario', () async {
      final _Adapter adapter = _Adapter(204);
      expect(await _delete(adapter), isA<DeleteUserDone>());
      expect(adapter.calls.single.method, 'DELETE');
      expect(adapter.calls.single.uri.path, '/api/v1/admin/users/u-luis');
      expect(adapter.calls.single.data, isNull);
    });

    test(
      'distingue reauth, denegado con motivo, no encontrado y último Owner',
      () async {
        expect(
          await _delete(_Adapter(403, 'auth.reauth_required')),
          isA<DeleteUserReauthRequired>(),
        );
        final DeleteUserResult denied = await _delete(
          _Adapter(403, 'users.target_is_peer_admin'),
        );
        expect((denied as DeleteUserDenied).code, 'users.target_is_peer_admin');
        expect(
          ((await _delete(_Adapter(403, 'auth.permission_denied')))
                  as DeleteUserDenied)
              .code,
          'auth.permission_denied',
        );
        expect(
          await _delete(_Adapter(404, 'users.not_found')),
          isA<DeleteUserNotFound>(),
        );
        expect(
          await _delete(_Adapter(409, 'users.last_owner')),
          isA<DeleteUserLastOwner>(),
        );
      },
    );

    test('503 es no disponible; otro 409 o un 500 son fallo', () async {
      expect(
        await _delete(_Adapter(503, 'journal.unavailable')),
        isA<DeleteUserUnavailable>(),
      );
      expect(
        await _delete(_Adapter(503, 'unavailable')),
        isA<DeleteUserUnavailable>(),
      );
      expect(
        await _delete(_Adapter(409, 'users.other')),
        isA<DeleteUserFailure>(),
      );
      expect(await _delete(_Adapter(500, 'x')), isA<DeleteUserFailure>());
    });
  });

  group('DeleteUserConfirmView', () {
    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets('muestra los textos del diseño ($shell)', (tester) async {
        await _pump(
          tester,
          shell: shell,
          onConfirm: (_) async => null,
          onCancel: () {},
        );
        expect(find.text('Delete luis?'), findsOneWidget);
        expect(find.text('WILL BE DELETED'), findsOneWidget);
        expect(find.text('WILL BE KEPT'), findsOneWidget);
        expect(find.text(AppStrings.deleteUserDeletedLibrary), findsOneWidget);
        expect(find.text('All playlists created by luis'), findsOneWidget);
        expect(find.text(AppStrings.deleteUserDeletedHistory), findsOneWidget);
        expect(find.text(AppStrings.deleteUserKeptAudio), findsOneWidget);
        expect(find.text(AppStrings.deleteUserKeptAudit), findsOneWidget);
        expect(find.text('This cannot be undone.'), findsOneWidget);
        expect(find.text('Delete luis'), findsOneWidget);
        expect(find.text('Cancel'), findsOneWidget);
      });
    }

    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets('etiqueta «Will be deleted» #FF8FA0 y 12/16 px hasta su '
          'lista ($shell)', (tester) async {
        await _pump(
          tester,
          shell: shell,
          onConfirm: (_) async => null,
          onCancel: () {},
        );
        final Text label = tester.widget<Text>(find.text('WILL BE DELETED'));
        expect(label.style?.color, const Color(0xFFFF8FA0));
        final double gap =
            tester
                .getTopLeft(find.text(AppStrings.deleteUserDeletedLibrary))
                .dy -
            tester.getBottomLeft(find.text('WILL BE DELETED')).dy;
        expect(gap, shell == MeloraShell.desktop ? 16 : 12);
      });
    }

    testWidgets('diálogo de escritorio: borde .09 y sombra del .modal', (
      tester,
    ) async {
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            meloraShellProvider.overrideWithValue(MeloraShell.desktop),
          ],
          child: MaterialApp(
            theme: MeloraTheme.desktop(),
            home: Builder(
              builder: (BuildContext context) => TextButton(
                onPressed: () => showDeleteUserConfirm(
                  context,
                  name: 'luis',
                  isDesktop: true,
                  onConfirm: (_) async => null,
                ),
                child: const Text('open'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      final Iterable<BoxDecoration> modals = tester
          .widgetList<Container>(find.byType(Container))
          .map((Container c) => c.decoration)
          .whereType<BoxDecoration>()
          .where((BoxDecoration d) => d.boxShadow != null);
      final BoxDecoration modal = modals.single;
      expect((modal.border! as Border).top.color, const Color(0x17FFFFFF));
      expect(modal.boxShadow!.single.offset, const Offset(0, 40));
      expect(modal.boxShadow!.single.blurRadius, 80);
      expect(modal.boxShadow!.single.spreadRadius, -30);
    });

    testWidgets('móvil: Delete encima de Cancel, apilados', (tester) async {
      await _pump(
        tester,
        shell: MeloraShell.mobile,
        onConfirm: (_) async => null,
        onCancel: () {},
      );
      final Offset delete = tester.getTopLeft(find.byKey(_confirmKey));
      final Offset cancel = tester.getTopLeft(find.byKey(_cancelKey));
      expect(delete.dy, lessThan(cancel.dy));
      expect(delete.dx, cancel.dx);
    });

    testWidgets('escritorio: Cancel a la izquierda y Delete a la derecha', (
      tester,
    ) async {
      await _pump(
        tester,
        shell: MeloraShell.desktop,
        onConfirm: (_) async => null,
        onCancel: () {},
      );
      final Offset delete = tester.getTopLeft(find.byKey(_confirmKey));
      final Offset cancel = tester.getTopLeft(find.byKey(_cancelKey));
      expect(cancel.dx, lessThan(delete.dx));
      expect(cancel.dy, delete.dy);
    });

    testWidgets('Cancel cierra sin llamar a confirmar', (tester) async {
      int confirmed = 0;
      int cancelled = 0;
      await _pump(
        tester,
        shell: MeloraShell.mobile,
        onConfirm: (_) async {
          confirmed++;
          return null;
        },
        onCancel: () => cancelled++,
      );
      await tester.tap(find.byKey(_cancelKey));
      await tester.pump();
      expect(cancelled, 1);
      expect(confirmed, 0);
    });

    testWidgets('en espera: progreso, ambos botones muertos, un solo intento', (
      tester,
    ) async {
      final Completer<String?> pending = Completer<String?>();
      int confirmed = 0;
      int cancelled = 0;
      await _pump(
        tester,
        shell: MeloraShell.mobile,
        onConfirm: (_) {
          confirmed++;
          return pending.future;
        },
        onCancel: () => cancelled++,
      );
      await tester.tap(find.byKey(_confirmKey));
      await tester.pump();
      expect(find.text(AppStrings.deleteUserDeleting), findsOneWidget);
      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      await tester.tap(find.byKey(_confirmKey));
      await tester.tap(find.byKey(_cancelKey));
      await tester.pump();
      expect(confirmed, 1);
      expect(cancelled, 0);
    });

    testWidgets('con reduceMotion no hay indicador animado', (tester) async {
      tester.platformDispatcher.accessibilityFeaturesTestValue =
          const FakeAccessibilityFeatures(reduceMotion: true);
      addTearDown(
        tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
      );
      await _pump(
        tester,
        shell: MeloraShell.mobile,
        onConfirm: (_) => Completer<String?>().future,
        onCancel: () {},
      );
      await tester.tap(find.byKey(_confirmKey));
      await tester.pump();
      expect(find.text(AppStrings.deleteUserDeleting), findsOneWidget);
      expect(find.byType(CircularProgressIndicator), findsNothing);
    });

    testWidgets('un onConfirm que lanza no deja la hoja bloqueada', (
      tester,
    ) async {
      await _pump(
        tester,
        shell: MeloraShell.mobile,
        onConfirm: (_) async => throw StateError('boom'),
        onCancel: () {},
      );
      await tester.tap(find.byKey(_confirmKey));
      await tester.pump();
      await tester.pump();
      // La excepción no se traga: se informó con la biblioteca de la hoja.
      expect(tester.takeException(), isA<StateError>());
      expect(find.text(AppStrings.deleteUserFailed), findsOneWidget);
      expect(find.text('Delete luis'), findsOneWidget);
      expect(find.text(AppStrings.deleteUserDeleting), findsNothing);
      final GestureDetector cancel = tester.widget<GestureDetector>(
        find.descendant(
          of: find.byKey(_cancelKey),
          matching: find.byType(GestureDetector),
        ),
      );
      expect(cancel.onTap, isNotNull);
    });

    testWidgets('un error queda en la hoja y se puede reintentar', (
      tester,
    ) async {
      int confirmed = 0;
      await _pump(
        tester,
        shell: MeloraShell.desktop,
        onConfirm: (_) async {
          confirmed++;
          return confirmed == 1 ? AppStrings.deleteUserFailed : null;
        },
        onCancel: () {},
      );
      await tester.tap(find.byKey(_confirmKey));
      await tester.pump();
      await tester.pump();
      expect(find.text(AppStrings.deleteUserFailed), findsOneWidget);
      expect(find.text('Delete luis'), findsOneWidget);
      await tester.pump(const Duration(seconds: 10));
      expect(find.text(AppStrings.deleteUserFailed), findsOneWidget);
      await tester.tap(find.byKey(_confirmKey));
      await tester.pump();
      expect(confirmed, 2);
      expect(find.text(AppStrings.deleteUserFailed), findsNothing);
    });
  });
}
