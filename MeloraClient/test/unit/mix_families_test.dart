// M23c R-c8/R-c9: el orden y la agrupación de las familias de Home, en un solo
// sitio. Los datos pasan por `MixSummary.tryParse` con la forma del servidor.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/features/home/mix_families.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

MixSummary _mix(String id, String kind, {String origin = 'system'}) {
  final MixSummary? mix = MixSummary.tryParse(<String, dynamic>{
    'id': id,
    'kind': kind,
    'slot': 0,
    'generated_at': '2026-11-03T08:00:00Z',
    'item_count': 25,
    'artist_names': <String>['AC/DC'],
    'artwork': <Map<String, dynamic>>[],
    'title': id,
    'origin': origin,
    'is_filling': false,
  });
  return mix!;
}

void main() {
  test('las familias salen en el orden de §7, sea cual sea el de la lista', () {
    final List<MixFamilyRow> rows = homeMixFamilyRows(<MixSummary>[
      _mix('r', 'radio'),
      _mix('g', 'genre'),
      _mix('a', 'artist'),
      _mix('d', 'daily'),
      _mix('x', 'discovery'),
    ]);

    expect(rows.map((MixFamilyRow row) => row.title), <String>[
      AppStrings.homeMadeForYou,
      AppStrings.homeArtistMixes,
      AppStrings.homeGenreMixes,
      AppStrings.homeRecommendedRadios,
    ]);
    expect(rows.first.mixes.map((MixSummary mix) => mix.id), <String>[
      'd',
      'x',
    ]);
  });

  test('las familias vacías no salen', () {
    final List<MixFamilyRow> rows = homeMixFamilyRows(<MixSummary>[
      _mix('r', 'radio'),
    ]);

    expect(rows.map((MixFamilyRow row) => row.title), <String>[
      AppStrings.homeRecommendedRadios,
    ]);
  });

  test('las radios onDemand no salen, ni su familia si solo hay de esas', () {
    final List<MixSummary> mixes = <MixSummary>[
      _mix('r1', 'radio'),
      _mix('r2', 'radio', origin: 'on_demand'),
    ];

    expect(homeMixes(mixes).map((MixSummary mix) => mix.id), <String>['r1']);
    expect(homeMixFamilyRows(<MixSummary>[mixes[1]]), isEmpty);
  });
}
