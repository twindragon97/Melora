// M24d-2 C7-3: la pestaña Artists de «Duplicates» en móvil (maqueta 02i). Las
// filas salen de `fromJson` sobre la forma que emite el servidor; el repositorio
// es un doble con compuertas para controlar cuándo contesta.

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
import 'package:melora_client/features/admin/admin_duplicates_view.dart';
import 'package:melora_client/features/admin/admin_merge_history_view.dart';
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
  String name, {
  List<String> kinds = const <String>['same_name'],
}) => DuplicateArtistPair.fromJson(<String, dynamic>{
  'pair_key': '${_id(low)}:${_id(low + 1)}',
  'a': <String, dynamic>{
    'id': _id(low),
    'name': name,
    'artwork': null,
    'track_count': 3,
  },
  'b': <String, dynamic>{
    'id': _id(low + 1),
    'name': name,
    'artwork': null,
    'track_count': 1,
  },
  'signals': <Map<String, dynamic>>[
    for (final String kind in kinds) <String, dynamic>{'kind': kind},
  ],
});

DuplicatesArtistPageLoaded _page(
  List<DuplicateArtistPair> pairs, {
  String? next,
  int? total,
}) => DuplicatesArtistPageLoaded(
  pairs: pairs,
  nextCursor: next,
  total: total ?? pairs.length,
);

class _FakeRepo implements AdminDuplicatesRepository {
  final List<DuplicatesPageResult> artistPages = <DuplicatesPageResult>[];
  Completer<void>? artistGate;
  int artistFetches = 0;
  int trackFetches = 0;

  DuplicateChangeResult dismissResult = DuplicateChangeResult.done;
  DuplicateChangeResult undismissResult = DuplicateChangeResult.done;
  final List<String> changes = <String>[];

  // El historial real que abre «Merge history» pide su primera página.
  @override
  Future<MergeHistoryPageResult> fetchTrackMerges({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async => const MergeHistoryFailure();

  @override
  Future<ArtistMergeHistoryPageResult> fetchArtistMerges({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async => const ArtistMergeHistoryFailure();

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    trackFetches++;
    return const DuplicatesPageLoaded(
      pairs: <DuplicatePair>[],
      nextCursor: null,
      total: 0,
    );
  }

  @override
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    artistFetches++;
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

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('${invocation.memberName}');
}

Future<void> _pump(
  WidgetTester tester,
  _FakeRepo repo, {
  void Function(DuplicateArtistPair pair)? onCompareArtists,
  bool openRealHistory = false,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(412, 900);
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
    sessionControllerProvider.overrideWith(_Session.new),
    adminDuplicatesRepositoryProvider.overrideWithValue(repo),
    // El «Undo» de 5 s no se dispara solo: estas pruebas no esperan tiempo real.
    toastSchedulerProvider.overrideWithValue(
      (Duration _, void Function() _) {},
    ),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: AdminDuplicatesView(
          onCompareArtists: onCompareArtists,
          onOpenHistory: openRealHistory ? null : () {},
        ),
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

Future<void> _pumpArtists(WidgetTester tester, _FakeRepo repo) async {
  await _pump(tester, repo);
  await _openArtists(tester);
}

_FakeRepo _threePairs() => _FakeRepo()
  ..artistPages.add(
    _page(<DuplicateArtistPair>[
      _pair(1, "Guns N' Roses"),
      _pair(3, 'Queen', kinds: <String>['same_mbid']),
      _pair(5, 'Muse', kinds: <String>['same_name', 'same_mbid']),
    ]),
  );

Future<void> _dismissFirst(WidgetTester tester) async {
  await tester.tap(find.byIcon(Icons.more_horiz_rounded).first);
  await tester.pumpAndSettle();
  await tester.tap(find.text('Not a duplicate').last);
}

void main() {
  testWidgets('la pestaña Artists está activa y ya no dice «Coming soon»', (
    tester,
  ) async {
    final _FakeRepo repo = _threePairs();
    await _pump(tester, repo);
    expect(find.text('Coming soon'), findsNothing);
    // No se pide hasta abrirla.
    expect(repo.artistFetches, 0);
    await _openArtists(tester);
    expect(repo.artistFetches, 1);
    expect(find.text("Guns N' Roses"), findsOneWidget);
  });

  testWidgets(
    'con datos: nombre, «2 artists», miniaturas redondas y recuento',
    (tester) async {
      await _pumpArtists(tester, _threePairs());
      expect(find.text("Guns N' Roses"), findsOneWidget);
      expect(find.text('2 artists'), findsNWidgets(3));
      expect(find.text('Compare'), findsNWidgets(3));
      expect(find.text('3 POSSIBLE DUPLICATES'), findsOneWidget);
      expect(find.text('Merge history'), findsOneWidget);
      final Iterable<ArtworkImage> thumbs = tester.widgetList<ArtworkImage>(
        find.byType(ArtworkImage),
      );
      expect(thumbs, hasLength(6));
      expect(thumbs.every((ArtworkImage image) => image.circle), isTrue);
    },
  );

  testWidgets('el texto de las tres combinaciones de señales', (tester) async {
    await _pumpArtists(tester, _threePairs());
    expect(find.text('Same name'), findsOneWidget);
    expect(find.text('Same MusicBrainz ID'), findsOneWidget);
    expect(find.text('Same name · same MusicBrainz ID'), findsOneWidget);
  });

  testWidgets('recuento en singular', (tester) async {
    final _FakeRepo repo = _FakeRepo()
      ..artistPages.add(_page(<DuplicateArtistPair>[_pair(1, 'Queen')]));
    await _pumpArtists(tester, repo);
    expect(find.text('1 POSSIBLE DUPLICATE'), findsOneWidget);
  });

  testWidgets('cargando: esqueleto, sin «0» ni vacío', (tester) async {
    final _FakeRepo repo = _threePairs()..artistGate = Completer<void>();
    await _pumpArtists(tester, repo);
    expect(find.bySemanticsLabel('Loading possible duplicates'), findsOne);
    expect(find.textContaining('0'), findsNothing);
    expect(find.text('No possible duplicates'), findsNothing);
    expect(find.text('Compare'), findsNothing);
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
    expect(find.textContaining("Couldn't load the list."), findsOneWidget);
    expect(find.text('Try again'), findsOneWidget);
    repo.artistPages
      ..clear()
      ..add(_page(<DuplicateArtistPair>[_pair(1, 'Queen')]));
    await tester.tap(find.text('Try again'));
    await tester.pump();
    await tester.pump();
    expect(find.text('Queen'), findsOneWidget);
    expect(find.text('Try again'), findsNothing);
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
    expect(find.textContaining("Couldn't load the list."), findsNothing);
    expect(find.text('Try again'), findsNothing);
  });

  testWidgets('cada pestaña lee lo suyo y conserva su posición de scroll', (
    tester,
  ) async {
    final List<DuplicateArtistPair> many = <DuplicateArtistPair>[
      for (int i = 0; i < 12; i++) _pair(1 + i * 2, 'Artist $i'),
    ];
    final _FakeRepo repo = _FakeRepo()..artistPages.add(_page(many));
    await _pumpArtists(tester, repo);
    double offset() =>
        tester.state<ScrollableState>(find.byType(Scrollable)).position.pixels;
    // Poco scroll: el selector va dentro de la lista y debe seguir a la vista.
    await tester.drag(find.byType(ListView), const Offset(0, -40));
    await tester.pump();
    expect(offset(), 40);

    await tester.tap(find.text('Tracks'));
    await tester.pump();
    expect(find.text('No possible duplicates'), findsOneWidget);
    expect(find.textContaining('Artist '), findsNothing);
    expect(offset(), 0);

    await tester.tap(find.text('Artists'));
    await tester.pump();
    expect(offset(), 40);
    expect(find.text('Artist 4'), findsOneWidget);
    expect(repo.artistFetches, 1);
    expect(repo.trackFetches, 1);
  });

  testWidgets('«Compare» llama al gancho de artistas con el par', (
    tester,
  ) async {
    DuplicateArtistPair? compared;
    await _pump(
      tester,
      _threePairs(),
      onCompareArtists: (DuplicateArtistPair pair) => compared = pair,
    );
    await _openArtists(tester);
    await tester.tap(find.text('Compare').first);
    expect(compared?.a.name, "Guns N' Roses");
  });

  testWidgets('descartar: la fila sale animada, el aviso aparece y «Undo» '
      'llama a undismiss', (tester) async {
    final _FakeRepo repo = _threePairs();
    await _pumpArtists(tester, repo);
    await _dismissFirst(tester);
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.text('Marked as not a duplicate'), findsOneWidget);
    expect(find.text('2 POSSIBLE DUPLICATES'), findsOneWidget);
    expect(repo.changes, <String>['dismiss ${_id(1)} ${_id(2)}']);
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text("Guns N' Roses"), findsNothing);
    expect(find.text('Queen'), findsOneWidget);

    await tester.tap(find.text('Undo'));
    await tester.pump();
    await tester.pump();
    expect(find.text("Guns N' Roses"), findsOneWidget);
    expect(find.text('3 POSSIBLE DUPLICATES'), findsOneWidget);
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
    expect(find.text("Guns N' Roses"), findsOneWidget);
  });

  testWidgets('«Merge history» desde Artists abre el historial en Artists', (
    tester,
  ) async {
    await _pump(tester, _threePairs(), openRealHistory: true);
    await _openArtists(tester);
    await tester.tap(find.text('Merge history'));
    await tester.pump();
    await tester.pump();

    final AdminMergeHistoryView history = tester.widget(
      find.byType(AdminMergeHistoryView),
    );
    expect(history.initialKind, DuplicateKind.artist);
  });

  testWidgets('«Merge history» desde Tracks abre el historial en Tracks', (
    tester,
  ) async {
    await _pump(tester, _threePairs(), openRealHistory: true);
    await tester.tap(find.text('Merge history'));
    await tester.pump();
    await tester.pump();

    final AdminMergeHistoryView history = tester.widget(
      find.byType(AdminMergeHistoryView),
    );
    expect(history.initialKind, DuplicateKind.track);
  });

  testWidgets('si dismiss falla la fila vuelve con su marca, nunca en '
      'silencio', (tester) async {
    final _FakeRepo repo = _threePairs()
      ..dismissResult = DuplicateChangeResult.failed;
    await _pumpArtists(tester, repo);
    await _dismissFirst(tester);
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump();
    expect(find.text("Guns N' Roses"), findsOneWidget);
    expect(find.text('Undo'), findsNothing);
    expect(
      find.text(
        "Couldn't mark this pair as not a duplicate. Nothing was changed.",
      ),
      findsOneWidget,
    );
    expect(find.text('3 POSSIBLE DUPLICATES'), findsOneWidget);
  });
}
