// M24d-2 C8-1: el segmento Artists de «Duplicates» en escritorio (maqueta D02h).
// Las filas salen de `fromJson` sobre la forma exacta que emite el servidor,
// `track_count` incluido (D-378).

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
import 'package:melora_client/features/admin/admin_duplicates_desktop_view.dart';
import 'package:melora_client/features/admin/admin_merge_compare_artists_desktop.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';

import '../support/fake_signed_in_session.dart';

class _Session extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{Permission.catalogCorrect},
  );
}

String _id(int n) => '00000000-0000-0000-0000-${n.toString().padLeft(12, '0')}';

DuplicateArtistPair _pair(
  int low,
  String nameA,
  String nameB, {
  required int countA,
  required int countB,
  List<String> kinds = const <String>['same_name'],
}) => DuplicateArtistPair.fromJson(<String, dynamic>{
  'pair_key': '${_id(low)}:${_id(low + 1)}',
  'a': <String, dynamic>{
    'id': _id(low),
    'name': nameA,
    'artwork': null,
    'track_count': countA,
  },
  'b': <String, dynamic>{
    'id': _id(low + 1),
    'name': nameB,
    'artwork': null,
    'track_count': countB,
  },
  'signals': <Map<String, dynamic>>[
    for (final String kind in kinds) <String, dynamic>{'kind': kind},
  ],
});

DuplicatePair _trackPair(int low) => DuplicatePair.fromJson(<String, dynamic>{
  'pair_key': '${_id(low)}:${_id(low + 1)}',
  'a': _trackSide(low),
  'b': _trackSide(low + 1),
  'signals': <Map<String, dynamic>>[
    <String, dynamic>{'kind': 'same_title_artist', 'duration_delta_ms': 0},
  ],
});

Map<String, dynamic> _trackSide(int n) => <String, dynamic>{
  'id': _id(n),
  'title': 'Kashmir',
  'artist_name': 'Led Zeppelin',
  'duration_ms': 264000,
  'version_type': 'original',
  'artwork': null,
  'has_audio': false,
  'is_downloading': false,
};

DuplicatesArtistPageLoaded _page(
  List<DuplicateArtistPair> pairs, {
  int? total,
}) => DuplicatesArtistPageLoaded(
  pairs: pairs,
  nextCursor: null,
  total: total ?? pairs.length,
);

class _FakeRepo implements AdminDuplicatesRepository {
  final List<DuplicatesPageResult> artistPages = <DuplicatesPageResult>[];
  Completer<void>? artistGate;
  DuplicatesPageResult trackPage = const DuplicatesPageLoaded(
    pairs: <DuplicatePair>[],
    nextCursor: null,
    total: 0,
  );
  DuplicateChangeResult dismissResult = DuplicateChangeResult.done;
  DuplicateChangeResult undismissResult = DuplicateChangeResult.done;
  final List<String> changes = <String>[];

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async => trackPage;

  @override
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    final Completer<void>? held = artistGate;
    if (held != null) {
      artistGate = null;
      await held.future;
    }
    return artistPages.length > 1 ? artistPages.removeAt(0) : artistPages.first;
  }

  @override
  Future<DuplicateChangeResult> dismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async {
    changes.add('dismiss $aId $bId');
    return dismissResult;
  }

  @override
  Future<DuplicateChangeResult> undismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async {
    changes.add('undismiss $aId $bId');
    return undismissResult;
  }

  // El panel por defecto pide la vista previa; que no conteste basta para ver
  // que se abrió.
  @override
  Future<ArtistMergePreviewResult> fetchArtistMergePreview({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
  }) => Completer<ArtistMergePreviewResult>().future;

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('${invocation.memberName}');
}

_FakeRepo _threePairs() => _FakeRepo()
  ..trackPage = DuplicatesPageLoaded(
    pairs: <DuplicatePair>[_trackPair(100), _trackPair(102), _trackPair(104)],
    nextCursor: null,
    total: 3,
  )
  ..artistPages.add(
    _page(<DuplicateArtistPair>[
      _pair(1, "Guns N' Roses", "Guns N' Roses", countA: 3, countB: 1),
      _pair(
        3,
        'Scorpions',
        'The Scorpions',
        countA: 12,
        countB: 2,
        kinds: <String>['same_mbid'],
      ),
      _pair(
        5,
        'Muse',
        'Muse',
        countA: 0,
        countB: 7,
        kinds: <String>['same_name', 'same_mbid'],
      ),
    ]),
  );

final List<void Function()> _scheduled = <void Function()>[];

Future<void> _pump(
  WidgetTester tester,
  _FakeRepo repo, {
  Widget home = const AdminDuplicatesDesktopView(),
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(1440, 900);
  addTearDown(tester.view.reset);
  _scheduled.clear();
  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        sessionControllerProvider.overrideWith(_Session.new),
        adminDuplicatesRepositoryProvider.overrideWithValue(repo),
        toastSchedulerProvider.overrideWithValue(
          (Duration _, void Function() onElapsed) => _scheduled.add(onElapsed),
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

Future<void> _pumpArtists(
  WidgetTester tester,
  _FakeRepo repo, {
  Widget home = const AdminDuplicatesDesktopView(),
}) async {
  await _pump(tester, repo, home: home);
  await tester.tap(find.text('Artists'));
  await tester.pump();
  await tester.pump();
}

Future<void> _dismissFirst(WidgetTester tester) async {
  await tester.tap(find.byIcon(Icons.more_horiz_rounded).first);
  await tester.pumpAndSettle();
  await tester.tap(find.text('Not a duplicate').last);
}

void main() {
  testWidgets('el segmento lleva el recuento de cada pestaña y no dice '
      '«Coming soon»', (tester) async {
    await _pump(tester, _threePairs());
    expect(find.text('Coming soon'), findsNothing);
    expect(find.bySemanticsLabel('Tracks, 3 possible duplicates'), findsOne);
    expect(find.bySemanticsLabel('Artists, 3 possible duplicates'), findsOne);
  });

  testWidgets('el recuento del segmento sale del servidor, no de las filas', (
    tester,
  ) async {
    // Dos filas cargadas pero el servidor dice que hay 9 en total.
    final _FakeRepo repo = _FakeRepo()
      ..artistPages.add(
        _page(<DuplicateArtistPair>[
          _pair(1, 'Queen', 'Queen', countA: 1, countB: 1),
          _pair(3, 'Muse', 'Muse', countA: 1, countB: 1),
        ], total: 9),
      );
    await _pumpArtists(tester, repo);
    expect(find.bySemanticsLabel('Artists, 9 possible duplicates'), findsOne);
  });

  testWidgets('con datos: tabla Artist A / B, avatar redondo y el recuento de '
      'cada lado', (tester) async {
    await _pumpArtists(tester, _threePairs());
    expect(find.text('ARTIST A'), findsOneWidget);
    expect(find.text('ARTIST B'), findsOneWidget);
    expect(find.text('WHY PROPOSED'), findsOneWidget);
    expect(find.text('TRACK A'), findsNothing);
    expect(find.text("Guns N' Roses"), findsNWidgets(2));
    expect(find.text('The Scorpions'), findsOneWidget);
    // Singular y plural, y cada lado con el suyo.
    expect(find.text('3 tracks'), findsOneWidget);
    expect(find.text('1 track'), findsOneWidget);
    expect(find.text('12 tracks'), findsOneWidget);
    expect(find.text('2 tracks'), findsOneWidget);
    expect(find.text('0 tracks'), findsOneWidget);
    expect(find.text('7 tracks'), findsOneWidget);
    expect(find.text('Compare'), findsNWidgets(3));
    expect(find.byIcon(Icons.more_horiz_rounded), findsNWidgets(3));
    final Iterable<ArtworkImage> avatars = tester.widgetList<ArtworkImage>(
      find.byType(ArtworkImage),
    );
    expect(avatars, hasLength(6));
    expect(avatars.every((ArtworkImage image) => image.circle), isTrue);
  });

  testWidgets('las tres combinaciones de señales, con «=» delante', (
    tester,
  ) async {
    await _pumpArtists(tester, _threePairs());
    expect(find.text('= Same name'), findsOneWidget);
    expect(find.text('= Same MusicBrainz ID'), findsOneWidget);
    expect(find.text('= Same name · same MusicBrainz ID'), findsOneWidget);
  });

  testWidgets('cargando: esqueleto, sin «0» ni vacío', (tester) async {
    final _FakeRepo repo = _threePairs()..artistGate = Completer<void>();
    await _pumpArtists(tester, repo);
    expect(
      find.byWidgetPredicate(
        (Widget w) =>
            w is Semantics &&
            w.properties.label == 'Loading possible duplicates',
      ),
      findsOneWidget,
    );
    expect(find.text('Compare'), findsNothing);
    expect(find.text('No possible duplicates'), findsNothing);
    // El recuento de Artists no existe todavía: ni «0» ni nada.
    expect(find.bySemanticsLabel(RegExp('^Artists, ')), findsNothing);
    expect(find.text('0'), findsNothing);
    repo.artistGate = null;
  });

  testWidgets('vacía: título y pista propios de artistas', (tester) async {
    final _FakeRepo repo = _FakeRepo()
      ..artistPages.add(_page(<DuplicateArtistPair>[]));
    await _pumpArtists(tester, repo);
    expect(find.text('No possible duplicates'), findsOneWidget);
    expect(
      find.text(
        'Melora proposes artists with the same name or the same MusicBrainz '
        'ID.',
      ),
      findsOneWidget,
    );
  });

  testWidgets('error: aviso con «Try again» que vuelve a pedir', (
    tester,
  ) async {
    final _FakeRepo repo = _FakeRepo()
      ..artistPages.add(const DuplicatesPageFailure());
    await _pumpArtists(tester, repo);
    expect(find.text("Couldn't load duplicates"), findsOneWidget);
    repo.artistPages
      ..clear()
      ..add(
        _page(<DuplicateArtistPair>[
          _pair(1, 'Queen', 'Queen', countA: 2, countB: 1),
        ]),
      );
    await tester.tap(find.text('Try again'));
    await tester.pump();
    await tester.pump();
    expect(find.text("Couldn't load duplicates"), findsNothing);
    expect(find.text('2 tracks'), findsOneWidget);
  });

  testWidgets('403: dice que no hay permiso y no ofrece reintentar', (
    tester,
  ) async {
    final _FakeRepo repo = _FakeRepo()
      ..artistPages.add(const DuplicatesPageForbidden());
    await _pumpArtists(tester, repo);
    // Maqueta 06e, literal: negrita + indicación de qué hacer.
    expect(
      find.textContaining("You don't have permission to correct the catalog."),
      findsOneWidget,
    );
    expect(
      find.textContaining('Ask the Owner to give you access.'),
      findsOneWidget,
    );
    expect(find.textContaining('Check your connection'), findsNothing);
    expect(find.text("Couldn't load duplicates"), findsNothing);
    expect(find.text('Try again'), findsNothing);
  });

  testWidgets('descartar: sale animada, queda «Undo» y deshacer la devuelve', (
    tester,
  ) async {
    final _FakeRepo repo = _threePairs();
    await _pumpArtists(tester, repo);
    await _dismissFirst(tester);
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.text('Marked as not a duplicate'), findsOneWidget);
    expect(repo.changes, <String>['dismiss ${_id(1)} ${_id(2)}']);
    expect(find.textContaining('leaving the list'), findsOneWidget);
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text("Guns N' Roses"), findsNothing);
    expect(find.bySemanticsLabel('Artists, 2 possible duplicates'), findsOne);

    await tester.tap(find.text('Undo'));
    await tester.pump();
    await tester.pump();
    expect(find.text("Guns N' Roses"), findsNWidgets(2));
    expect(find.text('Marked as not a duplicate'), findsNothing);
    expect(repo.changes.last, 'undismiss ${_id(1)} ${_id(2)}');
  });

  testWidgets('el aviso «Undo» sigue visible al cambiar a Tracks y deshace en '
      'la pestaña del par', (tester) async {
    final _FakeRepo repo = _threePairs();
    await _pumpArtists(tester, repo);
    await _dismissFirst(tester);
    await tester.pump(const Duration(milliseconds: 400));

    await tester.tap(find.text('Tracks'));
    await tester.pump();
    await tester.pump();
    expect(find.text('Marked as not a duplicate'), findsOneWidget);
    expect(find.text('Undo'), findsOneWidget);

    await tester.tap(find.text('Undo'));
    await tester.pump();
    await tester.pump();
    expect(repo.changes.last, 'undismiss ${_id(1)} ${_id(2)}');
    expect(find.text("Guns N' Roses"), findsNWidgets(2));
  });

  testWidgets('si dismiss falla la fila vuelve y queda la marca', (
    tester,
  ) async {
    final _FakeRepo repo = _threePairs()
      ..dismissResult = DuplicateChangeResult.failed;
    await _pumpArtists(tester, repo);
    await _dismissFirst(tester);
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump();
    expect(find.text("Guns N' Roses"), findsNWidgets(2));
    expect(
      find.text(
        "Couldn't mark this pair as not a duplicate. Nothing was changed.",
      ),
      findsOneWidget,
    );
    expect(find.text('Marked as not a duplicate'), findsNothing);
  });

  testWidgets('«Compare» abre el panel de artistas con el par', (tester) async {
    DuplicateArtistPair? received;
    await _pumpArtists(
      tester,
      _threePairs(),
      home: AdminDuplicatesDesktopView(
        compareArtistsBuilder:
            (BuildContext _, DuplicateArtistPair pair, VoidCallback close) {
              received = pair;
              return Text('panel ${pair.a.name}');
            },
      ),
    );
    await tester.tap(find.text('Compare').at(1));
    await tester.pump();
    expect(received?.a.name, 'Scorpions');
    expect(find.text('panel Scorpions'), findsOneWidget);
    // Dos paneles: la lista compacta sustituye a la tabla.
    // D03c/D03d: la señal compacta va sin «=», que es solo del chip de D02h.
    expect(find.textContaining('= '), findsNothing);
    expect(find.text('Same name'), findsOneWidget);
    expect(find.text('ARTIST A'), findsNothing);
    expect(find.text('PAIRS'), findsOneWidget);
    // Volver a pulsar el par abierto lo cierra.
    await tester.tap(find.text('Scorpions').first);
    await tester.pump();
    expect(find.text('ARTIST A'), findsOneWidget);
  });

  testWidgets('sin gancho, «Compare» monta DesktopArtistComparePanel', (
    tester,
  ) async {
    await _pumpArtists(tester, _threePairs());
    expect(find.byType(DesktopArtistComparePanel), findsNothing);
    await tester.tap(find.text('Compare').first);
    await tester.pump();
    expect(find.byType(DesktopArtistComparePanel), findsOneWidget);
  });
}
