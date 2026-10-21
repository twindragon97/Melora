import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/downloads/download_row_support.dart';

DownloadListRow _row({
  DownloadRowState rowState = DownloadRowState.downloading,
  String state = 'downloading',
  String? phase,
  int? bytesDone,
  int? bytesTotal,
  double? percent,
}) => DownloadListRow(
  jobId: 'j',
  trackId: 't',
  variantKey: 'default',
  state: state,
  rowState: rowState,
  phase: phase,
  bytesDone: bytesDone,
  bytesTotal: bytesTotal,
  percent: percent,
  speedBps: null,
  etaS: null,
  failureReason: null,
  failureClass: null,
  resolutionId: null,
  externalVideoId: null,
  displaySnapshot: null,
);

void main() {
  group('determinateProgress (D-225)', () {
    test('usa percent de 0 a 100 como fracción', () {
      expect(determinateProgress(_row(percent: 25)), 0.25);
      expect(determinateProgress(_row(percent: 0)), 0.0);
      expect(determinateProgress(_row(percent: 100)), 1.0);
    });

    test('sin percent usa bytesDone / bytesTotal', () {
      expect(determinateProgress(_row(bytesDone: 50, bytesTotal: 200)), 0.25);
    });

    test('bytesDone mayor que bytesTotal se acota a 1', () {
      expect(determinateProgress(_row(bytesDone: 300, bytesTotal: 200)), 1.0);
    });

    test('sin total medible es indeterminada', () {
      expect(determinateProgress(_row()), isNull);
      expect(determinateProgress(_row(bytesDone: 10)), isNull);
      expect(determinateProgress(_row(bytesDone: 10, bytesTotal: 0)), isNull);
      expect(determinateProgress(_row(bytesTotal: 100)), isNull);
    });

    test('percent no finito cae a los bytes o a indeterminada', () {
      expect(determinateProgress(_row(percent: double.nan)), isNull);
      expect(determinateProgress(_row(percent: double.infinity)), isNull);
      expect(
        determinateProgress(
          _row(percent: double.nan, bytesDone: 1, bytesTotal: 4),
        ),
        0.25,
      );
    });

    test('fases sin avance medible son indeterminadas aunque haya percent', () {
      for (final String phase in <String>[
        'probing',
        'postprocessing',
        'ingesting',
      ]) {
        expect(determinateProgress(_row(phase: phase, percent: 80)), isNull);
      }
      expect(determinateProgress(_row(phase: 'fetching', percent: 80)), 0.8);
      expect(
        determinateProgress(_row(state: 'validating', percent: 100)),
        isNull,
      );
      expect(
        determinateProgress(_row(phase: 'validating', percent: 100)),
        isNull,
      );
    });

    test('las filas de listas usan el mismo criterio (I2)', () {
      DownloadProgress listProgress(String? phase, double percent) =>
          downloadProgressOfRow(_row(phase: phase, percent: percent));

      expect(listProgress('postprocessing', 100).determinateFraction, isNull);
      expect(listProgress('fetching', 42).determinateFraction, 0.42);
      expect(
        downloadProgressOfRow(
          _row(state: 'validating', percent: 100),
        ).determinateFraction,
        isNull,
      );
    });

    test('otros estados de fila no tienen barra determinada', () {
      for (final DownloadRowState rowState in DownloadRowState.values) {
        if (rowState == DownloadRowState.downloading) {
          continue;
        }
        expect(
          determinateProgress(_row(rowState: rowState, percent: 50)),
          isNull,
          reason: rowState.name,
        );
      }
    });
  });
}
