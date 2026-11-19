// M24d C1: «Duplicates» en móvil, fila de entrada (01) y lista de candidatos
// (02, estados a-f). Las filas salen de `fromJson` sobre la forma exacta de
// `GET /admin/catalog/duplicates`; el repositorio es un doble con compuertas
// para controlar cuándo contesta el servidor.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/app_spacing.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_duplicates_shared.dart'
    show DuplicateUndoNotice;
import 'package:melora_client/features/admin/admin_duplicates_view.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/profile/profile_screen.dart'
    show duplicatesEntrySubtitle;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_signed_in_session.dart';

class _Session extends FakeSignedInSession {
  _Session(this.permissions);
  final Set<Permission> permissions;

  @override
  SessionState build() => super.build().copyWith(permissions: permissions);
}

String _id(int n) => '00000000-0000-0000-0000-${n.toString().padLeft(12, '0')}';

Map<String, dynamic> _side(int n, String title, String artist, int ms) =>
    <String, dynamic>{
      'id': _id(n),
      'title': title,
      'artist_name': artist,
      'duration_ms': ms,
      'version_type': 'original',
      'artwork': null,
      'has_audio': false,
      'is_downloading': false,
    };

DuplicatePair _pair(int low, String title, String artist, {int delta = 1000}) =>
    DuplicatePair.fromJson(<String, dynamic>{
      'pair_key': '${_id(low)}:${_id(low + 1)}',
      'a': _side(low, title, artist, 264000),
      'b': _side(low + 1, title, artist, 264000 + delta),
      'signals': <Map<String, dynamic>>[
        <String, dynamic>{
          'kind': 'same_title_artist',
          'duration_delta_ms': delta,
        },
      ],
    });

DuplicatesPageLoaded _page(
  List<DuplicatePair> pairs, {
  String? next,
  int? total,
}) => DuplicatesPageLoaded(
  pairs: pairs,
  nextCursor: next,
  total: total ?? pairs.length,
);

class _FakeRepo implements AdminDuplicatesRepository {
  /// Respuestas en orden; si hay [gate], la primera espera a que se complete.
  final List<DuplicatesPageResult> pages = <DuplicatesPageResult>[];
  Completer<void>? gate;
  final List<String?> fetchCursors = <String?>[];

  DuplicateChangeResult dismissResult = DuplicateChangeResult.done;
  DuplicateChangeResult undismissResult = DuplicateChangeResult.done;
  Completer<void>? dismissGate;
  final List<String> changes = <String>[];

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    fetchCursors.add(cursor);
    final Completer<void>? held = gate;
    if (held != null) {
      gate = null;
      await held.future;
    }
    return pages.length > 1 ? pages.removeAt(0) : pages.first;
  }

  @override
  Future<DuplicateChangeResult> dismiss({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async {
    changes.add('dismiss $aId $bId');
    await dismissGate?.future;
    return dismissResult;
  }

  @override
  Future<DuplicateChangeResult> undismiss({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async {
    changes.add('undismiss $aId $bId');
    return undismissResult;
  }

  // 03/04 (M24d C2) tienen su propia batería: `admin_merge_compare_test.dart`.
  @override
  Future<MergePreviewResult> fetchTrackMergePreview({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
  }) => throw UnimplementedError();

  @override
  Future<MergeResult> mergeTracks({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
    String? reason,
  }) => throw UnimplementedError();

  // Artistas (C7-1b): su batería está en `admin_duplicates_kind_repository_test`.
  // Aquí solo alimenta el recuento de la fila (C9), que suma pistas y artistas:
  // sin pares de artistas, el número es el de pistas.
  @override
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async => const DuplicatesArtistPageLoaded(
    pairs: <DuplicateArtistPair>[],
    nextCursor: null,
    total: 0,
  );

  @override
  Future<ArtistMergeHistoryPageResult> fetchArtistMerges({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) => throw UnimplementedError();

  @override
  Future<DuplicateChangeResult> dismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) => throw UnimplementedError();

  @override
  Future<DuplicateChangeResult> undismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) => throw UnimplementedError();

  @override
  Future<ArtistMergePreviewResult> fetchArtistMergePreview({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
  }) => throw UnimplementedError();

  @override
  Future<MergeResult> mergeArtists({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
    String? reason,
  }) => throw UnimplementedError();

  // 05 (M24d C3) tiene su propia batería: `admin_merge_history_test.dart`.
  @override
  Future<MergeHistoryPageResult> fetchTrackMerges({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) => throw UnimplementedError();

  @override
  Future<MergeUndoResult> undoMerge({
    required String baseUrl,
    required String mergeId,
  }) => throw UnimplementedError();
}

final List<void Function()> _scheduled = <void Function()>[];

Future<void> _pump(
  WidgetTester tester,
  _FakeRepo repo, {
  Widget home = const AdminDuplicatesView(),
  Set<Permission> permissions = const <Permission>{Permission.catalogCorrect},
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(412, 900);
  addTearDown(tester.view.reset);
  _scheduled.clear();
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
    sessionControllerProvider.overrideWith(() => _Session(permissions)),
    adminDuplicatesRepositoryProvider.overrideWithValue(repo),
    // El «Undo» de 5 s se dispara a mano: sin tiempo real.
    toastSchedulerProvider.overrideWithValue(
      (Duration _, void Function() onElapsed) => _scheduled.add(onElapsed),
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

_FakeRepo _threePairs() => _FakeRepo()
  ..pages.add(
    _page(<DuplicatePair>[
      _pair(1, 'Lay All Your Love On Me', 'Avantasia'),
      _pair(3, 'Thunderstruck', 'AC/DC', delta: 0),
      _pair(5, 'Immigrant Song', 'Led Zeppelin', delta: 2000),
    ]),
  );

Future<void> _dismissFirst(WidgetTester tester) async {
  await tester.tap(find.byIcon(Icons.more_horiz_rounded).first);
  await tester.pumpAndSettle();
  await tester.tap(find.text('Not a duplicate').last);
}

void main() {
  group('01 · fila de entrada', () {
    Future<void> pumpEntry(WidgetTester tester, _FakeRepo repo) async {
      tester.view.physicalSize = const Size(412, 900);
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        ProviderScope(
          overrides: <Override>[
            sessionControllerProvider.overrideWith(
              () => _Session(const <Permission>{Permission.catalogCorrect}),
            ),
            adminDuplicatesRepositoryProvider.overrideWithValue(repo),
          ],
          child: MaterialApp(
            home: Consumer(
              builder: (BuildContext _, WidgetRef ref, Widget? _) =>
                  Text(duplicatesEntrySubtitle(ref)),
            ),
          ),
        ),
      );
    }

    testWidgets('normal: «{n} possible duplicates»', (tester) async {
      await pumpEntry(
        tester,
        _FakeRepo()..pages.add(_page(<DuplicatePair>[], total: 4)),
      );
      await tester.pump();
      await tester.pump();
      expect(find.text('4 possible duplicates'), findsOneWidget);
    });

    testWidgets('cero: «No duplicates found»', (tester) async {
      await pumpEntry(tester, _FakeRepo()..pages.add(_page(<DuplicatePair>[])));
      await tester.pump();
      await tester.pump();
      expect(find.text('No duplicates found'), findsOneWidget);
    });

    testWidgets(
      'error: «—», y mientras carga también (nunca «No duplicates»)',
      (tester) async {
        final _FakeRepo repo = _FakeRepo()
          ..gate = Completer<void>()
          ..pages.add(const DuplicatesPageFailure());
        await pumpEntry(tester, repo);
        await tester.pump();
        expect(find.text('—'), findsOneWidget);
        expect(find.text('No duplicates found'), findsNothing);
        repo.gate = null;
      },
    );

    testWidgets('error de carga: «—»', (tester) async {
      await pumpEntry(
        tester,
        _FakeRepo()..pages.add(const DuplicatesPageFailure()),
      );
      await tester.pump();
      await tester.pump();
      expect(find.text('—'), findsOneWidget);
    });
  });

  group('02 · lista de candidatos', () {
    testWidgets('a · cargando: esqueleto, sin «0» ni vacío', (tester) async {
      final _FakeRepo repo = _threePairs()..gate = Completer<void>();
      await _pump(tester, repo);
      expect(find.bySemanticsLabel('Loading possible duplicates'), findsOne);
      expect(find.textContaining('0'), findsNothing);
      expect(find.text('No possible duplicates'), findsNothing);
      expect(find.textContaining('POSSIBLE'), findsNothing);
      expect(find.text('Compare'), findsNothing);
      // La insignia «Admin» ocupa el sitio de «Merge history» (02a).
      expect(find.text('Merge history'), findsNothing);
      repo.gate = null;
    });

    testWidgets('b · normal: un par por fila, señal en texto, y las pestañas', (
      tester,
    ) async {
      await _pump(tester, _threePairs());
      expect(find.text('Lay All Your Love On Me'), findsOneWidget);
      expect(find.text('Avantasia'), findsOneWidget);
      expect(find.text('Same title · same artist · Δ 0:01'), findsOneWidget);
      expect(find.text('Same title · same artist · Δ 0:00'), findsOneWidget);
      expect(find.text('Same title · same artist · Δ 0:02'), findsOneWidget);
      expect(find.text('Compare'), findsNWidgets(3));
      expect(find.text('3 POSSIBLE DUPLICATES'), findsOneWidget);
      expect(find.text('Merge history'), findsOneWidget);
      expect(find.text('Tracks'), findsOneWidget);
      // Artists ya está activa (M24d-2); su lista no se pide hasta abrirla.
      expect(find.text('Artists'), findsOneWidget);
      expect(find.text('Coming soon'), findsNothing);
    });

    testWidgets('b · se pagina al hacer scroll con el cursor del servidor', (
      tester,
    ) async {
      final List<DuplicatePair> first = <DuplicatePair>[
        for (int i = 0; i < 8; i++) _pair(1 + i * 2, 'Song $i', 'Artist'),
      ];
      final _FakeRepo repo = _FakeRepo()
        ..pages.addAll(<DuplicatesPageResult>[
          _page(first, next: first.last.pairKey, total: 9),
          _page(<DuplicatePair>[_pair(21, 'Song 9', 'Artist')], total: 9),
        ]);
      await _pump(tester, repo);
      expect(repo.fetchCursors, <String?>[null]);
      await tester.drag(find.byType(ListView), const Offset(0, -3000));
      await tester.pump();
      await tester.pump();
      expect(repo.fetchCursors, <String?>[null, first.last.pairKey]);
    });

    testWidgets('c · vacío', (tester) async {
      await _pump(tester, _FakeRepo()..pages.add(_page(<DuplicatePair>[])));
      expect(find.text('No possible duplicates'), findsOneWidget);
      expect(
        find.text(
          'Melora proposes pairs with the same title, artist and a similar '
          'length.',
        ),
        findsOneWidget,
      );
    });

    testWidgets('d · error con «Try again»', (tester) async {
      final _FakeRepo repo = _FakeRepo()
        ..pages.add(const DuplicatesPageFailure());
      await _pump(tester, repo);
      expect(find.textContaining("Couldn't load the list."), findsOneWidget);
      expect(find.text('Try again'), findsOneWidget);
      repo.pages
        ..clear()
        ..add(_page(<DuplicatePair>[_pair(1, 'Thunderstruck', 'AC/DC')]));
      await tester.tap(find.text('Try again'));
      await tester.pump();
      await tester.pump();
      expect(find.text('Thunderstruck'), findsOneWidget);
      expect(find.text('Try again'), findsNothing);
    });

    testWidgets('e · descartar: responde al instante, la fila sale animada y '
        'el «Undo» llama a undismiss', (tester) async {
      final _FakeRepo repo = _threePairs();
      await _pump(tester, repo);
      await _dismissFirst(tester);
      // ≤ 100 ms: ya hay aviso, la fila sigue pero empieza a salir.
      await tester.pump(const Duration(milliseconds: 50));
      expect(find.text('Marked as not a duplicate'), findsOneWidget);
      expect(find.text('Undo'), findsOneWidget);
      expect(find.text('2 POSSIBLE DUPLICATES'), findsOneWidget);
      expect(repo.changes, <String>['dismiss ${_id(1)} ${_id(2)}']);
      // La animación termina y la fila ya no existe.
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text('Lay All Your Love On Me'), findsNothing);
      expect(find.text('Thunderstruck'), findsOneWidget);

      await tester.tap(find.text('Undo'));
      await tester.pump();
      await tester.pump();
      expect(find.text('Lay All Your Love On Me'), findsOneWidget);
      expect(find.text('Marked as not a duplicate'), findsNothing);
      expect(find.text('3 POSSIBLE DUPLICATES'), findsOneWidget);
      expect(repo.changes.last, 'undismiss ${_id(1)} ${_id(2)}');
    });

    testWidgets('e · pasados 5 s el aviso se va y no se llama a undismiss', (
      tester,
    ) async {
      final _FakeRepo repo = _threePairs();
      await _pump(tester, repo);
      await _dismissFirst(tester);
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text('Undo'), findsOneWidget);
      for (final void Function() elapsed in List<void Function()>.of(
        _scheduled,
      )) {
        elapsed();
      }
      await tester.pump(const Duration(seconds: 5));
      expect(find.text('Undo'), findsNothing);
      expect(
        repo.changes.where((String c) => c.startsWith('undismiss')),
        isEmpty,
      );
    });

    testWidgets(
      'e · dentro del shell, el aviso queda por encima de la barra de '
      'navegación y su «Undo» se puede tocar',
      (tester) async {
        // La pantalla vive en una rama del shell: la barra (74 px, con el
        // inset inferior) y el mini-player (~66 px: 42 de carátula, 18 de
        // relleno, borde y barra de progreso) se pintan encima de todo lo
        // que la vista coloque en su parte baja. Ambos absorben toques.
        const double navHeight = 74;
        const double miniPlayerHeight = 66;
        const double bottomInset = 34;
        final _FakeRepo repo = _threePairs();
        await _pump(
          tester,
          repo,
          home: Stack(
            children: <Widget>[
              const Positioned.fill(child: AdminDuplicatesView()),
              Positioned(
                left: 10,
                right: 10,
                bottom: navHeight + bottomInset,
                height: miniPlayerHeight,
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: () {},
                  child: Container(color: Colors.black),
                ),
              ),
              Positioned(
                left: 0,
                right: 0,
                bottom: 0,
                height: navHeight + bottomInset,
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: () {},
                  child: Container(color: Colors.black),
                ),
              ),
            ],
          ),
        );
        // Un inset inferior distinto de 0 (barra de gestos): fija el término
        // `+ padding.bottom` de la posición del aviso.
        tester.view.padding = const FakeViewPadding(bottom: bottomInset);
        addTearDown(tester.view.resetPadding);
        await tester.pump();
        await _dismissFirst(tester);
        await tester.pump(const Duration(milliseconds: 400));
        expect(find.text('Undo'), findsOneWidget);
        final Rect notice = tester.getRect(find.byType(DuplicateUndoNotice));
        // Posición exacta: la constante compartida más el inset.
        expect(
          notice.bottom,
          900 - AppSpacing.mobileToastBottomOffset - bottomInset,
        );
        // Y por encima del mini-player, no solo de la barra.
        expect(
          notice.bottom,
          lessThanOrEqualTo(900 - (navHeight + bottomInset + miniPlayerHeight)),
        );
        await tester.tap(find.text('Undo'));
        await tester.pump();
        await tester.pump();
        expect(find.text('Lay All Your Love On Me'), findsOneWidget);
      },
    );

    testWidgets('e · «Undo» con el dismiss aún volando va detrás de él', (
      tester,
    ) async {
      final _FakeRepo repo = _threePairs()..dismissGate = Completer<void>();
      await _pump(tester, repo);
      await _dismissFirst(tester);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.tap(find.text('Undo'));
      await tester.pump();
      expect(find.text('Lay All Your Love On Me'), findsOneWidget);
      expect(repo.changes, <String>['dismiss ${_id(1)} ${_id(2)}']);
      repo.dismissGate!.complete();
      await tester.pump();
      await tester.pump();
      expect(repo.changes.last, 'undismiss ${_id(1)} ${_id(2)}');
    });

    testWidgets('e · si undismiss falla queda una marca persistente con '
        '«Try again», no una reversión en silencio', (tester) async {
      final _FakeRepo repo = _threePairs()
        ..undismissResult = DuplicateChangeResult.failed;
      await _pump(tester, repo);
      await _dismissFirst(tester);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.tap(find.text('Undo'));
      await tester.pump();
      await tester.pump();
      await tester.pump(const Duration(seconds: 30));
      expect(
        find.text(
          "Couldn't undo. This pair is still marked as not a duplicate.",
        ),
        findsOneWidget,
      );
      repo.undismissResult = DuplicateChangeResult.done;
      await tester.tap(find.text('Try again'));
      await tester.pump();
      await tester.pump();
      expect(find.textContaining("Couldn't undo"), findsNothing);
      expect(
        repo.changes.where((String c) => c.startsWith('undismiss')).length,
        2,
      );
    });

    testWidgets('e · si dismiss falla la fila vuelve con su marca y el aviso '
        'se va', (tester) async {
      final _FakeRepo repo = _threePairs()
        ..dismissResult = DuplicateChangeResult.failed;
      await _pump(tester, repo);
      await _dismissFirst(tester);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.pump();
      expect(find.text('Lay All Your Love On Me'), findsOneWidget);
      expect(find.text('Undo'), findsNothing);
      expect(
        find.text(
          "Couldn't mark this pair as not a duplicate. Nothing was changed.",
        ),
        findsOneWidget,
      );
      expect(find.text('3 POSSIBLE DUPLICATES'), findsOneWidget);
    });

    testWidgets('f · par cambiado por otro admin: aviso hasta refrescar', (
      tester,
    ) async {
      final _FakeRepo repo = _threePairs()
        ..dismissResult = DuplicateChangeResult.pairGone;
      await _pump(tester, repo);
      await _dismissFirst(tester);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.pump();
      expect(find.text('This pair changed.'), findsWidgets);
      await tester.dragUntilVisible(
        find.text('Refresh'),
        find.byType(ListView),
        const Offset(0, -100),
      );
      await tester.tap(find.text('Refresh'));
      await tester.pump();
      await tester.pump();
      expect(find.textContaining('This pair changed.'), findsNothing);
      expect(find.text('Refresh'), findsNothing);
    });

    testWidgets('«Compare» y «Merge history» usan sus ganchos', (tester) async {
      DuplicatePair? compared;
      bool openedHistory = false;
      await _pump(
        tester,
        _threePairs(),
        home: AdminDuplicatesView(
          onCompare: (DuplicatePair pair) => compared = pair,
          onOpenHistory: () => openedHistory = true,
        ),
      );
      await tester.tap(find.text('Compare').first);
      await tester.tap(find.text('Merge history'));
      expect(compared?.a.title, 'Lay All Your Love On Me');
      expect(openedHistory, isTrue);
    });

    testWidgets('sin catalog.correct la ruta no abre la pantalla', (
      tester,
    ) async {
      await _pump(
        tester,
        _threePairs(),
        home: const AdminScreen(section: 'duplicates'),
        permissions: const <Permission>{Permission.usersRead},
      );
      expect(find.byType(AdminDuplicatesView), findsNothing);
    });
  });
}
