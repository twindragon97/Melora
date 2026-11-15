// M24d C3: «Merge history» (05). Las filas salen de `fromJson` sobre la forma
// exacta de `GET .../merges`; el `409` lleva `reason` como lo emite el
// servidor. Los dobles devuelven lo que quieren y la prueba mira lo que se
// pinta, sobre todo que la razón de un bloqueo es **la del servidor** y que
// se queda bajo la fila.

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

MergeHistoryLoaded _page(List<Map<String, dynamic>> items, {String? next}) =>
    MergeHistoryLoaded(
      entries: <MergeHistoryEntry>[
        for (final Map<String, dynamic> item in items)
          MergeHistoryEntry.fromJson(item),
      ],
      nextCursor: next,
    );

DuplicatePair _pair() => DuplicatePair.fromJson(<String, dynamic>{
  'pair_key': '${_id(1)}:${_id(2)}',
  'a': _summary(1, 'Thunderstruck'),
  'b': _summary(2, 'Thunderstruck'),
  'signals': <Map<String, dynamic>>[
    <String, dynamic>{'kind': 'same_title_artist', 'duration_delta_ms': 0},
  ],
});

class _Repo implements AdminDuplicatesRepository {
  /// Respuestas del registro en orden; la última se repite.
  final List<MergeHistoryPageResult> pages = <MergeHistoryPageResult>[];
  final List<String?> cursors = <String?>[];
  Completer<void>? historyGate;

  /// Retiene la lectura número N (0 = la primera) hasta completarla.
  final Map<int, Completer<void>> gatesByCall = <int, Completer<void>>{};

  MergeUndoResult undoResult = MergeUndone(DateTime.now());
  Completer<void>? undoGate;
  final List<String> undoCalls = <String>[];

  /// Lecturas de 02: el par solo está si [pairListed].
  bool pairListed = false;
  int pairFetches = 0;

  @override
  Future<MergeHistoryPageResult> fetchTrackMerges({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    cursors.add(cursor);
    final int call = cursors.length - 1;
    // La respuesta se elige al llamar, no al soltar la compuerta: así una
    // lectura retenida contesta con lo que el servidor tenía **entonces**.
    final MergeHistoryPageResult page = pages.length > 1
        ? pages.removeAt(0)
        : pages.first;
    final Completer<void>? held = historyGate;
    if (held != null) {
      historyGate = null;
      await held.future;
    }
    final Completer<void>? heldByCall = gatesByCall[call];
    if (heldByCall != null) {
      await heldByCall.future;
    }
    return page;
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
    return DuplicatesPageLoaded(
      pairs: pairListed ? <DuplicatePair>[_pair()] : <DuplicatePair>[],
      nextCursor: null,
      total: pairListed ? 1 : 0,
    );
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => throw UnimplementedError();
}

Future<void> _pump(
  WidgetTester tester,
  _Repo repo, {
  Widget home = const AdminMergeHistoryView(),
  double height = 1400,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = Size(412, height);
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
    sessionControllerProvider.overrideWith(_Session.new),
    adminDuplicatesRepositoryProvider.overrideWithValue(repo),
    toastSchedulerProvider.overrideWithValue(
      (Duration _, void Function() _) {},
    ),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(theme: MeloraTheme.mobile(), home: home),
    ),
  );
  await tester.pump();
  await tester.pump();
}

Finder _text(String fragment) => find.textContaining(fragment);

const String _lay = 'Lay All Your Love On Me';

void main() {
  group('05 · estados a-d', () {
    testWidgets('a · cargando: esqueleto sin texto de lista ni de vacío', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..historyGate = Completer<void>()
        ..pages.add(_page(<Map<String, dynamic>>[]));
      await _pump(tester, repo);

      expect(find.bySemanticsLabel('Loading the merge history'), findsOne);
      expect(find.text('No merges yet'), findsNothing);
      expect(find.text('Merge history'), findsOneWidget);
    });

    testWidgets(
      'b · normal: fecha, actor, «Merged», «Undone» y las dos razones',
      (tester) async {
        final _Repo repo = _Repo()
          ..pages.add(
            _page(<Map<String, dynamic>>[
              _entry(1, _lay),
              _entry(
                2,
                'Thunderstruck',
                canUndo: false,
                blockedBy: 'later_merge',
                mergedAt: '2026-11-12T18:05:00+00:00',
              ),
              _entry(
                3,
                'Immigrant Song',
                canUndo: false,
                blockedBy: 'audio_changed',
                actor: 'maria',
              ),
              _entry(
                4,
                "Guns N' Roses",
                canUndo: false,
                blockedBy: 'already_undone',
                undoneAt: '2026-11-12T12:00:00+00:00',
              ),
            ]),
          );
        await _pump(tester, repo);

        expect(find.text('$_lay → $_lay'), findsOneWidget);
        expect(find.text('Merged'), findsNWidgets(3));
        expect(find.text('Undone 12 Nov'), findsOneWidget);
        expect(_text('· joel'), findsNWidgets(3));
        expect(_text('· maria'), findsOneWidget);
        // Solo la fila con can_undo tiene botón.
        expect(find.text('Undo merge'), findsOneWidget);
        // Las dos razones, en texto y con el título del superviviente.
        expect(
          find.text('Undo the later merge into «Thunderstruck» first'),
          findsOneWidget,
        );
        expect(
          find.text('«Immigrant Song» has new audio since the merge'),
          findsOneWidget,
        );
      },
    );

    testWidgets('«deleted user» se enseña tal cual', (tester) async {
      final _Repo repo = _Repo()
        ..pages.add(
          _page(<Map<String, dynamic>>[_entry(1, _lay, actor: 'deleted user')]),
        );
      await _pump(tester, repo);

      expect(_text('· deleted user'), findsOneWidget);
    });

    testWidgets('c · vacío: «No merges yet»', (tester) async {
      final _Repo repo = _Repo()..pages.add(_page(<Map<String, dynamic>>[]));
      await _pump(tester, repo);

      expect(find.text('No merges yet'), findsOneWidget);
      expect(
        find.text(
          'Merges you confirm will be listed here so you can undo them.',
        ),
        findsOneWidget,
      );
    });

    testWidgets('d · error con «Try again» que vuelve a leer', (tester) async {
      final _Repo repo = _Repo()
        ..pages.addAll(<MergeHistoryPageResult>[
          const MergeHistoryFailure(),
          _page(<Map<String, dynamic>>[_entry(1, _lay)]),
        ]);
      await _pump(tester, repo);

      expect(_text("Couldn't load the merge history."), findsOneWidget);
      expect(find.text('No merges yet'), findsNothing);
      await tester.tap(find.text('Try again'));
      await tester.pump();
      await tester.pump();

      expect(repo.cursors, hasLength(2));
      expect(find.text('$_lay → $_lay'), findsOneWidget);
      expect(_text("Couldn't load"), findsNothing);
    });
  });

  group('05 · undo, estados e-g', () {
    testWidgets('e · «Undoing…» al instante y la fila no se pulsa dos veces', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..undoGate = Completer<void>()
        ..pages.add(
          _page(<Map<String, dynamic>>[
            _entry(1, _lay),
            _entry(2, 'Thunderstruck'),
          ]),
        );
      await _pump(tester, repo);

      await tester.tap(find.text('Undo merge').first);
      await tester.pump(); // un solo fotograma: ≤ 100 ms
      expect(find.text('Undoing…'), findsOneWidget);
      expect(find.text('Undo merge'), findsOneWidget);

      await tester.tap(find.text('Undoing…'));
      await tester.tap(find.text('Undo merge'));
      await tester.pump();
      expect(repo.undoCalls, <String>['merge-1']);

      repo.undoGate!.complete();
      await tester.pumpAndSettle();
    });

    testWidgets('f · hecho: la fila pasa a «Undone» resaltada', (tester) async {
      final _Repo repo = _Repo()
        ..pages.add(
          _page(<Map<String, dynamic>>[
            _entry(1, _lay),
            _entry(2, 'Thunderstruck'),
          ]),
        );
      await _pump(tester, repo);

      await tester.tap(find.text('Undo merge').first);
      await tester.pumpAndSettle();

      expect(find.text('Undone today'), findsOneWidget);
      expect(find.text('Merged'), findsOneWidget);
      expect(find.text('The pair is back in Duplicates.'), findsOneWidget);
      expect(find.text('Undoing…'), findsNothing);
      // El resaltado: la fila lleva la franja verde de la maqueta.
      final Iterable<AnimatedContainer> rows = tester
          .widgetList<AnimatedContainer>(find.byType(AnimatedContainer));
      expect(
        rows.where(
          (AnimatedContainer row) =>
              (row.decoration as BoxDecoration?)?.color != null,
        ),
        hasLength(1),
      );
      // Y solo queda el botón de la otra fila.
      expect(find.text('Undo merge'), findsOneWidget);
    });

    testWidgets('f · deshacer la posterior desbloquea la anterior sin salir de '
        'la pantalla y sin tocar la fila deshecha', (tester) async {
      // Dos fusiones sobre la misma superviviente: la 2 es la posterior y
      // bloquea a la 1. Tras deshacer la 2 el servidor ya no bloquea la 1.
      final _Repo repo = _Repo()
        ..pages.addAll(<MergeHistoryPageResult>[
          _page(<Map<String, dynamic>>[
            _entry(2, 'Thunderstruck'),
            _entry(1, _lay, canUndo: false, blockedBy: 'later_merge'),
          ]),
          _page(<Map<String, dynamic>>[
            _entry(
              2,
              'Thunderstruck',
              canUndo: false,
              blockedBy: 'already_undone',
              undoneAt: '2026-11-14T10:00:00+00:00',
            ),
            _entry(1, _lay),
          ]),
        ]);
      await _pump(tester, repo);
      expect(_text('Undo the later merge'), findsOneWidget);
      expect(find.text('Undo merge'), findsOneWidget);

      await tester.tap(find.text('Undo merge'));
      await tester.pumpAndSettle();

      expect(_text('Undo the later merge'), findsNothing);
      // La anterior tiene su botón; la deshecha conserva su marca verde.
      expect(find.text('Undo merge'), findsOneWidget);
      expect(find.text('Undone today'), findsOneWidget);
      expect(repo.undoCalls, <String>['merge-2']);
    });

    testWidgets('f · dos undos seguidos: una relectura vieja que contesta la '
        'última no vuelve a bloquear la fila ya desbloqueada', (tester) async {
      // Filas 3 y 2 se deshacen; la 1 estaba bloqueada por ellas.
      final _Repo repo = _Repo()
        ..pages.addAll(<MergeHistoryPageResult>[
          // 0: carga inicial.
          _page(<Map<String, dynamic>>[
            _entry(3, 'Song three'),
            _entry(2, 'Song two'),
            _entry(1, _lay, canUndo: false, blockedBy: 'later_merge'),
          ]),
          // 1: relectura del primer undo (retenida): foto vieja.
          _page(<Map<String, dynamic>>[
            _entry(
              3,
              'Song three',
              canUndo: false,
              blockedBy: 'already_undone',
              undoneAt: '2026-11-14T10:00:00+00:00',
            ),
            _entry(2, 'Song two'),
            _entry(1, _lay, canUndo: false, blockedBy: 'later_merge'),
          ]),
          // 2: relectura del segundo undo: la 1 ya está libre.
          _page(<Map<String, dynamic>>[
            _entry(
              3,
              'Song three',
              canUndo: false,
              blockedBy: 'already_undone',
              undoneAt: '2026-11-14T10:00:00+00:00',
            ),
            _entry(
              2,
              'Song two',
              canUndo: false,
              blockedBy: 'already_undone',
              undoneAt: '2026-11-14T10:01:00+00:00',
            ),
            _entry(1, _lay),
          ]),
        ])
        ..gatesByCall[1] = Completer<void>();
      await _pump(tester, repo);

      await tester.tap(find.text('Undo merge').first);
      await tester.pump();
      await tester.pump();
      await tester.tap(find.text('Undo merge').first);
      await tester.pump();
      await tester.pump();
      expect(repo.undoCalls, <String>['merge-3', 'merge-2']);
      expect(repo.cursors.length, 3);

      // Contesta la primera relectura, la vieja, **después** de la segunda.
      repo.gatesByCall[1]!.complete();
      await tester.pumpAndSettle();

      expect(_text('Undo the later merge'), findsNothing);
      expect(find.text('Undo merge'), findsOneWidget);
      expect(find.text('Undone today'), findsNWidgets(2));
    });

    testWidgets('f · la relectura corta por cobertura: una fusión nueva de '
        'otro admin no la deja sin cubrir las últimas filas', (tester) async {
      final _Repo repo = _Repo()
        ..pages.addAll(<MergeHistoryPageResult>[
          _page(<Map<String, dynamic>>[
            _entry(2, 'Thunderstruck'),
            _entry(1, _lay, canUndo: false, blockedBy: 'later_merge'),
          ]),
          // Otro admin fusionó la 9: entra primero y empuja la 1 a la
          // segunda página. Por recuento (2 filas) la relectura pararía aquí.
          _page(<Map<String, dynamic>>[
            _entry(9, 'Brand new'),
            _entry(
              2,
              'Thunderstruck',
              canUndo: false,
              blockedBy: 'already_undone',
              undoneAt: '2026-11-14T10:00:00+00:00',
            ),
          ], next: 'c1'),
          _page(<Map<String, dynamic>>[_entry(1, _lay)]),
        ]);
      await _pump(tester, repo);

      await tester.tap(find.text('Undo merge'));
      await tester.pumpAndSettle();

      expect(repo.cursors, <String?>[null, null, 'c1']);
      expect(_text('Undo the later merge'), findsNothing);
      expect(find.text('Undo merge'), findsOneWidget);
    });

    testWidgets('f · la relectura tiene tope de páginas aunque el cursor no '
        'se acabe', (tester) async {
      final _Repo repo = _Repo()
        ..pages.addAll(<MergeHistoryPageResult>[
          _page(<Map<String, dynamic>>[
            _entry(2, 'Thunderstruck'),
            _entry(1, _lay, canUndo: false, blockedBy: 'later_merge'),
          ]),
          // La última se repite: un servidor que nunca cierra el cursor y
          // nunca trae la fila 1.
          _page(<Map<String, dynamic>>[_entry(8, 'Other')], next: 'c'),
        ]);
      await _pump(tester, repo);

      await tester.tap(find.text('Undo merge'));
      await tester.pumpAndSettle();

      // La carga inicial más 20 páginas, y ni una más.
      expect(repo.cursors.length, 21);
    });

    testWidgets('g · bloqueado: la razón del servidor se queda bajo la fila', (
      tester,
    ) async {
      // El listado decía que se podía (sin `undo_blocked_by`); el servidor
      // dice ahora que hay un merge posterior.
      final _Repo repo = _Repo()
        ..undoResult = const MergeUndoBlocked(MergeUndoBlock.laterMerge)
        ..pages.add(_page(<Map<String, dynamic>>[_entry(1, 'Thunderstruck')]));
      await _pump(tester, repo);

      await tester.tap(find.text('Undo merge'));
      await tester.pumpAndSettle();

      const String reason =
          "Couldn't undo: Undo the later merge into «Thunderstruck» first.";
      expect(find.text(reason), findsOneWidget);
      // Persistente: ni el tiempo ni otra interacción la quitan.
      await tester.pump(const Duration(seconds: 30));
      expect(find.text(reason), findsOneWidget);
      expect(find.text('Undoing…'), findsNothing);
      // El botón sigue: el estado del servidor puede volver a cambiar.
      expect(find.text('Undo merge'), findsOneWidget);
    });

    testWidgets('g · la razón nueva sustituye a la anterior', (tester) async {
      final _Repo repo = _Repo()
        ..undoResult = const MergeUndoBlocked(MergeUndoBlock.audioChanged)
        ..pages.add(_page(<Map<String, dynamic>>[_entry(1, 'Thunderstruck')]));
      await _pump(tester, repo);

      await tester.tap(find.text('Undo merge'));
      await tester.pumpAndSettle();
      expect(
        _text('Couldn\'t undo: «Thunderstruck» has new audio'),
        findsOneWidget,
      );

      repo.undoResult = const MergeUndoBlocked(MergeUndoBlock.laterMerge);
      await tester.tap(find.text('Undo merge'));
      await tester.pumpAndSettle();
      expect(_text('has new audio'), findsNothing);
      expect(_text('Undo the later merge into'), findsOneWidget);
    });

    testWidgets('un fallo que no es 409 también deja marca persistente', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..undoResult = const MergeUndoFailed()
        ..pages.add(_page(<Map<String, dynamic>>[_entry(1, _lay)]));
      await _pump(tester, repo);

      await tester.tap(find.text('Undo merge'));
      await tester.pumpAndSettle();
      await tester.pump(const Duration(seconds: 30));

      expect(find.text("Couldn't undo. Nothing was changed."), findsOneWidget);
      expect(find.text('Undo merge'), findsOneWidget);
    });
  });

  group('05 · paginación y 02', () {
    testWidgets('al llegar abajo pide la página siguiente con el cursor', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..pages.addAll(<MergeHistoryPageResult>[
          _page(<Map<String, dynamic>>[
            for (int i = 1; i <= 6; i++) _entry(i, 'Song $i'),
          ], next: '1768300000000000:${_id(7)}'),
          _page(<Map<String, dynamic>>[_entry(9, 'Last song')]),
        ]);
      await _pump(tester, repo, height: 600);

      expect(repo.cursors, <String?>[null]);
      expect(find.text('Last song → Last song'), findsNothing);
      await tester.drag(find.byType(ListView), const Offset(0, -3000));
      await tester.pumpAndSettle();

      expect(repo.cursors, <String?>[null, '1768300000000000:${_id(7)}']);
      expect(find.text('Last song → Last song'), findsOneWidget);
    });

    testWidgets('tras deshacer, el par vuelve a 02', (tester) async {
      final _Repo repo = _Repo()
        ..pairListed = false
        ..pages.add(_page(<Map<String, dynamic>>[_entry(1, 'Thunderstruck')]));
      await _pump(tester, repo, home: const AdminDuplicatesView());
      expect(find.text('Compare'), findsNothing);

      await tester.tap(find.text('Merge history'));
      await tester.pumpAndSettle();
      expect(find.text('Undo merge'), findsOneWidget);

      repo.pairListed = true;
      final int before = repo.pairFetches;
      await tester.tap(find.text('Undo merge'));
      await tester.pumpAndSettle();
      expect(repo.pairFetches, greaterThan(before));

      // Atrás: la lista de 02 ya trae el par.
      Navigator.of(tester.element(find.byType(AdminMergeHistoryView))).pop();
      await tester.pumpAndSettle();
      expect(find.text('Compare'), findsOneWidget);
      expect(find.text('Thunderstruck'), findsOneWidget);
    });
  });
}
