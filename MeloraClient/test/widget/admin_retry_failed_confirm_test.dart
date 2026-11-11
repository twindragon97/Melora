import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/features/admin/admin_retry_failed_confirm.dart';

const String _permanentLine =
    "2 more failed for good (for example, the track isn't available) and "
    "won't be retried.";

Future<void> _open(
  WidgetTester tester, {
  required bool isDesktop,
  required int permanent,
  required Future<void> Function() onConfirm,
  required List<bool> results,
}) async {
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 900)
      : const Size(390, 844);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      home: Builder(
        builder: (BuildContext context) => Scaffold(
          body: TextButton(
            onPressed: () async {
              results.add(
                await showRetryFailedConfirm(
                  context,
                  isDesktop: isDesktop,
                  retryableCount: 7,
                  permanentCount: permanent,
                  onConfirm: onConfirm,
                ),
              );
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

void main() {
  for (final bool isDesktop in <bool>[false, true]) {
    final String shell = isDesktop ? 'desktop' : 'mobile';

    group('retry confirm $shell', () {
      testWidgets('exact texts with N=7 and M=2', (WidgetTester tester) async {
        await _open(
          tester,
          isDesktop: isDesktop,
          permanent: 2,
          onConfirm: () async {},
          results: <bool>[],
        );
        expect(find.text('Retry 7 failed downloads?'), findsOneWidget);
        expect(
          find.text(
            'They go back to the queue of the accounts that asked for them.',
          ),
          findsOneWidget,
        );
        expect(find.text(_permanentLine), findsOneWidget);
        expect(find.text('Retry 7'), findsOneWidget);
        expect(find.text('Cancel'), findsOneWidget);
      });

      testWidgets('M=0 hides the permanent line', (WidgetTester tester) async {
        await _open(
          tester,
          isDesktop: isDesktop,
          permanent: 0,
          onConfirm: () async {},
          results: <bool>[],
        );
        expect(find.textContaining('failed for good'), findsNothing);
        expect(find.textContaining("won't be retried"), findsNothing);
      });

      testWidgets('Retry N calls onConfirm and closes with true', (
        WidgetTester tester,
      ) async {
        int calls = 0;
        final List<bool> results = <bool>[];
        await _open(
          tester,
          isDesktop: isDesktop,
          permanent: 2,
          onConfirm: () async => calls++,
          results: results,
        );
        await tester.tap(find.text('Retry 7'));
        await tester.pumpAndSettle();
        expect(calls, 1);
        expect(results, <bool>[true]);
        expect(find.text('Retry 7 failed downloads?'), findsNothing);
      });

      testWidgets('Cancel does not call onConfirm and closes with false', (
        WidgetTester tester,
      ) async {
        int calls = 0;
        final List<bool> results = <bool>[];
        await _open(
          tester,
          isDesktop: isDesktop,
          permanent: 2,
          onConfirm: () async => calls++,
          results: results,
        );
        await tester.tap(find.text('Cancel'));
        await tester.pumpAndSettle();
        expect(calls, 0);
        expect(results, <bool>[false]);
      });

      testWidgets(
        'in flight: disabled, announced, no double call, no dismiss',
        (WidgetTester tester) async {
          final SemanticsHandle semantics = tester.ensureSemantics();
          final Completer<void> gate = Completer<void>();
          int calls = 0;
          final List<bool> results = <bool>[];
          await _open(
            tester,
            isDesktop: isDesktop,
            permanent: 2,
            onConfirm: () {
              calls++;
              return gate.future;
            },
            results: results,
          );
          await tester.tap(find.text('Retry 7'));
          await tester.pump();

          // Responde en el propio control: texto de espera y rueda.
          expect(find.text('Retrying…'), findsOneWidget);
          expect(find.text('Retry 7'), findsNothing);
          expect(find.byType(CircularProgressIndicator), findsOneWidget);
          expect(find.bySemanticsLabel('Retrying…'), findsWidgets);
          expect(
            tester.getSemantics(find.text('Retrying…')),
            matchesSemantics(
              label: 'Retrying…',
              isButton: true,
              hasEnabledState: true,
              isEnabled: false,
            ),
          );

          // Segundo toque y cancelar no hacen nada.
          await tester.tap(find.text('Retrying…'));
          await tester.tap(find.text('Cancel'));
          await tester.pump();
          expect(calls, 1);
          expect(results, isEmpty);
          expect(find.text('Retrying…'), findsOneWidget);

          // Cerrar por fuera tampoco.
          await tester.tapAt(const Offset(5, 5));
          await tester.pump(const Duration(milliseconds: 400));
          expect(results, isEmpty);
          expect(find.text('Retrying…'), findsOneWidget);

          gate.complete();
          await tester.pumpAndSettle();
          expect(results, <bool>[true]);
          semantics.dispose();
        },
      );

      testWidgets('buttons expose button semantics', (
        WidgetTester tester,
      ) async {
        final SemanticsHandle semantics = tester.ensureSemantics();
        await _open(
          tester,
          isDesktop: isDesktop,
          permanent: 2,
          onConfirm: () async {},
          results: <bool>[],
        );
        expect(
          tester.getSemantics(find.text('Retry 7')),
          matchesSemantics(
            label: 'Retry 7',
            isButton: true,
            isEnabled: true,
            hasEnabledState: true,
            hasTapAction: true,
          ),
        );
        semantics.dispose();
      });
    });
  }
}
