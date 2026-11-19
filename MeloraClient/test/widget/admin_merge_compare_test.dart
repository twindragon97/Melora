// M24d C2: «Compare» (03), «Merge these tracks?» (04) y los errores (06).
// Las vistas previas salen de `fromJson` sobre la forma exacta de
// `GET .../merge-preview`; el servidor calcula `audio_outcome` y
// `cancels_download` y el cliente los enseña: aquí los dobles devuelven lo
// que quieren y la prueba mira que se pinta eso, no otra cosa.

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

const String _title = 'Lay All Your Love On Me';

Map<String, dynamic> _summary(int n) => <String, dynamic>{
  'id': _id(n),
  'title': _title,
  'artist_name': 'Avantasia',
  'duration_ms': 264000,
  'artwork': null,
};

DuplicatePair _pair() => DuplicatePair.fromJson(<String, dynamic>{
  'pair_key': '${_id(1)}:${_id(2)}',
  'a': _summary(1),
  'b': _summary(2),
  'signals': <Map<String, dynamic>>[
    <String, dynamic>{'kind': 'same_title_artist', 'duration_delta_ms': 1000},
  ],
});

/// Una pista tal como la emite el servidor en `Detail`, con campos de cuenta
/// añadidos a propósito para comprobar que no se pintan.
Map<String, dynamic> _detail(
  int n, {
  String audio = 'none',
  int ms = 264000,
  String? videoId,
  List<String> albums = const <String>[],
  String type = 'original',
  String label = '',
}) => <String, dynamic>{
  'id': _id(n),
  'title': _title,
  'artist_name': 'Avantasia',
  'featured': <String>[],
  'artwork': null,
  'duration_ms': ms,
  'version_type': type,
  'version_label': label,
  'explicitness': 'unknown',
  'albums': <Map<String, dynamic>>[
    for (final String title in albums)
      <String, dynamic>{'id': _id(900 + n), 'title': title},
  ],
  'video_id': videoId,
  'audio_state': audio,
  'created_at': '2026-03-12T10:00:00+00:00',
  'liked_by_count': 7,
  'owner_display_name': 'Zed Listener',
};

typedef _PreviewBuilder =
    Map<String, dynamic> Function(int absorbed, int survivor);

class _Repo implements AdminDuplicatesRepository {
  _Repo(this.preview);

  _PreviewBuilder preview;
  int suggested = 2;
  String outcome = 'none';
  bool cancels = false;
  List<String> warnings = <String>[];
  Map<int, Map<String, dynamic>> details = <int, Map<String, dynamic>>{
    1: _detail(1),
    2: _detail(2),
  };

  MergeResult mergeResult = const MergeDone(
    mergeId: 'm1',
    survivorId: '',
    audioOutcome: MergeAudioOutcome.none,
    downloadCancelled: false,
  );
  Completer<void>? mergeGate;
  final List<String> mergeCalls = <String>[];
  final List<String?> reasons = <String?>[];
  final List<String> previewCalls = <String>[];
  int pageFetches = 0;
  MergePreviewResult? previewOverride;

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    pageFetches++;
    return DuplicatesPageLoaded(
      pairs: <DuplicatePair>[_pair()],
      nextCursor: null,
      total: 1,
    );
  }

  @override
  Future<MergePreviewResult> fetchTrackMergePreview({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
  }) async {
    previewCalls.add('$absorbedId>$survivorId');
    final MergePreviewResult? override = previewOverride;
    if (override != null) {
      return override;
    }
    final int absorbed = int.parse(absorbedId.split('-').last);
    final int survivor = int.parse(survivorId.split('-').last);
    return MergePreviewLoaded(
      MergePreview.fromJson(<String, dynamic>{
        'absorbed': details[absorbed],
        'survivor': details[survivor],
        'audio_outcome': outcome,
        'cancels_download': cancels,
        'warnings': warnings,
        'blocked': null,
        'suggested_survivor_id': _id(suggested),
      }),
    );
  }

  @override
  Future<MergeResult> mergeTracks({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
    String? reason,
  }) async {
    mergeCalls.add('$absorbedId>$survivorId');
    reasons.add(reason);
    await mergeGate?.future;
    return mergeResult;
  }

  @override
  Future<DuplicateChangeResult> dismiss({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async => DuplicateChangeResult.done;

  @override
  Future<DuplicateChangeResult> undismiss({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async => DuplicateChangeResult.done;

  final List<String> undoCalls = <String>[];
  MergeUndoResult undoResult = MergeUndone(DateTime.utc(2026, 11, 14));

  @override
  Future<MergeUndoResult> undoMerge({
    required String baseUrl,
    required String mergeId,
  }) async {
    undoCalls.add(mergeId);
    return undoResult;
  }

  // Artistas (C7-1b): su batería está en `admin_duplicates_kind_repository_test`.
  @override
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) => throw UnimplementedError();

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
}

_Repo _repo() => _Repo((int a, int b) => <String, dynamic>{});

Future<void> _pumpList(WidgetTester tester, _Repo repo) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(412, 1400);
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
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const AdminDuplicatesView(),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

/// De 02 a 03.
Future<void> _openCompare(WidgetTester tester, _Repo repo) async {
  await _pumpList(tester, repo);
  await tester.tap(find.text('Compare').first);
  await tester.pumpAndSettle();
}

/// De 03 a 04.
Future<void> _openConfirm(WidgetTester tester, _Repo repo) async {
  await _openCompare(tester, repo);
  await tester.tap(find.text('Merge'));
  await tester.pumpAndSettle();
}

Finder _text(String fragment) => find.textContaining(fragment);

void main() {
  group('03 · comparar', () {
    testWidgets(
      'dos columnas con datos de catálogo y «Keeps» en la propuesta',
      (tester) async {
        final _Repo repo = _repo()
          ..suggested = 1
          ..details = <int, Map<String, dynamic>>{
            1: _detail(
              1,
              audio: 'available',
              videoId: 'dQ4xK7a9Lm2',
              albums: <String>['A Paradox Of Choice'],
              ms: 264000,
            ),
            2: _detail(2, ms: 265000),
          };
        await _openCompare(tester, repo);

        expect(find.text('Keeps'), findsOneWidget);
        expect(find.text('Will be merged'), findsOneWidget);
        expect(find.text('Audio available'), findsOneWidget);
        expect(find.text('No audio'), findsOneWidget);
        expect(find.text('YouTube · dQ4xK7a9Lm2'), findsOneWidget);
        expect(find.text('No recording'), findsOneWidget);
        expect(find.text('A Paradox Of Choice'), findsOneWidget);
        expect(find.text('No album'), findsOneWidget);
        expect(find.text('12 Mar 2026'), findsNWidgets(2));
        expect(find.text('Keep this one'), findsNWidgets(2));
      },
    );

    testWidgets('el aviso de duración y el de versiones, juntos', (
      tester,
    ) async {
      final _Repo repo = _repo()
        ..suggested = 2
        ..warnings = <String>['variant_differs', 'duration_over_3s']
        ..details = <int, Map<String, dynamic>>{
          1: _detail(1, audio: 'downloading', ms: 264000),
          2: _detail(
            2,
            audio: 'available',
            ms: 273000,
            type: 'live',
            label: 'Wacken 2019',
          ),
        };
      await _openCompare(tester, repo);

      expect(_text('Length differs by 0:09.'), findsOneWidget);
      expect(_text('Different version tags.'), findsOneWidget);
      expect(find.text('Downloading…'), findsOneWidget);
      expect(find.text('Live · «Wacken 2019»'), findsOneWidget);
    });

    testWidgets('«Different version tags» no bloquea el merge', (tester) async {
      final _Repo repo = _repo()..warnings = <String>['variant_differs'];
      await _openConfirm(tester, repo);

      // El aviso sigue a la vista (detrás de la hoja) y aun así se confirma.
      expect(_text('Different version tags.'), findsOneWidget);
      expect(find.text('Merge these tracks?'), findsOneWidget);
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();
      expect(repo.mergeCalls, hasLength(1));
    });

    testWidgets('sin avisos no se pinta ninguno', (tester) async {
      await _openCompare(tester, _repo());
      expect(_text('Length differs'), findsNothing);
      expect(_text('Different version tags'), findsNothing);
    });

    testWidgets('la preselección es la del servidor y el admin la cambia', (
      tester,
    ) async {
      final _Repo repo = _repo()..suggested = 2;
      await _openCompare(tester, repo);
      // Primera lectura con la segunda como superviviente: coincide con la
      // propuesta, no hace falta otra.
      expect(repo.previewCalls, <String>['${_id(1)}>${_id(2)}']);
      Semantics keepSemantics(int index) => tester.widget<Semantics>(
        find
            .byWidgetPredicate(
              (Widget w) =>
                  w is Semantics &&
                  w.properties.label == 'Keep this one' &&
                  w.properties.inMutuallyExclusiveGroup == true,
            )
            .at(index),
      );
      expect(keepSemantics(0).properties.checked, isFalse);
      expect(keepSemantics(1).properties.checked, isTrue);

      await tester.tap(find.text('Keep this one').first);
      await tester.pumpAndSettle();

      expect(repo.previewCalls.last, '${_id(2)}>${_id(1)}');
      expect(keepSemantics(0).properties.checked, isTrue);
      expect(keepSemantics(1).properties.checked, isFalse);

      // Y el merge sale con lo que eligió el admin, no con la propuesta.
      await tester.tap(find.text('Merge'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();
      expect(repo.mergeCalls, <String>['${_id(2)}>${_id(1)}']);
    });

    testWidgets('alternar los lados vuelve a pedir la vista previa, no reusa '
        'una vieja', (tester) async {
      final _Repo repo = _repo()..suggested = 2;
      await _openCompare(tester, repo);
      await tester.tap(find.text('Keep this one').first);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Keep this one').last);
      await tester.pumpAndSettle();
      expect(repo.previewCalls, <String>[
        '${_id(1)}>${_id(2)}',
        '${_id(2)}>${_id(1)}',
        '${_id(1)}>${_id(2)}',
      ]);
    });

    testWidgets('si el servidor propone la primera se pide en esa dirección', (
      tester,
    ) async {
      final _Repo repo = _repo()..suggested = 1;
      await _openCompare(tester, repo);
      expect(repo.previewCalls, <String>[
        '${_id(1)}>${_id(2)}',
        '${_id(2)}>${_id(1)}',
      ]);
    });

    testWidgets('no se enseña ningún dato de cuentas', (tester) async {
      final _Repo repo = _repo();
      await _openConfirm(tester, repo);
      expect(find.textContaining('Zed Listener'), findsNothing);
      expect(find.textContaining('liked_by'), findsNothing);
      expect(find.text('7'), findsNothing);
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(find.textContaining('Zed Listener'), findsNothing);
      expect(find.text('7'), findsNothing);
    });
  });

  group('04 · confirmar', () {
    for (final (String outcome, String sentence) in <(String, String)>[
      ('keep_survivor', 'The kept track keeps its audio.'),
      ('take_absorbed', 'The kept track takes the audio of the other one.'),
      ('none', 'Neither track has audio.'),
    ]) {
      testWidgets('audio_outcome $outcome: «$sentence»', (tester) async {
        final _Repo repo = _repo()..outcome = outcome;
        await _openConfirm(tester, repo);
        expect(find.text(sentence), findsOneWidget);
        // Las otras dos frases no aparecen.
        for (final String other in <String>[
          'The kept track keeps its audio.',
          'The kept track takes the audio of the other one.',
          'Neither track has audio.',
        ]) {
          if (other != sentence) {
            expect(find.text(other), findsNothing);
          }
        }
      });
    }

    testWidgets(
      'el audio sale del servidor aunque las pistas digan otra cosa',
      (tester) async {
        // Ninguna tiene audio según `audio_state`, pero el servidor dice
        // `take_absorbed`: gana el servidor.
        final _Repo repo = _repo()..outcome = 'take_absorbed';
        await _openConfirm(tester, repo);
        expect(
          find.text('The kept track takes the audio of the other one.'),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      '«The download of … will be cancelled» solo si cancels_download',
      (tester) async {
        final _Repo yes = _repo()..cancels = true;
        await _openConfirm(tester, yes);
        expect(_text('will be cancelled.'), findsOneWidget);
        expect(_text('A cancelled download is not restarted'), findsOneWidget);
      },
    );

    testWidgets('sin descarga activa no hay aviso de cancelación', (
      tester,
    ) async {
      await _openConfirm(tester, _repo()..cancels = false);
      expect(_text('will be cancelled.'), findsNothing);
      expect(_text('A cancelled download is not restarted'), findsNothing);
      expect(_text('You can undo this from Merge history.'), findsOneWidget);
    });

    testWidgets('el motivo de 500 caracteres pasa', (tester) async {
      final _Repo repo = _repo();
      await _openConfirm(tester, repo);
      await tester.enterText(find.byType(TextField), 'a' * 500);
      await tester.pump();
      expect(find.text('500 / 500'), findsOneWidget);
      expect(_text("can't be longer than 500"), findsNothing);
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();
      expect(repo.mergeCalls, hasLength(1));
      expect(repo.reasons.single, 'a' * 500);
    });

    testWidgets('el de 501 no pasa y se dice por qué', (tester) async {
      final _Repo repo = _repo();
      await _openConfirm(tester, repo);
      await tester.enterText(find.byType(TextField), 'a' * 501);
      await tester.pump();
      expect(find.text('501 / 500'), findsOneWidget);
      expect(_text("can't be longer than 500"), findsOneWidget);
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();
      expect(repo.mergeCalls, isEmpty);
    });

    testWidgets('«Merging…» en el botón y el resto deshabilitado', (
      tester,
    ) async {
      final Completer<void> gate = Completer<void>();
      final _Repo repo = _repo()..mergeGate = gate;
      await _openConfirm(tester, repo);
      await tester.enterText(find.byType(TextField), 'motivo');
      await tester.pump();

      await tester.tap(find.text('Merge').last);
      // Un solo fotograma: sin esperar al servidor.
      await tester.pump();
      expect(find.text('Merging…'), findsOneWidget);
      // El «Merge» que queda es el de la pantalla 03, detrás de la hoja.
      expect(find.text('Merge'), findsOneWidget);
      expect(tester.widget<TextField>(find.byType(TextField)).enabled, isFalse);

      // «Cancel» y un segundo toque no hacen nada.
      await tester.tap(find.text('Cancel'));
      await tester.tap(find.text('Merging…'));
      await tester.pump();
      expect(find.text('Merge these tracks?'), findsOneWidget);
      expect(repo.mergeCalls, hasLength(1));

      gate.complete();
      await tester.pumpAndSettle();
      expect(find.text('Merge these tracks?'), findsNothing);
    });

    testWidgets('el merge sale bien: vuelve a 02 y recarga la lista', (
      tester,
    ) async {
      final _Repo repo = _repo();
      await _openConfirm(tester, repo);
      final int before = repo.pageFetches;
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();
      expect(repo.pageFetches, greaterThan(before));
      expect(find.text('Duplicates'), findsOneWidget);
      expect(find.text('Merge these tracks?'), findsNothing);
    });

    testWidgets('05a · el aviso «Merged into» ofrece «Undo» que deshace', (
      tester,
    ) async {
      final _Repo repo = _repo();
      await _openConfirm(tester, repo);
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();

      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(find.byType(AdminDuplicatesView)),
      );
      final ToastState toast = container.read(toastControllerProvider);
      expect(toast.message, 'Merged into $_title');
      expect(toast.actions.map((ToastAction a) => a.label), <String>['Undo']);

      final int before = repo.pageFetches;
      toast.actions.single.onPressed();
      await tester.pumpAndSettle();

      expect(repo.undoCalls, <String>['m1']);
      expect(container.read(toastControllerProvider).message, 'Merge undone');
      expect(repo.pageFetches, greaterThan(before));
    });

    testWidgets('05a · si el «Undo» del aviso da 409, dice la razón', (
      tester,
    ) async {
      final _Repo repo = _repo()
        ..undoResult = const MergeUndoBlocked(MergeUndoBlock.audioChanged);
      await _openConfirm(tester, repo);
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();

      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(find.byType(AdminDuplicatesView)),
      );
      container.read(toastControllerProvider).actions.single.onPressed();
      await tester.pumpAndSettle();

      expect(
        container.read(toastControllerProvider).message,
        "Couldn't undo: «$_title» has new audio since the merge.",
      );
    });
  });

  group('06 · errores del merge', () {
    testWidgets('merge.stale: vuelve a 02 refrescada con su aviso', (
      tester,
    ) async {
      final _Repo repo = _repo()
        ..mergeResult = const MergeFailed(MergeFailure.stale);
      await _openConfirm(tester, repo);
      final int before = repo.pageFetches;
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();

      expect(repo.pageFetches, greaterThan(before));
      expect(find.text('Duplicates'), findsOneWidget);
      expect(
        _text('This pair changed while you were looking.'),
        findsOneWidget,
      );
      expect(find.text('Merge these tracks?'), findsNothing);
    });

    testWidgets('merge.busy: aviso y el merge sigue disponible', (
      tester,
    ) async {
      final _Repo repo = _repo()
        ..mergeResult = const MergeFailed(MergeFailure.busy);
      await _openConfirm(tester, repo);
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();

      expect(_text('Melora is busy with these tracks.'), findsOneWidget);
      expect(_text('Try again in a moment.'), findsOneWidget);
      expect(find.text('Merge'), findsWidgets);
      expect(find.text('Merging…'), findsNothing);

      // Se puede volver a intentar.
      repo.mergeResult = const MergeDone(
        mergeId: 'm',
        survivorId: '',
        audioOutcome: MergeAudioOutcome.none,
        downloadCancelled: false,
      );
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();
      expect(repo.mergeCalls, hasLength(2));
      expect(find.text('Merge these tracks?'), findsNothing);
    });

    testWidgets('merge.conflict: «Couldn\'t merge. Nothing was changed.»', (
      tester,
    ) async {
      final _Repo repo = _repo()
        ..mergeResult = const MergeFailed(MergeFailure.conflict);
      await _openConfirm(tester, repo);
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();

      expect(_text("Couldn't merge."), findsOneWidget);
      expect(_text('Nothing was changed.'), findsOneWidget);
      expect(find.text('Merge'), findsWidgets);
    });

    testWidgets('red o 5xx: el mismo aviso y el botón vuelve a «Merge»', (
      tester,
    ) async {
      final _Repo repo = _repo()
        ..mergeResult = const MergeFailed(MergeFailure.other);
      await _openConfirm(tester, repo);
      await tester.tap(find.text('Merge').last);
      await tester.pumpAndSettle();

      expect(_text("Couldn't merge."), findsOneWidget);
      expect(find.text('Merging…'), findsNothing);
      expect(find.text('Cancel'), findsOneWidget);
    });

    testWidgets('la vista previa dice 404: vuelve a 02 con el par marcado', (
      tester,
    ) async {
      final _Repo repo = _repo()..previewOverride = const MergePreviewGone();
      await _openCompare(tester, repo);
      expect(find.text('Duplicates'), findsOneWidget);
      expect(_text('This pair changed.'), findsWidgets);
    });

    testWidgets('la vista previa falla: error con «Try again»', (tester) async {
      final _Repo repo = _repo()..previewOverride = const MergePreviewFailure();
      await _openCompare(tester, repo);
      expect(_text("Couldn't load the comparison."), findsOneWidget);
      repo.previewOverride = null;
      await tester.tap(find.text('Try again'));
      await tester.pumpAndSettle();
      expect(find.text('Keeps'), findsOneWidget);
    });
  });
}
