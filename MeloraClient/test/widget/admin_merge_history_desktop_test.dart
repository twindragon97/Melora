// M24d C6: «Merge history» en escritorio (D05, estados a-g). Las filas salen
// de `fromJson` sobre la forma exacta de `GET .../merges`; el `409` lleva el
// `reason` que da el servidor. Lo que se mira: que la razón de un bloqueo es
// **la del servidor** (el listado decía que se podía deshacer), que se queda
// bajo la fila sin irse sola, y que el actor sale tal cual, también «deleted
// user».

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_merge_history_desktop_view.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_signed_in_session.dart';

class _Session extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{Permission.catalogCorrect},
  );
}

String _id(int n) => '00000000-0000-0000-0000-${n.toString().padLeft(12, '0')}';

Map<String, dynamic> _summary(int n, String title) => <String, dynamic>{
  'id': _id(n),
  'title': title,
  'artist_name': 'AC/DC',
  'duration_ms': 292000,
  'version_type': 'original',
  'artwork': null,
  'has_audio': true,
  'is_downloading': false,
};

/// Una fila tal como la emite el servidor: el absorbido es `n`, el
/// superviviente `n + 100`.
Map<String, dynamic> _entry(
  int n,
  String title, {
  bool canUndo = true,
  String? blockedBy,
  String? undoneAt,
  String actor = 'joel',
  String mergedAt = '2026-11-13T10:42:00+00:00',
}) => <String, dynamic>{
  'merge_id': 'merge-$n',
  'kind': 'track',
  'absorbed': _summary(n, title),
  'survivor': _summary(n + 100, title),
  'actor_display_name': actor,
  'merged_at': mergedAt,
  'reason': null,
  'undone_at': undoneAt,
  'can_undo': canUndo,
  'undo_blocked_by': blockedBy,
};

MergeHistoryLoaded _page(List<Map<String, dynamic>> items) =>
    MergeHistoryLoaded(
      entries: <MergeHistoryEntry>[
        for (final Map<String, dynamic> item in items)
          MergeHistoryEntry.fromJson(item),
      ],
      nextCursor: null,
    );

class _Repo implements AdminDuplicatesRepository {
  final List<MergeHistoryPageResult> pages = <MergeHistoryPageResult>[];
  Completer<void>? historyGate;
  MergeUndoResult undoResult = MergeUndone(DateTime.utc(2026, 11, 14, 12));
  Completer<void>? undoGate;
  final List<String> undoCalls = <String>[];
  int pairFetches = 0;

  @override
  Future<MergeHistoryPageResult> fetchTrackMerges({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    final Completer<void>? held = historyGate;
    if (held != null) {
      historyGate = null;
      await held.future;
    }
    return pages.length > 1 ? pages.removeAt(0) : pages.first;
  }

  @override
  Future<MergeUndoResult> undoMerge({
    required String baseUrl,
    required String mergeId,
  }) async {
    undoCalls.add(mergeId);
    await undoGate?.future;
    return undoResult;
  }

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    pairFetches++;
    return const DuplicatesPageLoaded(
      pairs: <DuplicatePair>[],
      nextCursor: null,
      total: 0,
    );
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => throw UnimplementedError();
}

Future<void> _pump(WidgetTester tester, _Repo repo) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(1440, 900);
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
    sessionControllerProvider.overrideWith(_Session.new),
    adminDuplicatesRepositoryProvider.overrideWithValue(repo),
    toastSchedulerProvider.overrideWithValue(
      (Duration _, void Function() _) {},
    ),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: MeloraTheme.desktop(),
        home: const Scaffold(body: AdminMergeHistoryDesktopView()),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

Finder _text(String fragment) => find.textContaining(fragment);

/// El texto, y que está dentro de la fila de [title] (no suelto en la página).
Finder _inRow(String title, String fragment) => find.descendant(
  of: find.ancestor(
    of: find.text('$title → $title'),
    matching: find.byType(AnimatedContainer),
  ),
  matching: _text(fragment),
);

void main() {
  group('D05 · registro de merges', () {
    testWidgets('b · normal: cinco columnas, estados y razones del servidor', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..pages.add(
          _page(<Map<String, dynamic>>[
            _entry(1, 'Thunderstruck'),
            _entry(
              2,
              'Kashmir',
              canUndo: false,
              undoneAt: '2026-11-11T09:00:00+00:00',
              actor: 'maria',
            ),
            _entry(
              3,
              'Paradise City',
              canUndo: false,
              blockedBy: 'audio_changed',
            ),
            _entry(
              4,
              'Hells Bells',
              canUndo: false,
              blockedBy: 'later_merge',
              actor: 'deleted user',
            ),
          ]),
        );
      await _pump(tester, repo);
      expect(find.text('MERGE'), findsOneWidget);
      expect(find.text('WHEN'), findsOneWidget);
      expect(find.text('BY'), findsOneWidget);
      expect(find.text('STATUS'), findsOneWidget);
      expect(find.text('Thunderstruck → Thunderstruck'), findsOneWidget);
      expect(find.text('Track · AC/DC'), findsNWidgets(4));
      expect(_text('13 Nov 2026, '), findsNWidgets(4));
      expect(find.text('✓ Merged'), findsNWidgets(3));
      expect(find.text('↶ Undone 11 Nov 2026'), findsOneWidget);
      expect(find.text('Undo merge'), findsOneWidget);
      // Razones en texto, las del servidor.
      expect(
        _text('«Paradise City» has new audio since the merge'),
        findsOneWidget,
      );
      expect(
        _text('Undo the later merge into «Hells Bells» first'),
        findsOneWidget,
      );
      // El actor, tal cual; con la cuenta borrada, «deleted user».
      expect(find.text('maria'), findsOneWidget);
      expect(find.text('deleted user'), findsOneWidget);
    });

    testWidgets('a · cargando: esqueleto sin «No merges yet»', (tester) async {
      final _Repo repo = _Repo()
        ..historyGate = Completer<void>()
        ..pages.add(_page(<Map<String, dynamic>>[]));
      await _pump(tester, repo);
      expect(
        find.byWidgetPredicate(
          (Widget w) =>
              w is Semantics &&
              w.properties.label == 'Loading the merge history',
        ),
        findsOneWidget,
      );
      expect(find.text('No merges yet'), findsNothing);
      repo.historyGate?.complete();
      await tester.pumpAndSettle();
    });

    testWidgets('c · vacío: «No merges yet»', (tester) async {
      final _Repo repo = _Repo()..pages.add(_page(<Map<String, dynamic>>[]));
      await _pump(tester, repo);
      expect(find.text('No merges yet'), findsOneWidget);
    });

    testWidgets('d · error: aviso persistente y «Try again» recarga', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..pages.addAll(<MergeHistoryPageResult>[
          const MergeHistoryFailure(),
          _page(<Map<String, dynamic>>[_entry(1, 'Thunderstruck')]),
        ]);
      await _pump(tester, repo);
      expect(_text("Couldn't load the merge history"), findsOneWidget);
      await tester.tap(find.text('Try again'));
      await tester.pumpAndSettle();
      expect(_text("Couldn't load the merge history"), findsNothing);
      expect(find.text('Thunderstruck → Thunderstruck'), findsOneWidget);
    });

    testWidgets('e · «Undoing…» en la fila y el resto no responde', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..undoGate = Completer<void>()
        ..pages.add(
          _page(<Map<String, dynamic>>[
            _entry(1, 'Thunderstruck'),
            _entry(2, 'Kashmir'),
          ]),
        );
      await _pump(tester, repo);
      await tester.tap(find.text('Undo merge').first);
      await tester.pump(); // un solo cuadro
      expect(find.text('Undoing…'), findsOneWidget);
      // La otra fila no admite otro pulsar.
      await tester.tap(find.text('Undo merge'));
      await tester.pump();
      expect(repo.undoCalls, <String>['merge-1']);

      repo.undoGate!.complete();
      await tester.pumpAndSettle();
      expect(find.text('Undoing…'), findsNothing);
    });

    testWidgets(
      'f · deshecho: la fila cambia, avisa y el par vuelve a la lista',
      (tester) async {
        final _Repo repo = _Repo()
          ..pages.add(
            _page(<Map<String, dynamic>>[_entry(1, 'Thunderstruck')]),
          );
        await _pump(tester, repo);
        final int before = repo.pairFetches;
        await tester.tap(find.text('Undo merge'));
        await tester.pumpAndSettle();
        expect(find.text('↶ Undone 14 Nov 2026'), findsOneWidget);
        expect(find.text('✓ Merged'), findsNothing);
        expect(find.text('The pair is back in the list'), findsOneWidget);
        expect(find.text('Undo merge'), findsNothing);
        expect(repo.pairFetches, greaterThan(before));
      },
    );

    testWidgets('g · bloqueo `409`: la razón del servidor queda bajo la fila', (
      tester,
    ) async {
      // El listado decía que se podía; el servidor, ahora, dice otra cosa.
      final _Repo repo = _Repo()
        ..undoResult = const MergeUndoBlocked(MergeUndoBlock.audioChanged)
        ..pages.add(_page(<Map<String, dynamic>>[_entry(3, 'Paradise City')]));
      await _pump(tester, repo);
      expect(_text("Couldn't undo"), findsNothing);
      await tester.tap(find.text('Undo merge'));
      await tester.pumpAndSettle();
      const String reason =
          "⚠ Couldn't undo: «Paradise City» has new audio since the merge.";
      expect(find.text(reason), findsOneWidget);
      expect(_inRow('Paradise City', "Couldn't undo"), findsOneWidget);
      // Persistente: pasa el tiempo y sigue ahí; «Undo merge» sigue
      // disponible para reintentar.
      await tester.pump(const Duration(seconds: 30));
      expect(find.text(reason), findsOneWidget);
      expect(find.text('Undo merge'), findsOneWidget);
    });

    testWidgets('g · bloqueo por merge posterior: razón del servidor', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..undoResult = const MergeUndoBlocked(MergeUndoBlock.laterMerge)
        ..pages.add(_page(<Map<String, dynamic>>[_entry(3, 'Paradise City')]));
      await _pump(tester, repo);
      await tester.tap(find.text('Undo merge'));
      await tester.pumpAndSettle();
      await tester.pump(const Duration(seconds: 30));
      expect(
        find.text(
          "⚠ Couldn't undo: Undo the later merge into «Paradise City» first.",
        ),
        findsOneWidget,
      );
    });
  });
}
