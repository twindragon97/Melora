// M24c-7 C7d: al cambiar la prioridad de una fila de la ficha de una cuenta,
// la fila se resalta y se anuncia, llegue el cambio por evento o por relectura.
library;

import 'dart:async';
import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart'
    show BasicMessageChannel, StandardMessageCodec;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/features/admin/admin_account_queue_screen.dart';
import 'package:melora_client/state/admin_downloads_queue.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/admin_queue_fixtures.dart';

const String _first = '2026-11-11T10:00:00.000000+00:00';
const String _second = '2026-11-11T10:00:05.000000+00:00';
const String _older = '2026-11-11T10:00:02.000000+00:00';

Map<String, Object?> _job(String id, String title, {bool next = false}) =>
    <String, Object?>{
      'job_id': id,
      'track_id': 't-$id',
      'title': title,
      'artist': 'Artist of $title',
      'artwork': null,
      'state': 'queued',
      'progress': <String, Object?>{'bytes_done': 0, 'bytes_total': null},
      'prioritised': next,
    };

Map<String, Object?> _body(
  List<Map<String, Object?>> jobs,
  String generatedAt,
) => <String, Object?>{
  'account': <String, Object?>{
    'user_id': 'u-marta',
    'display_name': 'Marta',
    'username': 'marta',
  },
  'jobs': jobs,
  'generated_at': generatedAt,
};

/// La forma de la ficha antes y después de pulsar «Download next» en `j2`.
List<Map<String, Object?>> _plain() => <Map<String, Object?>>[
  _job('j1', 'Thunderstruck'),
  _job('j2', 'Back in Black'),
];

List<Map<String, Object?>> _j2Next() => <Map<String, Object?>>[
  _job('j2', 'Back in Black', next: true),
  _job('j1', 'Thunderstruck'),
];

RealtimeEvent _changed(List<Map<String, Object?>> jobs, String generatedAt) =>
    parseRealtimeEvent(
      'admin.downloads_account.changed',
      jsonEncode(<String, Object?>{
        'v': 1,
        'type': 'admin.downloads_account.changed',
        'data': _body(jobs, generatedAt),
      }),
    )!;

Future<void> _emit(WidgetTester tester, RealtimeEvent event) async {
  QueueChannelController.controller.add(event);
  await tester.pump(const Duration(milliseconds: 50));
}

Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 8; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

bool _isHighlighted(WidgetTester tester, String jobId) {
  final AnimatedContainer row = tester.widget<AnimatedContainer>(
    find.descendant(
      of: find.byKey(ValueKey<String>('account-job-$jobId')),
      matching: find.byType(AnimatedContainer),
    ),
  );
  final BoxDecoration decoration = row.decoration! as BoxDecoration;
  return (decoration.border! as Border).left.width == 3;
}

Duration _rowDuration(WidgetTester tester, String jobId) => tester
    .widget<AnimatedContainer>(
      find.descendant(
        of: find.byKey(ValueKey<String>('account-job-$jobId')),
        matching: find.byType(AnimatedContainer),
      ),
    )
    .duration;

/// Abre el panel de la ficha; `served` es lo que devuelve el `GET`.
Future<({ProviderContainer container, List<Object?> announcements})> _open(
  WidgetTester tester,
  Map<String, Object?> Function() served,
) async {
  final List<Object?> announcements = <Object?>[];
  const BasicMessageChannel<Object?> channel = BasicMessageChannel<Object?>(
    'flutter/accessibility',
    StandardMessageCodec(),
  );
  tester.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(
    channel,
    (Object? message) async {
      announcements.add(message);
      return null;
    },
  );
  addTearDown(
    () => tester.binding.defaultBinaryMessenger
        .setMockDecodedMessageHandler<Object?>(channel, null),
  );
  QueueChannelController.controller =
      StreamController<RealtimeEvent>.broadcast();
  tester.view.physicalSize = const Size(1200, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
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
        Dio()
          ..httpClientAdapter = QueueAdapter(
            (RequestOptions o) => queueJson(served()),
          ),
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
              accountId: 'u-marta',
              initialName: 'Marta',
              onClose: () {},
            ),
          ),
        ),
      ),
    ),
  );
  await _settle(tester);
  announcements.clear();
  return (container: container, announcements: announcements);
}

int _count(List<Object?> announcements, String text) =>
    announcements.where((Object? m) => m.toString().contains(text)).length;

void main() {
  testWidgets('un evento que pone un job el siguiente lo resalta y lo '
      'anuncia una vez', (WidgetTester tester) async {
    final semantics = tester.ensureSemantics();
    final opened = await _open(tester, () => _body(_plain(), _first));

    await _emit(tester, _changed(_j2Next(), _second));

    expect(_isHighlighted(tester, 'j2'), isTrue);
    expect(_isHighlighted(tester, 'j1'), isFalse);
    expect(_count(opened.announcements, 'Back in Black moved to next.'), 1);
    expect(opened.announcements, hasLength(1));

    // Y al perder la prioridad, el otro texto.
    await _emit(tester, _changed(_plain(), '2026-11-11T10:00:09.000000+00:00'));
    expect(
      _count(opened.announcements, 'Back in Black is back in its place.'),
      1,
    );
    await tester.pump(const Duration(seconds: 2));
    semantics.dispose();
  });

  testWidgets('una relectura que trae el cambio también lo resalta y anuncia', (
    WidgetTester tester,
  ) async {
    final semantics = tester.ensureSemantics();
    Map<String, Object?> body = _body(_plain(), _first);
    final opened = await _open(tester, () => body);
    expect(_isHighlighted(tester, 'j2'), isFalse);

    body = _body(_j2Next(), _second);
    opened.container.invalidate(adminAccountQueueProvider('u-marta'));
    await _settle(tester);

    expect(_isHighlighted(tester, 'j2'), isTrue);
    expect(_isHighlighted(tester, 'j1'), isFalse);
    expect(_count(opened.announcements, 'Back in Black moved to next.'), 1);
    await tester.pump(const Duration(seconds: 2));
    semantics.dispose();
  });

  testWidgets('un evento posterior a la relectura con sello más viejo no '
      'resalta otra vez ni deshace', (WidgetTester tester) async {
    final semantics = tester.ensureSemantics();
    Map<String, Object?> body = _body(_plain(), _first);
    final opened = await _open(tester, () => body);

    body = _body(_j2Next(), _second);
    opened.container.invalidate(adminAccountQueueProvider('u-marta'));
    await _settle(tester);
    expect(_isHighlighted(tester, 'j2'), isTrue);

    // Se apaga el resalte y llega el evento viejo (con la fila sin prioridad).
    await tester.pump(const Duration(seconds: 2));
    await tester.pump(const Duration(milliseconds: 300));
    expect(_isHighlighted(tester, 'j2'), isFalse);
    opened.announcements.clear();

    await _emit(tester, _changed(_plain(), _older));
    await _emit(tester, _changed(_j2Next(), _second));

    expect(_isHighlighted(tester, 'j2'), isFalse);
    expect(opened.announcements, isEmpty);
    expect(find.text('Next'), findsOneWidget);
    semantics.dispose();
  });

  testWidgets('con reduceMotion la fila se marca igual, sin animación', (
    WidgetTester tester,
  ) async {
    tester.platformDispatcher.accessibilityFeaturesTestValue =
        const FakeAccessibilityFeatures(reduceMotion: true);
    addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);
    await _open(tester, () => _body(_plain(), _first));

    await _emit(tester, _changed(_j2Next(), _second));
    await tester.pump(const Duration(milliseconds: 1));

    expect(_isHighlighted(tester, 'j2'), isTrue);
    expect(_rowDuration(tester, 'j2'), Duration.zero);
    await tester.pump(const Duration(seconds: 2));
  });
}
