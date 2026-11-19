// M24d C4: «Duplicates» en escritorio, entrada del hub «Server» (D01) y lista
// de candidatos en tabla A | B (D02, estados a-f). Las filas salen de
// `fromJson` sobre la forma exacta que emite el servidor.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart';
import 'package:melora_client/data/api/admin_providers_repository.dart';
import 'package:melora_client/data/api/server_settings_repository.dart';
import 'package:melora_client/data/api/server_storage_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_duplicates_desktop_view.dart';
import 'package:melora_client/features/admin/admin_duplicates_view.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/admin/admin_server_hub.dart';
import 'package:melora_client/state/admin_providers_provider.dart';
import 'package:melora_client/state/server_settings_providers.dart';
import 'package:melora_client/state/server_storage_providers.dart';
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

Map<String, dynamic> _side(
  int n,
  String title,
  String artist,
  int ms, {
  bool hasAudio = false,
  bool isDownloading = false,
}) => <String, dynamic>{
  'id': _id(n),
  'title': title,
  'artist_name': artist,
  'duration_ms': ms,
  'version_type': 'original',
  'artwork': null,
  'has_audio': hasAudio,
  'is_downloading': isDownloading,
};

DuplicatePair _pair(
  int low,
  String title,
  String artist, {
  int delta = 1000,
  bool aHasAudio = false,
  bool bDownloading = false,
}) => DuplicatePair.fromJson(<String, dynamic>{
  'pair_key': '${_id(low)}:${_id(low + 1)}',
  'a': _side(low, title, artist, 264000, hasAudio: aHasAudio),
  'b': _side(
    low + 1,
    title,
    artist,
    264000 + delta,
    isDownloading: bDownloading,
  ),
  'signals': <Map<String, dynamic>>[
    <String, dynamic>{'kind': 'same_title_artist', 'duration_delta_ms': delta},
  ],
});

DuplicatesPageLoaded _page(List<DuplicatePair> pairs, {int? total}) =>
    DuplicatesPageLoaded(
      pairs: pairs,
      nextCursor: null,
      total: total ?? pairs.length,
    );

class _FakeRepo implements AdminDuplicatesRepository {
  final List<DuplicatesPageResult> pages = <DuplicatesPageResult>[];
  Completer<void>? gate;
  DuplicateChangeResult dismissResult = DuplicateChangeResult.done;
  DuplicateChangeResult undismissResult = DuplicateChangeResult.done;
  final List<String> changes = <String>[];

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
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

  // El recuento suma artistas (C9); con total 0 el número sigue siendo el de
  // pistas.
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
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('${invocation.memberName}');
}

_FakeRepo _threePairs() => _FakeRepo()
  ..pages.add(
    _page(<DuplicatePair>[
      _pair(1, 'Lay All Your Love On Me', 'Avantasia'),
      _pair(3, 'Thunderstruck', 'AC/DC', delta: 0),
      _pair(5, 'Immigrant Song', 'Led Zeppelin', delta: 2000),
    ]),
  );

final List<void Function()> _scheduled = <void Function()>[];

const Set<Permission> _canCorrect = <Permission>{Permission.catalogCorrect};

Future<void> _pumpApp(
  WidgetTester tester,
  _FakeRepo repo,
  Widget home, {
  Set<Permission> permissions = _canCorrect,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(1440, 900);
  addTearDown(tester.view.reset);
  _scheduled.clear();
  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        sessionControllerProvider.overrideWith(() => _Session(permissions)),
        adminDuplicatesRepositoryProvider.overrideWithValue(repo),
        toastSchedulerProvider.overrideWithValue(
          (Duration _, void Function() onElapsed) => _scheduled.add(onElapsed),
        ),
      ],
      child: MaterialApp(theme: MeloraTheme.desktop(), home: home),
    ),
  );
  await tester.pump();
  await tester.pump();
}

Future<void> _pump(
  WidgetTester tester,
  _FakeRepo repo, {
  Widget home = const AdminDuplicatesDesktopView(),
}) => _pumpApp(tester, repo, Scaffold(body: home));

Future<void> _dismissFirst(WidgetTester tester) async {
  await tester.tap(find.byIcon(Icons.more_horiz_rounded).first);
  await tester.pumpAndSettle();
  await tester.tap(find.text('Not a duplicate').last);
}

void main() {
  group('D01 · entrada en el hub «Server»', () {
    Future<void> pumpHub(
      WidgetTester tester,
      _FakeRepo repo, {
      Set<Permission> permissions = const <Permission>{
        Permission.catalogCorrect,
        Permission.serverStatusRead,
        Permission.serverSettingsRead,
      },
    }) async {
      final GoRouter router = GoRouter(
        initialLocation: '/admin/server',
        routes: <RouteBase>[
          GoRoute(
            path: '/admin/:section',
            builder: (BuildContext _, GoRouterState state) {
              final String section = state.pathParameters['section']!;
              return Scaffold(
                body: section == 'server'
                    ? const AdminServerHub()
                    : AdminScreen(section: section),
              );
            },
          ),
        ],
      );
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(1440, 900);
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        ProviderScope(
          overrides: <Override>[
            platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
            sessionControllerProvider.overrideWith(() => _Session(permissions)),
            adminDuplicatesRepositoryProvider.overrideWithValue(repo),
            // Las otras filas del hub piden al servidor: aquí no hay red.
            serverDiskProvider.overrideWith(
              (Ref _) => Completer<ServerStorageReading?>().future,
            ),
            auditRetentionProvider.overrideWith(
              (Ref _) => Completer<int?>().future,
            ),
            securityJournalProvider.overrideWith(
              (Ref _) => Completer<SecurityJournalStatus?>().future,
            ),
            adminProvidersProvider.overrideWith(
              (Ref _) => Completer<AdminProvidersResult>().future,
            ),
          ],
          child: MaterialApp.router(
            theme: MeloraTheme.desktop(),
            routerConfig: router,
          ),
        ),
      );
      await tester.pump();
      await tester.pump();
    }

    testWidgets('con catalog.correct aparece con su recuento y navega a la '
        'tabla de escritorio', (tester) async {
      await pumpHub(tester, _threePairs());
      expect(find.text('Duplicates'), findsOneWidget);
      expect(find.text('3 possible duplicates'), findsOneWidget);
      await tester.tap(find.text('Duplicates'));
      await tester.pump();
      await tester.pump();
      expect(find.byType(AdminDuplicatesDesktopView), findsOneWidget);
      expect(find.byType(AdminDuplicatesView), findsNothing);
    });

    testWidgets('cero: «No duplicates found»', (tester) async {
      await pumpHub(tester, _FakeRepo()..pages.add(_page(<DuplicatePair>[])));
      expect(find.text('No duplicates found'), findsOneWidget);
    });

    testWidgets('error: «—» y la fila sigue navegable', (tester) async {
      await pumpHub(
        tester,
        _FakeRepo()..pages.add(const DuplicatesPageFailure()),
      );
      // «—» también lo pinta la fila de Providers mientras carga.
      expect(find.text('—'), findsWidgets);
      expect(find.text('No duplicates found'), findsNothing);
      await tester.tap(find.text('Duplicates'));
      await tester.pump();
      expect(find.byType(AdminDuplicatesDesktopView), findsOneWidget);
    });

    testWidgets('sin catalog.correct la fila no está', (tester) async {
      await pumpHub(
        tester,
        _threePairs(),
        permissions: const <Permission>{Permission.serverStatusRead},
      );
      expect(find.text('Duplicates'), findsNothing);
    });
  });

  group('D02 · lista de candidatos en tabla', () {
    testWidgets('a · cargando: esqueleto, sin «0» ni vacío', (tester) async {
      final _FakeRepo repo = _threePairs()..gate = Completer<void>();
      await _pump(tester, repo);
      expect(
        find.byWidgetPredicate(
          (Widget w) =>
              w is Semantics &&
              w.properties.label == 'Loading possible duplicates',
        ),
        findsOneWidget,
      );
      expect(find.text('0'), findsNothing);
      expect(find.text('No possible duplicates'), findsNothing);
      expect(find.text('Tracks'), findsOneWidget);
      repo.gate = null;
    });

    testWidgets('b · normal: tabla A | B, señal en texto, dos portadas por '
        'fila', (tester) async {
      await _pump(tester, _threePairs());
      expect(find.text('TRACK A'), findsOneWidget);
      expect(find.text('TRACK B'), findsOneWidget);
      expect(find.text('WHY PROPOSED'), findsOneWidget);
      // Cada lado del par lleva su título: dos veces por fila.
      expect(find.text('Thunderstruck'), findsNWidgets(2));
      expect(find.text('= Same title · same artist · Δ 0:01'), findsOne);
      expect(find.text('= Same title · same artist · Δ 0:00'), findsOne);
      expect(find.text('Compare'), findsNWidgets(3));
      expect(find.text('3'), findsOneWidget);
    });

    testWidgets('b · cada lado enseña su audio: disponible, descargando, '
        'ninguno', (tester) async {
      await _pump(
        tester,
        _FakeRepo()
          ..pages.add(
            _page(<DuplicatePair>[
              _pair(1, 'Kashmir', 'Led Zeppelin', aHasAudio: true),
              _pair(3, 'Thunderstruck', 'AC/DC', bDownloading: true),
              _pair(5, 'Immigrant Song', 'Led Zeppelin'),
            ]),
          ),
      );
      expect(find.text('Led Zeppelin · 4:24 · Audio available'), findsOne);
      expect(find.text('AC/DC · 4:25 · Downloading…'), findsOne);
      // Kashmir B, Thunderstruck A e Immigrant Song A y B: sin audio.
      expect(find.textContaining('· No audio'), findsNWidgets(4));
    });

    testWidgets('c · vacío', (tester) async {
      await _pump(tester, _FakeRepo()..pages.add(_page(<DuplicatePair>[])));
      expect(find.text('No possible duplicates'), findsOneWidget);
      expect(find.text('0'), findsNothing);
    });

    testWidgets('d · error con «Try again»', (tester) async {
      final _FakeRepo repo = _FakeRepo()
        ..pages.add(const DuplicatesPageFailure());
      await _pump(tester, repo);
      expect(find.text("Couldn't load duplicates"), findsOneWidget);
      repo.pages
        ..clear()
        ..add(_page(<DuplicatePair>[_pair(1, 'Kashmir', 'Led Zeppelin')]));
      await tester.tap(find.text('Try again'));
      await tester.pump();
      await tester.pump();
      expect(find.text("Couldn't load duplicates"), findsNothing);
      expect(find.text('Kashmir'), findsNWidgets(2));
    });

    testWidgets('e · descartar: responde al instante, la fila sale animada y '
        'el «Undo» llama a undismiss', (tester) async {
      final _FakeRepo repo = _threePairs();
      await _pump(tester, repo);
      await _dismissFirst(tester);
      await tester.pump(const Duration(milliseconds: 50));
      expect(find.text('Marked as not a duplicate'), findsOneWidget);
      expect(find.text('Undo'), findsOneWidget);
      expect(repo.changes, <String>['dismiss ${_id(1)} ${_id(2)}']);
      // La fila que se va ya no lleva controles, solo «leaving the list…».
      expect(find.textContaining('leaving the list'), findsOneWidget);
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text('Lay All Your Love On Me'), findsNothing);
      expect(find.text('Thunderstruck'), findsNWidgets(2));
      expect(find.text('2'), findsOneWidget);

      await tester.tap(find.text('Undo'));
      await tester.pump();
      await tester.pump();
      expect(find.text('Lay All Your Love On Me'), findsNWidgets(2));
      expect(find.text('Marked as not a duplicate'), findsNothing);
      expect(repo.changes.last, 'undismiss ${_id(1)} ${_id(2)}');
    });

    testWidgets('e · pasados 5 s el aviso se va y no se llama a undismiss', (
      tester,
    ) async {
      final _FakeRepo repo = _threePairs();
      await _pump(tester, repo);
      await _dismissFirst(tester);
      await tester.pump(const Duration(milliseconds: 400));
      expect(_scheduled, hasLength(1));
      _scheduled.single();
      await tester.pump();
      expect(find.text('Marked as not a duplicate'), findsNothing);
      expect(repo.changes, hasLength(1));
    });

    testWidgets('e · si dismiss falla la fila vuelve con su marca', (
      tester,
    ) async {
      final _FakeRepo repo = _threePairs()
        ..dismissResult = DuplicateChangeResult.failed;
      await _pump(tester, repo);
      await _dismissFirst(tester);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.pump();
      expect(find.text('Lay All Your Love On Me'), findsNWidgets(2));
      expect(
        find.text(
          "Couldn't mark this pair as not a duplicate. Nothing was changed.",
        ),
        findsOneWidget,
      );
      expect(find.text('Marked as not a duplicate'), findsNothing);
    });

    testWidgets('f · par cambiado por otro admin: aviso y panel hasta '
        'refrescar', (tester) async {
      final _FakeRepo repo = _threePairs()
        ..dismissResult = DuplicateChangeResult.pairGone;
      await _pump(tester, repo);
      await _dismissFirst(tester);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.pump();
      expect(find.textContaining('This pair changed.'), findsWidgets);
      await tester.tap(find.text('Refresh'));
      await tester.pump();
      await tester.pump();
      expect(find.textContaining('This pair changed.'), findsNothing);
    });

    testWidgets('«Compare» abre el panel a la derecha sin cambiar de pantalla '
        'y el gancho recibe el par', (tester) async {
      DuplicatePair? received;
      await _pump(
        tester,
        _threePairs(),
        home: AdminDuplicatesDesktopView(
          compareBuilder:
              (BuildContext _, DuplicatePair pair, VoidCallback close) {
                received = pair;
                return Text('panel ${pair.a.title}');
              },
        ),
      );
      await tester.tap(find.text('Compare').first);
      await tester.pump();
      expect(received?.a.title, 'Lay All Your Love On Me');
      expect(find.text('panel Lay All Your Love On Me'), findsOneWidget);
      // Dos paneles: la lista compacta ya no es la tabla.
      expect(find.text('TRACK A'), findsNothing);
      expect(find.text('PAIRS'), findsOneWidget);
      // Volver a pulsar el par abierto lo cierra.
      await tester.tap(find.text('Lay All Your Love On Me').first);
      await tester.pump();
      expect(find.text('TRACK A'), findsOneWidget);
    });

    testWidgets('«Merge history» usa su gancho', (tester) async {
      bool opened = false;
      await _pump(
        tester,
        _threePairs(),
        home: AdminDuplicatesDesktopView(onOpenHistory: () => opened = true),
      );
      await tester.tap(find.text('Merge history'));
      expect(opened, isTrue);
    });

    testWidgets(
      'la ruta usa la disposición de escritorio con catalog.correct',
      (tester) async {
        await _pump(
          tester,
          _threePairs(),
          home: const AdminScreen(section: 'duplicates'),
        );
        expect(find.byType(AdminDuplicatesDesktopView), findsOneWidget);
        expect(find.byType(AdminDuplicatesView), findsNothing);
      },
    );

    testWidgets('sin catalog.correct la ruta no abre nada', (tester) async {
      await _pumpApp(
        tester,
        _threePairs(),
        const Scaffold(body: AdminScreen(section: 'duplicates')),
        permissions: const <Permission>{Permission.usersRead},
      );
      expect(find.byType(AdminDuplicatesDesktopView), findsNothing);
    });
  });
}
