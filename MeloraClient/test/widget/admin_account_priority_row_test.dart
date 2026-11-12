// M24c-7 C7b: presentación de «Download next» / «Remove priority» en las filas
// de la ficha de una cuenta. Los cuerpos tienen la forma que emite el servidor
// y pasan por `AdminAccountQueue.fromJson`.
library;

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/features/admin/admin_account_queue_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

Map<String, Object?> _jobJson(
  String id, {
  String state = 'queued',
  bool prioritised = false,
  String? title,
}) => <String, Object?>{
  'job_id': id,
  'track_id': 't-$id',
  'title': title ?? 'Title $id',
  'artist': 'Artist $id',
  'artwork': null,
  'state': state,
  'progress': <String, Object?>{'bytes_done': 10, 'bytes_total': 100},
  'prioritised': prioritised,
};

Map<String, Object?> _body(
  List<Map<String, Object?>> jobs, {
  bool? available,
}) => <String, Object?>{
  'account': <String, Object?>{
    'user_id': 'u-joel',
    'display_name': 'Joel',
    'username': 'joel',
  },
  'jobs': jobs,
  'generated_at': '2026-11-11T10:00:00.123456+00:00',
  'download_next_available': ?available,
};

AdminAccountJob _job(Map<String, Object?> json) =>
    AdminAccountQueue.fromJson(_body(<Map<String, Object?>>[json])).jobs.single;

Future<void> _pumpRow(
  WidgetTester tester,
  AdminAccountJob job, {
  bool available = true,
  VoidCallback? onDownloadNext,
  VoidCallback? onRemovePriority,
  bool busy = false,
  String? error,
  bool disableAnimations = false,
  double width = 600,
}) async {
  tester.view.physicalSize = Size(width, 800);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      theme: MeloraTheme.mobile(),
      home: MediaQuery(
        data: MediaQueryData(disableAnimations: disableAnimations),
        child: Scaffold(
          body: AdminAccountJobRow(
            job: job,
            showDivider: false,
            isHighlighted: false,
            downloadNextAvailable: available,
            onDownloadNext: onDownloadNext,
            onRemovePriority: onRemovePriority,
            isPriorityBusy: busy,
            priorityError: error,
          ),
        ),
      ),
    ),
  );
  await tester.pump();
}

final Finder _downloadNext = find.text(AppStrings.adminAccountDownloadNext);
final Finder _removePriority = find.text(AppStrings.adminAccountRemovePriority);
final Finder _nextTag = find.byKey(
  const ValueKey<String>('account-job-next-tag'),
);
final Finder _reason = find.byKey(const ValueKey<String>('account-job-reason'));

void main() {
  testWidgets('Download next only on non-prioritised queued rows', (
    WidgetTester tester,
  ) async {
    await _pumpRow(tester, _job(_jobJson('a')));
    expect(_downloadNext, findsOneWidget);
    expect(_removePriority, findsNothing);
    expect(_nextTag, findsNothing);

    await _pumpRow(tester, _job(_jobJson('a', prioritised: true)));
    expect(_downloadNext, findsNothing);

    await _pumpRow(tester, _job(_jobJson('a', state: 'downloading')));
    expect(_downloadNext, findsNothing);
    expect(_removePriority, findsNothing);
  });

  testWidgets('prioritised queued row: Next tag and Remove priority', (
    WidgetTester tester,
  ) async {
    int removed = 0;
    await _pumpRow(
      tester,
      _job(_jobJson('a', prioritised: true)),
      onRemovePriority: () => removed++,
    );
    expect(_nextTag, findsOneWidget);
    expect(find.text(AppStrings.adminAccountNextTag), findsOneWidget);
    expect(_removePriority, findsOneWidget);
    expect(_reason, findsNothing);

    await tester.tap(_removePriority);
    expect(removed, 1);
  });

  testWidgets('prioritised downloading row shows no Next, Remove or Waits', (
    WidgetTester tester,
  ) async {
    await _pumpRow(
      tester,
      _job(_jobJson('a', state: 'downloading', prioritised: true)),
      available: false,
    );
    expect(_nextTag, findsNothing);
    expect(_removePriority, findsNothing);
    expect(_downloadNext, findsNothing);
    expect(find.text(AppStrings.adminAccountPriorityWaits), findsNothing);
    expect(_reason, findsNothing);
  });

  testWidgets('pill hit area is 48 px high while the visual stays 32 px', (
    WidgetTester tester,
  ) async {
    int removed = 0;
    await _pumpRow(
      tester,
      _job(_jobJson('a', prioritised: true)),
      onRemovePriority: () => removed++,
    );
    final Finder hit = find.ancestor(
      of: _removePriority,
      matching: find.byType(GestureDetector),
    );
    expect(tester.getSize(hit.first).height, greaterThanOrEqualTo(48));
    final Offset center = tester.getCenter(_removePriority);
    // 20 px por debajo del centro: fuera de los 32 px visuales, dentro de 48.
    await tester.tapAt(center + const Offset(0, 20));
    expect(removed, 1);
  });

  testWidgets('flag false: Download next disabled with a visible reason', (
    WidgetTester tester,
  ) async {
    int taps = 0;
    await _pumpRow(
      tester,
      _job(_jobJson('a')),
      available: false,
      onDownloadNext: () => taps++,
    );
    expect(_downloadNext, findsOneWidget);
    expect(
      find.text(AppStrings.adminAccountDownloadNextNeedsMore),
      findsOneWidget,
    );
    await tester.tap(_downloadNext);
    expect(taps, 0);
    expect(
      tester.getSemantics(_downloadNext),
      matchesSemantics(
        isButton: true,
        hasEnabledState: true,
        isEnabled: false,
        label:
            '${AppStrings.adminAccountDownloadNext}. '
            '${AppStrings.adminAccountDownloadNextNeedsMore}',
        hasTapAction: false,
      ),
    );
  });

  testWidgets('flag false: prioritised row waits, Remove priority enabled', (
    WidgetTester tester,
  ) async {
    int removed = 0;
    await _pumpRow(
      tester,
      _job(_jobJson('a', prioritised: true)),
      available: false,
      onRemovePriority: () => removed++,
    );
    expect(_nextTag, findsOneWidget);
    expect(find.text(AppStrings.adminAccountPriorityWaits), findsOneWidget);
    expect(
      find.text(AppStrings.adminAccountDownloadNextNeedsMore),
      findsNothing,
    );
    await tester.tap(_removePriority);
    expect(removed, 1);
  });

  testWidgets('null callbacks: pills render and tapping does not crash', (
    WidgetTester tester,
  ) async {
    await _pumpRow(tester, _job(_jobJson('a')));
    await tester.tap(_downloadNext);
    await _pumpRow(tester, _job(_jobJson('a', prioritised: true)));
    await tester.tap(_removePriority);
    expect(tester.takeException(), isNull);
  });

  testWidgets('busy pill shows the spinner at once and ignores taps', (
    WidgetTester tester,
  ) async {
    int taps = 0;
    await _pumpRow(
      tester,
      _job(_jobJson('a')),
      onDownloadNext: () => taps++,
      busy: true,
    );
    expect(
      find.byKey(const ValueKey<String>('account-pill-busy-spinner')),
      findsOneWidget,
    );
    await tester.tap(_downloadNext);
    expect(taps, 0);
  });

  testWidgets('busy with reduced motion: no spinner, static marker', (
    WidgetTester tester,
  ) async {
    await _pumpRow(
      tester,
      _job(_jobJson('a')),
      busy: true,
      disableAnimations: true,
    );
    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(
      find.byKey(const ValueKey<String>('account-pill-busy-static')),
      findsOneWidget,
    );
  });

  testWidgets('priority error leaves a persistent mark with its reason', (
    WidgetTester tester,
  ) async {
    await _pumpRow(
      tester,
      _job(_jobJson('a')),
      error: 'The server did not answer',
    );
    expect(find.text('The server did not answer'), findsOneWidget);
    expect(find.byIcon(Icons.error_outline), findsOneWidget);
    // Tras un rebuild sigue ahí: no es un aviso efímero.
    await tester.pump(const Duration(seconds: 5));
    expect(find.text('The server did not answer'), findsOneWidget);
  });

  group('layout (R17b)', () {
    const String longTitle =
        'A very long track title that must ellipsize instead of pushing';
    const String error = 'The server did not answer, try again in a moment';

    for (final double width in <double>[360, 412]) {
      testWidgets('no overflow at $width: prioritised + error, busy or not', (
        WidgetTester tester,
      ) async {
        for (final bool busy in <bool>[false, true]) {
          await _pumpRow(
            tester,
            _job(_jobJson('a', prioritised: true, title: longTitle)),
            width: width,
            busy: busy,
            error: error,
          );
          expect(tester.takeException(), isNull);
          expect(find.text(error), findsOneWidget);
        }
      });

      testWidgets('no overflow at $width: disabled pill + reason, waits', (
        WidgetTester tester,
      ) async {
        await _pumpRow(
          tester,
          _job(_jobJson('a', title: longTitle)),
          width: width,
          available: false,
          error: error,
        );
        expect(tester.takeException(), isNull);
        await _pumpRow(
          tester,
          _job(_jobJson('a', prioritised: true, title: longTitle)),
          width: width,
          available: false,
          busy: true,
          error: error,
        );
        expect(tester.takeException(), isNull);
        expect(find.text(AppStrings.adminAccountPriorityWaits), findsOneWidget);
      });
    }

    testWidgets('queued row with a pill measures 58 px; 20 px below hits', (
      WidgetTester tester,
    ) async {
      int removed = 0;
      await _pumpRow(
        tester,
        _job(_jobJson('a', prioritised: true)),
        onRemovePriority: () => removed++,
      );
      // El alto es el del texto más los 11 + 11 del HTML (marco 05): la zona de
      // toque de 48 px no añade nada (con ella a pelo serían 48 + 22 = 70).
      // En el HTML el texto mide ~36 y sale 58; con la tipografía de Flutter
      // el texto mide más y sale 66.
      double textHeight() =>
          tester.getRect(find.text('Artist a')).bottom -
          tester.getRect(find.text('Title a')).top;
      expect(
        tester.getSize(find.byType(AdminAccountJobRow)).height,
        closeTo(textHeight() + 22, 0.5),
      );
      expect(tester.getSize(find.byType(AdminAccountJobRow)).height, 66);
      await tester.tapAt(
        tester.getCenter(_removePriority) + const Offset(0, 20),
      );
      expect(removed, 1);
      await _pumpRow(tester, _job(_jobJson('a')));
      expect(
        tester.getSize(find.byType(AdminAccountJobRow)).height,
        closeTo(textHeight() + 22, 0.5),
      );
    });

    testWidgets('downloading row height is unchanged', (
      WidgetTester tester,
    ) async {
      await _pumpRow(tester, _job(_jobJson('a', state: 'downloading')));
      // Medido: 11 + título + artista + barra + 11; este camino no toca el
      // relleno (sin píldora, sin notas).
      expect(tester.getSize(find.byType(AdminAccountJobRow)).height, 75);
    });
  });

  group('screen', () {
    Future<void> pumpScreen(
      WidgetTester tester,
      Map<String, Object?> body,
    ) async {
      tester.view.physicalSize = const Size(1200, 2000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final QueueAdapter adapter = QueueAdapter(
        (RequestOptions o) => queueJson(body),
      );
      QueueChannelController.controller =
          StreamController<RealtimeEvent>.broadcast();
      final ProviderContainer container = ProviderContainer(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          sessionControllerProvider.overrideWith(QueueSession.new),
          realtimeChannelControllerProvider.overrideWith(
            QueueChannelController.new,
          ),
          sessionDioProvider.overrideWithValue(
            Dio()..httpClientAdapter = adapter,
          ),
        ],
      );
      addTearDown(container.dispose);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: MeloraTheme.desktop(),
            home: Scaffold(
              body: SingleChildScrollView(
                child: AdminAccountQueueScreen(
                  accountId: 'u-joel',
                  onClose: () {},
                ),
              ),
            ),
          ),
        ),
      );
      for (int i = 0; i < 8; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
    }

    testWidgets('footer hint under the queued list, flag threaded to rows', (
      WidgetTester tester,
    ) async {
      await pumpScreen(
        tester,
        _body(<Map<String, Object?>>[
          _jobJson('a', state: 'downloading'),
          _jobJson('b', prioritised: true),
          _jobJson('c'),
        ], available: true),
      );
      expect(find.text(AppStrings.adminAccountPriorityHint), findsOneWidget);
      expect(_downloadNext, findsOneWidget);
      expect(_removePriority, findsOneWidget);
      expect(_reason, findsNothing);
    });

    testWidgets('flag absent from the body reads as false', (
      WidgetTester tester,
    ) async {
      await pumpScreen(tester, _body(<Map<String, Object?>>[_jobJson('c')]));
      expect(
        find.text(AppStrings.adminAccountDownloadNextNeedsMore),
        findsOneWidget,
      );
    });
  });
}
