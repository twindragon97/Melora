// X12 (portada a la vista única): una fila en Matching no se cuenta también en
// Queued. El servidor ya la suma dentro de `queued` y el contrato no trae
// `matching`, así que la pantalla lo cuenta de las filas y lo descuenta.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/features/detail/detail_scaffold.dart'
    show StateCountChip;

import '../support/album_page_json.dart';
import '../support/album_screen_harness.dart';
import '../support/fake_album_repository.dart';

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    testWidgets(
      '${shell.name}: la fila en Matching no suma también en Queued',
      (WidgetTester tester) async {
        final Map<String, dynamic> row = albumPageCatalogRow();
        row['availability'] = 'matching';
        (row['track'] as Map<String, dynamic>)['availability'] = 'matching';
        final Map<String, dynamic> json = albumPageJson(
          items: <Map<String, dynamic>>[row],
          downloadSummary: <String, dynamic>{
            'total': 1,
            'available': 0,
            'downloading': 0,
            'queued': 1,
            'needs_pick': 0,
            'failed': 0,
            'cancelled': 0,
          },
        );
        await pumpAlbumScreen(
          tester,
          shell: shell,
          albums: FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
            'al-1': ExternalPageSuccess<AlbumPage>(AlbumPage.fromJson(json)),
          }),
          albumRef: 'al-1',
        );

        final Map<Availability, int> chips = <Availability, int>{
          for (final StateCountChip chip in tester.widgetList<StateCountChip>(
            find.byType(StateCountChip),
          ))
            chip.availability: chip.count,
        };
        expect(chips, <Availability, int>{Availability.matching: 1});
      },
    );
  }
}
