// M14 QF4: una fila `queued` con job propio cuenta como "en marcha" (sondeo de
// 2 s); una diferida por cuota o tope diario no (10 s).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/state/server_catalog_controller.dart'
    show trackListItemFromResponse;

import '../support/search_screen_fixtures.dart';

TrackListItem _item(String availability, {Object? acquisitionJob}) {
  final Map<String, dynamic> json = localTrackRowFixture();
  json['availability'] = availability;
  json['available_actions'] = <dynamic>[];
  json.remove('acquisition_job');
  if (acquisitionJob != null) {
    json['acquisition_job'] = acquisitionJob;
  }
  return trackListItemFromResponse(TrackListItemResponse.fromJson(json));
}

void main() {
  test('queued con acquisition_job true cuenta como en marcha (2 s)', () {
    expect(
      hasRunningAcquisitionRows(<TrackListItem>[
        _item('queued', acquisitionJob: true),
      ]),
      isTrue,
    );
  });

  test('queued diferida (acquisition_job false) no cuenta (10 s)', () {
    expect(
      hasRunningAcquisitionRows(<TrackListItem>[
        _item('queued', acquisitionJob: false),
      ]),
      isFalse,
    );
  });

  test('matching y downloading cuentan con o sin job', () {
    expect(
      hasRunningAcquisitionRows(<TrackListItem>[_item('matching')]),
      isTrue,
    );
    expect(
      hasRunningAcquisitionRows(<TrackListItem>[_item('downloading')]),
      isTrue,
    );
  });

  test(
    'acquisition_job true en una fila que no está en curso no la activa',
    () {
      expect(
        hasRunningAcquisitionRows(<TrackListItem>[
          _item('available', acquisitionJob: true),
        ]),
        isFalse,
      );
    },
  );

  test('el parser tolera que falte, que sea null o que no sea booleano', () {
    expect(_item('queued').acquisitionJob, isFalse);
    expect(_item('queued', acquisitionJob: null).acquisitionJob, isFalse);
    expect(_item('queued', acquisitionJob: 'true').acquisitionJob, isFalse);
    expect(_item('queued', acquisitionJob: 1).acquisitionJob, isFalse);
    expect(_item('queued', acquisitionJob: true).acquisitionJob, isTrue);
    expect(_item('queued').availability, Availability.queued);
  });
}
