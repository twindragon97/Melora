import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';

void main() {
  test('tryParse reconoce one_at_a_time y deja el resto como estaba', () {
    expect(
      DownloadQueueWait.tryParse('one_at_a_time'),
      DownloadQueueWait.oneAtATime,
    );
    expect(
      DownloadQueueWait.tryParse('paused_by_you'),
      DownloadQueueWait.pausedByYou,
    );
    expect(
      DownloadQueueWait.tryParse('algo_nuevo'),
      DownloadQueueWait.waitingTurn,
    );
    expect(DownloadQueueWait.tryParse(null), isNull);
  });
}
