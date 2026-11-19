// M24d C8-3: «Merge history» de escritorio con pestañas Tracks / Artists
// (D-377, desviación consciente de D05b). Las filas salen de `fromJson` sobre
// la forma que emite el servidor. Se mira: que artistas no se pide hasta
// abrirla, que cada pestaña lee su propio estado, los estados D05c-h, y que
// nada de lo que se lee en artistas habla de audio.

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

Map<String, dynamic> _artist(int n, String name) => <String, dynamic>{
  'id': _id(n),
  'name': name,
  'artwork': null,
};

Map<String, dynamic> _trackSummary(int n) => <String, dynamic>{
  'id': _id(n),
  'title': 'Thunderstruck',
  'artist_name': 'AC/DC',
  'duration_ms': 292000,
  'version_type': 'original',
  'artwork': null,
  'has_audio': true,
  'is_downloading': false,
};

Map<String, dynamic> _trackEntry() => <String, dynamic>{
  'merge_id': 'track-merge-1',
  'kind': 'track',
  'absorbed': _trackSummary(1),
  'survivor': _trackSummary(101),
  'actor_display_name': 'joel',
  'merged_at': '2026-11-13T10:42:00+00:00',
  'reason': null,
  'undone_at': null,
  'can_undo': true,
  'undo_blocked_by': null,
};

Map<String, dynamic> _entry(
  int n,
  String absorbed,
  String survivor, {
  bool canUndo = true,
  String? blockedBy,
  String? undoneAt,
}) => <String, dynamic>{
  'merge_id': 'merge-$n',
  'kind': 'artist',
  'absorbed': _artist(n, absorbed),
  'survivor': _artist(n + 100, survivor),
  'actor_display_name': 'joel',
  'merged_at': '2026-11-13T10:42:00+00:00',
  'reason': 'Same band',
  'undone_at': undoneAt,
  'can_undo': canUndo,
  'undo_blocked_by': blockedBy,
};

ArtistMergeHistoryLoaded _page(List<Map<String, dynamic>> items) =>
    ArtistMergeHistoryLoaded(
      entries: <ArtistMergeHistoryEntry>[
        for (final Map<String, dynamic> item in items)
          ArtistMergeHistoryEntry.fromJson(item),
      ],
      nextCursor: null,
    );

class _Repo implements AdminDuplicatesRepository {
  final List<ArtistMergeHistoryPageResult> artistPages =
      <ArtistMergeHistoryPageResult>[];
  final List<String?> artistCursors = <String?>[];
  final List<String?> trackCursors = <String?>[];
  MergeUndoResult undoResult = MergeUndone(DateTime.now());
  Completer<void>? undoGate;
  final List<String> undoCalls = <String>[];
  int artistPairFetches = 0;

  @override
  Future<MergeHistoryPageResult> fetchTrackMerges({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    trackCursors.add(cursor);
    return MergeHistoryLoaded(
      entries: <MergeHistoryEntry>[MergeHistoryEntry.fromJson(_trackEntry())],
      nextCursor: null,
    );
  }

  @override
  Future<ArtistMergeHistoryPageResult> fetchArtistMerges({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    artistCursors.add(cursor);
    return artistPages.length > 1 ? artistPages.removeAt(0) : artistPages.first;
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
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    artistPairFetches++;
    return const DuplicatesPageLoaded(
      pairs: <DuplicatePair>[],
      nextCursor: null,
      total: 0,
    );
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => throw UnimplementedError();
}

Future<void> _pump(
  WidgetTester tester,
  _Repo repo, {
  Widget home = const AdminMergeHistoryDesktopView(),
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(1440, 900);
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        sessionControllerProvider.overrideWith(_Session.new),
        adminDuplicatesRepositoryProvider.overrideWithValue(repo),
        toastSchedulerProvider.overrideWithValue(
          (Duration _, void Function() _) {},
        ),
      ],
      child: MaterialApp(
        theme: MeloraTheme.desktop(),
        home: Scaffold(body: home),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

Future<void> _openArtists(WidgetTester tester) async {
  await tester.tap(find.text('Artists'));
  await tester.pump();
  await tester.pump();
}

Future<void> _pumpArtists(WidgetTester tester, _Repo repo) async {
  await _pump(tester, repo);
  await _openArtists(tester);
}

Finder _text(String fragment) => find.textContaining(fragment);

final Finder _anyAudio = find.textContaining(
  RegExp('audio', caseSensitive: false),
);

Finder _rowOf(String title) => find.ancestor(
  of: find.text(title),
  matching: find.byType(AnimatedContainer),
);

void main() {
  testWidgets('el segmentado existe y artistas no se pide hasta abrirla', (
    tester,
  ) async {
    final _Repo repo = _Repo()
      ..artistPages.add(
        _page(<Map<String, dynamic>>[_entry(1, 'ACDC', 'AC/DC')]),
      );
    await _pump(tester, repo);

    expect(find.text('Tracks'), findsOneWidget);
    expect(find.text('Artists'), findsOneWidget);
    expect(repo.trackCursors, hasLength(1));
    expect(repo.artistCursors, isEmpty);

    await _openArtists(tester);
    expect(repo.artistCursors, hasLength(1));
    expect(find.text('ACDC → AC/DC'), findsOneWidget);
    expect(find.text('Thunderstruck → Thunderstruck'), findsNothing);

    // Volver a pistas no relee ninguna de las dos; volver a artistas
    // tampoco, y su fila sigue ahí.
    await tester.tap(find.text('Tracks'));
    await tester.pump();
    expect(find.text('Thunderstruck → Thunderstruck'), findsOneWidget);
    expect(find.text('ACDC → AC/DC'), findsNothing);
    await _openArtists(tester);
    expect(find.text('ACDC → AC/DC'), findsOneWidget);
    expect(repo.trackCursors, hasLength(1));
    expect(repo.artistCursors, hasLength(1));
  });

  testWidgets('con initialKind artistas abre en Artists, sin tocar nada', (
    tester,
  ) async {
    final _Repo repo = _Repo()
      ..artistPages.add(
        _page(<Map<String, dynamic>>[_entry(1, 'ACDC', 'AC/DC')]),
      );
    await _pump(
      tester,
      repo,
      home: const AdminMergeHistoryDesktopView(
        initialKind: DuplicateKind.artist,
      ),
    );

    expect(repo.artistCursors, hasLength(1));
    expect(find.text('ACDC → AC/DC'), findsOneWidget);
    expect(find.text('Thunderstruck → Thunderstruck'), findsNothing);
  });

  testWidgets('filas: Merged con botón, deshecha y bloqueada con su motivo', (
    tester,
  ) async {
    final _Repo repo = _Repo()
      ..artistPages.add(
        _page(<Map<String, dynamic>>[
          _entry(1, 'ACDC', 'AC/DC'),
          _entry(
            2,
            'Led Zep',
            'Led Zeppelin',
            canUndo: false,
            blockedBy: 'later_merge',
          ),
          _entry(
            3,
            'Avantasia2',
            'Avantasia',
            canUndo: false,
            blockedBy: 'already_undone',
            undoneAt: '2026-11-12T12:00:00+00:00',
          ),
        ]),
      );
    await _pumpArtists(tester, repo);

    expect(find.text('ACDC → AC/DC'), findsOneWidget);
    expect(find.text('Artist'), findsNWidgets(3));
    expect(_text('Track ·'), findsNothing);
    expect(find.text('✓ Merged'), findsNWidgets(2));
    expect(_text('↶ Undone'), findsOneWidget);
    expect(find.text('Undo merge'), findsOneWidget);
    expect(
      find.text('Undo the later merge into «Led Zeppelin» first'),
      findsOneWidget,
    );
  });

  testWidgets('vacío y error con «Try again»', (tester) async {
    final _Repo repo = _Repo()
      ..artistPages.addAll(<ArtistMergeHistoryPageResult>[
        const ArtistMergeHistoryFailure(),
        _page(<Map<String, dynamic>>[]),
      ]);
    await _pumpArtists(tester, repo);

    expect(_text("Couldn't load the merge history"), findsOneWidget);
    await tester.tap(find.text('Try again'));
    await tester.pump();
    await tester.pump();

    expect(repo.artistCursors, hasLength(2));
    expect(find.text('No merges yet'), findsOneWidget);
  });

  testWidgets('deshacer: «Undoing…» al instante, fila resaltada al terminar', (
    tester,
  ) async {
    final _Repo repo = _Repo()
      ..undoGate = Completer<void>()
      ..artistPages.add(
        _page(<Map<String, dynamic>>[_entry(1, 'ACDC', 'AC/DC')]),
      );
    await _pumpArtists(tester, repo);

    await tester.tap(find.text('Undo merge'));
    await tester.pump();
    expect(find.text('Undoing…'), findsOneWidget);
    expect(repo.undoCalls, <String>['merge-1']);

    repo.undoGate!.complete();
    await tester.pumpAndSettle();

    expect(_text('↶ Undone'), findsOneWidget);
    expect(find.text('Undoing…'), findsNothing);
    expect(find.text('The pair is back in the list'), findsOneWidget);
    final AnimatedContainer row = tester.widget<AnimatedContainer>(
      _rowOf('ACDC → AC/DC').first,
    );
    expect((row.decoration! as BoxDecoration).color, isNotNull);
    expect(repo.artistPairFetches, greaterThan(0));
  });

  testWidgets('409: el motivo del servidor se queda bajo la fila', (
    tester,
  ) async {
    final _Repo repo = _Repo()
      ..undoResult = const MergeUndoBlocked(MergeUndoBlock.laterMerge)
      ..artistPages.add(
        _page(<Map<String, dynamic>>[_entry(1, 'ACDC', 'AC/DC')]),
      );
    await _pumpArtists(tester, repo);

    await tester.tap(find.text('Undo merge'));
    await tester.pumpAndSettle();
    await tester.pump(const Duration(seconds: 30));

    expect(
      find.descendant(
        of: _rowOf('ACDC → AC/DC').first,
        matching: _text('Undo the later merge into «AC/DC» first'),
      ),
      findsOneWidget,
    );
    expect(find.text('Undo merge'), findsOneWidget);
  });

  testWidgets('ningún texto de artistas habla de audio', (tester) async {
    // `audio_changed` no puede salir en artistas; si llegara, ni la fila ni
    // el 409 pueden contar algo falso sobre audio.
    final _Repo repo = _Repo()
      ..undoResult = const MergeUndoBlocked(MergeUndoBlock.audioChanged)
      ..artistPages.add(
        _page(<Map<String, dynamic>>[
          _entry(1, 'ACDC', 'AC/DC'),
          _entry(
            2,
            'Led Zep',
            'Led Zeppelin',
            canUndo: false,
            blockedBy: 'audio_changed',
          ),
        ]),
      );
    await _pumpArtists(tester, repo);
    expect(_anyAudio, findsNothing);
    expect(find.text("This merge can't be undone right now"), findsOneWidget);

    await tester.tap(find.text('Undo merge'));
    await tester.pumpAndSettle();
    expect(_anyAudio, findsNothing);
    expect(_text("This merge can't be undone right now"), findsNWidgets(2));
  });
}
