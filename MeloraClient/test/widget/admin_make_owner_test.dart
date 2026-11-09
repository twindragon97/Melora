// M24a-6 C1: POST /admin/users/{id}/owner-transfer y su confirmación (08 /
// D08). Los cuerpos de error son problem+json con `code`, como los emite el
// servidor. El cableado en la ficha se prueba en `admin_user_detail_test.dart`.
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
import 'package:melora_client/features/admin/admin_make_owner.dart';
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

Future<TransferOwnershipResult> _transfer(_Adapter adapter) =>
    AdminUsersRepository(Dio()..httpClientAdapter = adapter).transferOwnership(
      baseUrl: 'http://melora.test/',
      userId: 'u-marta',
      currentPassword: ' s3cret ',
    );

typedef _OnConfirm =
    Future<MakeOwnerFailure?> Function(BuildContext context, String password);

/// Abre la hoja o el diálogo real desde un botón, para que haya una ruta que
/// el botón «atrás» pueda intentar cerrar.
Future<void> _open(
  WidgetTester tester, {
  required MeloraShell shell,
  required _OnConfirm onConfirm,
  void Function(Future<void> closed)? onShown,
}) async {
  tester.view.physicalSize = const Size(1400, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [meloraShellProvider.overrideWithValue(shell)],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: Builder(
          builder: (BuildContext context) => TextButton(
            onPressed: () {
              final Future<void> closed = showMakeOwnerConfirm(
                context,
                name: 'marta',
                isDesktop: shell == MeloraShell.desktop,
                onConfirm: onConfirm,
              );
              onShown?.call(closed);
            },
            child: const Text('open'),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
}

const Key _confirmKey = ValueKey<String>('make-owner-confirm');
const Key _cancelKey = ValueKey<String>('make-owner-cancel');
const Key _passwordKey = ValueKey<String>('make-owner-password');
const Key _passwordErrorKey = ValueKey<String>('make-owner-password-error');
const Key _bannerKey = ValueKey<String>('make-owner-error');

GestureDetector _tapTarget(WidgetTester tester, Key key) =>
    tester.widget<GestureDetector>(
      find.descendant(
        of: find.byKey(key),
        matching: find.byType(GestureDetector),
      ),
    );

void main() {
  group('transferOwnership', () {
    test('204 es traspaso: POST con la contraseña tal cual', () async {
      final _Adapter adapter = _Adapter(204);
      expect(await _transfer(adapter), isA<TransferOwnershipDone>());
      final RequestOptions call = adapter.calls.single;
      expect(call.method, 'POST');
      expect(call.uri.path, '/api/v1/admin/users/u-marta/owner-transfer');
      expect(call.data, <String, String>{'current_password': ' s3cret '});
    });

    test('403 distingue contraseña errónea de cualquier otro motivo', () async {
      expect(
        await _transfer(_Adapter(403, 'auth.invalid_current_password')),
        isA<TransferOwnershipWrongPassword>(),
      );
      final TransferOwnershipResult denied = await _transfer(
        _Adapter(403, 'auth.permission_denied'),
      );
      expect(
        (denied as TransferOwnershipDenied).code,
        'auth.permission_denied',
      );
    });

    test('404, 409 con su código, 503 y el resto', () async {
      expect(
        await _transfer(_Adapter(404, 'users.not_found')),
        isA<TransferOwnershipNotFound>(),
      );
      final TransferOwnershipResult conflict = await _transfer(
        _Adapter(409, 'users.target_not_active_admin'),
      );
      expect(
        (conflict as TransferOwnershipConflict).code,
        'users.target_not_active_admin',
      );
      expect(
        await _transfer(_Adapter(503, 'journal.unavailable')),
        isA<TransferOwnershipUnavailable>(),
      );
      expect(
        await _transfer(_Adapter(429, 'rate_limited')),
        isA<TransferOwnershipRateLimited>(),
      );
      expect(
        await _transfer(_Adapter(500, 'x')),
        isA<TransferOwnershipFailure>(),
      );
    });
  });

  group('MakeOwnerView', () {
    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets('muestra los textos del diseño ($shell)', (tester) async {
        await _open(tester, shell: shell, onConfirm: (_, _) async => null);
        expect(find.text('Make marta the owner?'), findsOneWidget);
        expect(
          find.text(
            'marta becomes the only Owner. You will become an Admin and lose '
            'the ability to change other admins or transfer ownership.',
          ),
          findsOneWidget,
        );
        expect(find.text('Your password'), findsOneWidget);
        expect(find.text('Make owner'), findsOneWidget);
        expect(find.text('Cancel'), findsOneWidget);
      });
    }

    testWidgets('móvil: Make owner encima de Cancel, apilados', (tester) async {
      await _open(
        tester,
        shell: MeloraShell.mobile,
        onConfirm: (_, _) async => null,
      );
      final Offset confirm = tester.getTopLeft(find.byKey(_confirmKey));
      final Offset cancel = tester.getTopLeft(find.byKey(_cancelKey));
      expect(confirm.dy, lessThan(cancel.dy));
      expect(confirm.dx, cancel.dx);
    });

    testWidgets('escritorio: Cancel a la izquierda y Make owner a la derecha', (
      tester,
    ) async {
      await _open(
        tester,
        shell: MeloraShell.desktop,
        onConfirm: (_, _) async => null,
      );
      final Offset confirm = tester.getTopLeft(find.byKey(_confirmKey));
      final Offset cancel = tester.getTopLeft(find.byKey(_cancelKey));
      expect(cancel.dx, lessThan(confirm.dx));
      expect(cancel.dy, confirm.dy);
    });

    testWidgets('sin contraseña no llama a confirmar y lo dice en el campo', (
      tester,
    ) async {
      int confirmed = 0;
      await _open(
        tester,
        shell: MeloraShell.mobile,
        onConfirm: (_, _) async {
          confirmed++;
          return null;
        },
      );
      await tester.tap(find.byKey(_confirmKey));
      await tester.pump();
      expect(confirmed, 0);
      expect(find.text(AppStrings.makeOwnerEmptyPassword), findsOneWidget);
    });

    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets(
        'contraseña errónea: error en el campo, hoja abierta y se reintenta '
        '($shell)',
        (tester) async {
          final List<String> passwords = <String>[];
          await _open(
            tester,
            shell: shell,
            onConfirm: (_, String password) async {
              passwords.add(password);
              return passwords.length == 1
                  ? const MakeOwnerFailure.password(
                      AppStrings.makeOwnerWrongPassword,
                    )
                  : null;
            },
          );
          await tester.enterText(find.byKey(_passwordKey), 'wrong');
          await tester.tap(find.byKey(_confirmKey));
          await tester.pumpAndSettle();

          expect(find.byKey(_passwordErrorKey), findsOneWidget);
          expect(find.text(AppStrings.makeOwnerWrongPassword), findsOneWidget);
          expect(find.byKey(_bannerKey), findsNothing);
          expect(find.text('Make marta the owner?'), findsOneWidget);
          expect(_tapTarget(tester, _cancelKey).onTap, isNotNull);
          // Lo escrito se conserva para corregirlo.
          expect(
            tester.widget<TextField>(find.byKey(_passwordKey)).controller!.text,
            'wrong',
          );

          // Escribir quita el error; reintentar con otra contraseña cierra.
          await tester.enterText(find.byKey(_passwordKey), 'right');
          await tester.pump();
          expect(find.byKey(_passwordErrorKey), findsNothing);
          await tester.tap(find.byKey(_confirmKey));
          await tester.pumpAndSettle();
          expect(passwords, <String>['wrong', 'right']);
          expect(find.text('Make marta the owner?'), findsNothing);
        },
      );
    }

    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets(
        'en curso: «Transferring…», Cancel muerto, atrás bloqueado ($shell)',
        (tester) async {
          final Completer<MakeOwnerFailure?> pending =
              Completer<MakeOwnerFailure?>();
          int confirmed = 0;
          bool isClosed = false;
          await _open(
            tester,
            shell: shell,
            onShown: (Future<void> closed) =>
                closed.then((_) => isClosed = true),
            onConfirm: (_, _) {
              confirmed++;
              return pending.future;
            },
          );
          await tester.enterText(find.byKey(_passwordKey), 'pw');
          await tester.tap(find.byKey(_confirmKey));
          await tester.pump(const Duration(milliseconds: 100));

          expect(find.text(AppStrings.makeOwnerTransferring), findsOneWidget);
          expect(find.byType(CircularProgressIndicator), findsOneWidget);
          expect(_tapTarget(tester, _cancelKey).onTap, isNull);

          // El botón «atrás» de Android no abandona el traspaso en vuelo.
          await tester.binding.handlePopRoute();
          // Más que la animación de salida: si la ruta se hubiera ido, ya no
          // estaría.
          await tester.pump(const Duration(seconds: 1));
          expect(find.text('Make marta the owner?'), findsOneWidget);
          expect(isClosed, isFalse);

          await tester.tap(find.byKey(_confirmKey));
          await tester.pump();
          expect(confirmed, 1);

          // Un fallo posterior solo puede mostrarse si la hoja sigue montada.
          pending.complete(const MakeOwnerFailure.banner('x'));
          await tester.pumpAndSettle();
          expect(find.byKey(_bannerKey), findsOneWidget);
          expect(find.text('x'), findsOneWidget);
          expect(isClosed, isFalse);
        },
      );

      testWidgets(
        'control positivo: sin traspaso en curso, atrás cierra ($shell)',
        (tester) async {
          bool isClosed = false;
          await _open(
            tester,
            shell: shell,
            onShown: (Future<void> closed) =>
                closed.then((_) => isClosed = true),
            onConfirm: (_, _) => Completer<MakeOwnerFailure?>().future,
          );
          expect(find.text('Make marta the owner?'), findsOneWidget);

          await tester.binding.handlePopRoute();
          await tester.pumpAndSettle();
          expect(find.text('Make marta the owner?'), findsNothing);
          expect(isClosed, isTrue);
        },
      );
    }

    testWidgets('con reduceMotion no hay indicador animado', (tester) async {
      tester.platformDispatcher.accessibilityFeaturesTestValue =
          const FakeAccessibilityFeatures(reduceMotion: true);
      addTearDown(
        tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
      );
      await _open(
        tester,
        shell: MeloraShell.mobile,
        onConfirm: (_, _) => Completer<MakeOwnerFailure?>().future,
      );
      await tester.enterText(find.byKey(_passwordKey), 'pw');
      await tester.tap(find.byKey(_confirmKey));
      await tester.pump();
      expect(find.text(AppStrings.makeOwnerTransferring), findsOneWidget);
      expect(find.byType(CircularProgressIndicator), findsNothing);
    });

    for (final (String, String) failure in <(String, String)>[
      ('409', AppStrings.makeOwnerNotActiveAdmin),
      ('503', AppStrings.makeOwnerUnavailable),
    ]) {
      testWidgets('${failure.$1}: el mensaje queda en la hoja', (tester) async {
        await _open(
          tester,
          shell: MeloraShell.desktop,
          onConfirm: (_, _) async => MakeOwnerFailure.banner(failure.$2),
        );
        await tester.enterText(find.byKey(_passwordKey), 'pw');
        await tester.tap(find.byKey(_confirmKey));
        await tester.pump();
        await tester.pump();
        expect(find.text(failure.$2), findsOneWidget);
        expect(find.byKey(_bannerKey), findsOneWidget);
        await tester.pump(const Duration(seconds: 10));
        expect(find.text(failure.$2), findsOneWidget);
        expect(find.text('Make marta the owner?'), findsOneWidget);
      });
    }

    testWidgets('un onConfirm que lanza no deja la hoja bloqueada', (
      tester,
    ) async {
      await _open(
        tester,
        shell: MeloraShell.mobile,
        onConfirm: (_, _) async => throw StateError('boom'),
      );
      await tester.enterText(find.byKey(_passwordKey), 'pw');
      await tester.tap(find.byKey(_confirmKey));
      await tester.pump();
      await tester.pump();
      expect(tester.takeException(), isA<StateError>());
      expect(find.text(AppStrings.makeOwnerFailed), findsOneWidget);
      expect(_tapTarget(tester, _cancelKey).onTap, isNotNull);
    });
  });
}
