// «Compare», «Merge these tracks?» y los errores en
// escritorio. Las vistas previas salen de `fromJson` sobre la forma exacta de
// `GET .../merge-preview`; el servidor calcula `audio_outcome` y
// `cancels_download` y el cliente los enseña. Los dobles devuelven lo que
// quieren, **a propósito en contradicción con los estados de audio de las
// columnas**: si el cliente derivara el resultado, estas pruebas se pondrían
// rojas.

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

Map<String, dynamic> _summary(int n, String title) => <String, dynamic>{
  'id': _id(n),
  'title': title,
  'artist_name': 'Avantasia',
  'duration_ms': 264000,
  'artwork': null,
};

DuplicatePair _pair(int low, String title) => DuplicatePair.fromJson(
  <String, dynamic>{
    'pair_key': '${_id(low)}:${_id(low + 1)}',
    'a': _summary(low, title),
    'b': _summary(low + 1, title),
    'signals': <Map<String, dynamic>>[
      <String, dynamic>{'kind': 'same_title_artist', 'duration_delta_ms': 1000},
    ],
  },
);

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
  String title = _title,
}) => <String, dynamic>{
  'id': _id(n),
  'title': title,
  'artist_name': 'Avantasia',
  'featured': <String>[],
  'artwork': null,
  'duration_ms': ms,
  'version_type': type,
  'version_label': label,
  'explicitness': 'unknown',
  'albums': <Map<String, dynamic>>[
    for (final String album in albums)
      <String, dynamic>{'id': _id(900 + n), 'title': album},
  ],
  'video_id': videoId,
  'audio_state': audio,
  'created_at': '2026-03-12T10:00:00+00:00',
  'liked_by_count': 7,
  'owner_display_name': 'Zed Listener',
};

class _Repo implements AdminDuplicatesRepository {
  final List<DuplicatePair> pairs = <DuplicatePair>[_pair(1, _title)];
  bool suggestHigher = true;
  String outcome = 'none';
  bool cancels = false;
  List<String> warnings = <String>[];
  Map<int, Map<String, dynamic>> details = <int, Map<String, dynamic>>{
    for (int n = 1; n <= 8; n++) n: _detail(n),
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
  final List<String> dismissed = <String>[];
  int pageFetches = 0;

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    pageFetches++;
    return DuplicatesPageLoaded(
      pairs: pairs,
      nextCursor: null,
      total: pairs.length,
    );
  }

  // La pestaña Artists del segmento también se lee; estas pruebas son de
  // pistas, así que no hay candidatos de artistas.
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
  Future<MergePreviewResult> fetchTrackMergePreview({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
  }) async {
    final int absorbed = int.parse(absorbedId.split('-').last);
    final int survivor = int.parse(survivorId.split('-').last);
    previewCalls.add('$absorbed>$survivor');
    // La propuesta es siempre del par que se mira.
    final int suggestion = suggestHigher
        ? (absorbed > survivor ? absorbed : survivor)
        : (absorbed < survivor ? absorbed : survivor);
    return MergePreviewLoaded(
      MergePreview.fromJson(<String, dynamic>{
        'absorbed': details[absorbed],
        'survivor': details[survivor],
        'audio_outcome': outcome,
        'cancels_download': cancels,
        'warnings': warnings,
        'blocked': null,
        'suggested_survivor_id': _id(suggestion),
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
  }) async {
    dismissed.add('$aId:$bId');
    return DuplicateChangeResult.done;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => throw UnimplementedError();
}

Future<void> _pumpList(WidgetTester tester, _Repo repo) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(1440, 1000);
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
        home: const Scaffold(body: AdminDuplicatesDesktopView()),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

/// De la tabla al panel de comparación.
Future<void> _openCompare(WidgetTester tester, _Repo repo) async {
  await _pumpList(tester, repo);
  await tester.tap(find.text('Compare').first);
  await tester.pumpAndSettle();
}

/// Del panel de comparación al diálogo de confirmación.
Future<void> _openConfirm(WidgetTester tester, _Repo repo) async {
  await _openCompare(tester, repo);
  await tester.tap(find.text('Merge'));
  await tester.pumpAndSettle();
}

Finder _text(String fragment) => find.textContaining(fragment);

/// El botón «Merge» del diálogo (el último con ese texto).
Finder get _dialogMerge => find.text('Merge').last;

void main() {
  group('D03 · panel de comparar', () {
    testWidgets('se abre a la derecha sin cambiar de pantalla', (tester) async {
      final _Repo repo = _Repo()
        ..details[1] = _detail(1, audio: 'available', videoId: 'dQ4xK7a9Lm2')
        ..details[2] = _detail(2, albums: <String>['Lost in Space Part II']);
      await _openCompare(tester, repo);

      // La lista compacta sigue a la izquierda; el panel, a su lado.
      expect(find.text('PAIRS'), findsOneWidget);
      expect(find.text('Duplicates'), findsWidgets);
      expect(find.text('Keep this one'), findsNWidgets(2));
      expect(find.text('DURATION'), findsNWidgets(2));
      expect(find.text('4:24'), findsNWidgets(2));
      expect(find.text('Video: dQ4xK7a9Lm2'), findsOneWidget);
      expect(find.text('No recording'), findsOneWidget);
      expect(find.text('Lost in Space Part II'), findsOneWidget);
      expect(find.text('Added 12 Mar 2026'), findsNWidgets(2));
      // Solo catálogo: nada de cuentas.
      expect(_text('Zed Listener'), findsNothing);
      expect(find.text('7'), findsNothing);
      expect(_text('liked'), findsNothing);
    });

    testWidgets('la propuesta del servidor queda marcada y se puede cambiar', (
      tester,
    ) async {
      final _Repo repo = _Repo();
      await _openCompare(tester, repo);
      expect(repo.previewCalls, <String>['1>2']);
      final double centre = tester.getCenter(find.text('PAIRS')).dx + 600;
      expect(find.text('✓ Keeps'), findsOneWidget);
      expect(tester.getTopLeft(find.text('✓ Keeps')).dx, greaterThan(centre));

      // Marcar la otra columna: la marca cambia y se vuelve a pedir la vista
      // previa en la dirección contraria, no se invierte a mano.
      await tester.tap(find.text('Keep this one').first);
      await tester.pumpAndSettle();
      expect(repo.previewCalls, <String>['1>2', '2>1']);
      expect(find.text('✓ Keeps'), findsOneWidget);
      expect(tester.getTopLeft(find.text('✓ Keeps')).dx, lessThan(centre));
    });

    testWidgets('alternar los lados vuelve a pedir la vista previa, no reusa '
        'una vieja', (tester) async {
      final _Repo repo = _Repo();
      await _openCompare(tester, repo);
      await tester.tap(find.text('Keep this one').first);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Keep this one').last);
      await tester.pumpAndSettle();
      expect(repo.previewCalls, <String>['1>2', '2>1', '1>2']);
    });

    testWidgets('los dos avisos salen de `warnings` del servidor', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..warnings = <String>['duration_over_3s', 'variant_differs']
        ..details[1] = _detail(1, ms: 406000)
        ..details[2] = _detail(2, ms: 415000, label: 'Remastered');
      await _openCompare(tester, repo);
      expect(_text('Duration differs by 0:09.'), findsOneWidget);
      expect(_text('Different version tags'), findsOneWidget);
      expect(find.text('Original · Remastered'), findsOneWidget);
    });

    testWidgets('«Not a duplicate» descarta el par y cierra el panel', (
      tester,
    ) async {
      final _Repo repo = _Repo();
      await _openCompare(tester, repo);
      await tester.tap(find.text('Not a duplicate').last);
      await tester.pump();
      expect(repo.dismissed, hasLength(1));
      expect(find.text('Keep this one'), findsNothing);
    });

    testWidgets('cada par tiene su propio panel y su propia vista previa', (
      tester,
    ) async {
      final _Repo repo = _Repo();
      repo.pairs.add(_pair(3, 'Kashmir'));
      repo.details[3] = _detail(3, title: 'Kashmir');
      repo.details[4] = _detail(4, title: 'Kashmir');
      await _openCompare(tester, repo);
      expect(repo.previewCalls, <String>['1>2']);
      await tester.tap(find.text('Kashmir').first);
      await tester.pumpAndSettle();
      expect(repo.previewCalls.last, '3>4');
      expect(find.text('Keep this one'), findsNWidgets(2));
    });
  });

  group('D04 · confirmar', () {
    testWidgets('el audio se enseña como lo calcula el servidor', (
      tester,
    ) async {
      // Las dos columnas dicen «No audio»; el servidor dice que se queda con
      // el audio del otro: se pinta lo del servidor.
      final _Repo repo = _Repo()..outcome = 'take_absorbed';
      await _openConfirm(tester, repo);
      expect(
        find.text('The kept track takes the audio of the other one.'),
        findsOneWidget,
      );
      expect(find.text('The kept track keeps its audio.'), findsNothing);
      expect(find.text('Neither track has audio.'), findsNothing);
    });

    testWidgets('«keeps its audio» aunque ninguna columna tenga audio', (
      tester,
    ) async {
      final _Repo repo = _Repo()..outcome = 'keep_survivor';
      await _openConfirm(tester, repo);
      expect(find.text('The kept track keeps its audio.'), findsOneWidget);
    });

    testWidgets('«Neither» aunque las dos columnas tengan audio', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..outcome = 'none'
        ..details[1] = _detail(1, audio: 'available')
        ..details[2] = _detail(2, audio: 'available');
      await _openConfirm(tester, repo);
      expect(find.text('Neither track has audio.'), findsOneWidget);
      expect(_text('(added 12 Mar 2026, Audio available)'), findsOneWidget);
    });

    testWidgets('el aviso de descarga solo sale si el servidor lo dice', (
      tester,
    ) async {
      // `cancels_download` sin ninguna descarga en las columnas.
      final _Repo repo = _Repo()..cancels = true;
      await _openConfirm(tester, repo);
      expect(
        _text('The download of the track that is merged will be cancelled.'),
        findsOneWidget,
      );
      expect(_text('A cancelled download is not restarted'), findsOneWidget);
    });

    testWidgets('con una descarga en curso pero sin `cancels_download`, no', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..cancels = false
        ..details[1] = _detail(1, audio: 'downloading');
      await _openConfirm(tester, repo);
      expect(_text('will be cancelled'), findsNothing);
      expect(_text('A cancelled download is not restarted'), findsNothing);
      expect(_text('You can undo this from Merge history.'), findsOneWidget);
    });

    testWidgets('«Reason» de 500 caracteres pasa', (tester) async {
      final _Repo repo = _Repo();
      await _openConfirm(tester, repo);
      await tester.enterText(find.byType(TextField), 'a' * 500);
      await tester.pump();
      expect(_text("can't be longer than 500"), findsNothing);
      expect(
        find.text("Up to 500 characters. Don't write personal data."),
        findsOneWidget,
      );
      await tester.tap(_dialogMerge);
      await tester.pumpAndSettle();
      expect(repo.reasons, <String?>['a' * 500]);
    });

    testWidgets('«Reason» de 501 no pasa y Merge queda deshabilitado', (
      tester,
    ) async {
      final _Repo repo = _Repo();
      await _openConfirm(tester, repo);
      await tester.enterText(find.byType(TextField), 'a' * 501);
      await tester.pump();
      expect(
        find.text("The reason can't be longer than 500 characters."),
        findsOneWidget,
      );
      await tester.tap(_dialogMerge);
      await tester.pumpAndSettle();
      expect(repo.mergeCalls, isEmpty);
    });

    testWidgets('«Merging…» en el acto y el resto deshabilitado', (
      tester,
    ) async {
      final _Repo repo = _Repo()..mergeGate = Completer<void>();
      await _openConfirm(tester, repo);
      await tester.tap(_dialogMerge);
      await tester.pump(); // un solo cuadro: ≤ 100 ms
      expect(find.text('Merging…'), findsOneWidget);
      // Solo queda el «Merge» del panel de detrás.
      expect(find.text('Merge'), findsOneWidget);
      // «Cancel» no responde mientras va.
      await tester.tap(find.text('Cancel'));
      await tester.pump();
      expect(find.text('Merging…'), findsOneWidget);
      // Ni el campo ni un segundo pulsar.
      await tester.tap(find.text('Merging…'));
      await tester.pump();
      expect(repo.mergeCalls, hasLength(1));

      repo.mergeGate!.complete();
      await tester.pumpAndSettle();
      expect(find.text('Merging…'), findsNothing);
      // El par salió: la tabla vuelve.
      expect(find.text('Keep this one'), findsNothing);
    });
  });

  group('D06 · errores del merge', () {
    testWidgets('`stale`: «Couldn\'t merge» y «Refresh the list» recarga', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..mergeResult = const MergeFailed(MergeFailure.stale);
      await _openConfirm(tester, repo);
      final int before = repo.pageFetches;
      await tester.tap(_dialogMerge);
      await tester.pumpAndSettle();
      expect(find.text("Couldn't merge"), findsOneWidget);
      expect(
        _text('This pair changed while you were looking. Refresh.'),
        findsOneWidget,
      );
      await tester.tap(find.text('Refresh the list'));
      await tester.pumpAndSettle();
      expect(repo.pageFetches, greaterThan(before));
      expect(find.text("Couldn't merge"), findsNothing);
    });

    testWidgets('`busy`: el aviso se queda y «Merge» sigue disponible', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..mergeResult = const MergeFailed(MergeFailure.busy);
      await _openConfirm(tester, repo);
      await tester.tap(_dialogMerge);
      await tester.pumpAndSettle();
      expect(
        _text('Melora is busy with these tracks. Try again in a moment.'),
        findsOneWidget,
      );
      // Pasa el tiempo y el aviso sigue ahí.
      await tester.pump(const Duration(seconds: 30));
      expect(_text('Melora is busy'), findsOneWidget);
      await tester.tap(_dialogMerge);
      await tester.pumpAndSettle();
      expect(repo.mergeCalls, hasLength(2));
    });

    testWidgets('`conflict`: «Couldn\'t merge. Nothing was changed.»', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..mergeResult = const MergeFailed(MergeFailure.conflict);
      await _openConfirm(tester, repo);
      await tester.tap(_dialogMerge);
      await tester.pumpAndSettle();
      expect(_text("Couldn't merge. Nothing was changed."), findsOneWidget);
      expect(find.text('Merge'), findsWidgets);
    });
  });
}
