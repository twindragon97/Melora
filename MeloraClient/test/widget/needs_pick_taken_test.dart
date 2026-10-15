// C8 (M7, ADR-0020 §4.1.6): la versión que ya es de otra pista no se elige.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/features/downloads/needs_pick_screen.dart';
import 'package:melora_client/state/needs_pick_controller.dart';

final List<String?> _chosen = <String?>[];

MatchCandidateResponse _discarded(String videoId, String reason) {
  return MatchCandidateResponse(
    videoId: videoId,
    title: 'Titulo $videoId',
    artists: const <String>['Manu Chao'],
    albumTitle: 'Clandestino',
    durationSeconds: 185,
    isOfficialAudio: false,
    band: MatchBand.medium,
    degradations: const <String>[],
    discardReason: reason,
  );
}

class _Controller extends NeedsPickController {
  @override
  NeedsPickState build() {
    return const NeedsPickState.initial().copyWith(
      status: NeedsPickStatus.needsChoice,
      trackId: 't1',
      resolutionId: 'r1',
      targetTitle: 'Clandestino',
      candidates: <MatchCandidateResponse>[_discarded('aaaaaaaaaaa', '')],
      discarded: <MatchCandidateResponse>[
        _discarded('takentaken1', 'taken_by_other_track'),
        _discarded('filterfilt1', 'title_mismatch'),
      ],
    );
  }

  @override
  Future<bool> choose(String? videoId) async {
    _chosen.add(videoId);
    return false;
  }
}

Future<void> _open(WidgetTester tester) async {
  _chosen.clear();
  late BuildContext pageContext;
  late WidgetRef pageRef;
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        needsPickControllerProvider.overrideWith(_Controller.new),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: Consumer(
          builder: (BuildContext context, WidgetRef ref, Widget? _) {
            pageContext = context;
            pageRef = ref;
            return const Scaffold(body: Text('PAGE'));
          },
        ),
      ),
    ),
  );
  showNeedsPickSheet(pageContext, pageRef, 't1', variantKey: 'variant-t1');
  await tester.pumpAndSettle();
  await tester.tap(find.textContaining('rejected version'));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('taken_by_other_track: texto propio y tocarla no elige', (
    WidgetTester tester,
  ) async {
    await _open(tester);

    expect(
      find.text('Already used by another song on this server'),
      findsOneWidget,
    );
    expect(find.text("Rejected by Melora's filters"), findsNothing);

    final Finder row = find.ancestor(
      of: find.text('Titulo takentaken1'),
      matching: find.byType(InkWell),
    );
    expect(row, findsOneWidget);
    expect(tester.widget<InkWell>(row).onTap, isNull);

    await tester.tap(find.text('Titulo takentaken1'));
    await tester.pumpAndSettle();
    expect(_chosen, isEmpty);
  });

  testWidgets('un motivo de filtro sigue siendo elegible (CR-2)', (
    WidgetTester tester,
  ) async {
    await _open(tester);

    await tester.tap(find.text('Titulo filterfilt1'));
    await tester.pumpAndSettle();
    expect(_chosen, <String?>['filterfilt1']);
    // El rechazo del stub saca un aviso con temporizador.
    await tester.pump(const Duration(seconds: 3));
  });
}
