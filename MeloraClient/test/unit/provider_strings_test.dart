// M24b R5c: textos de la pantalla Providers que dependen de un valor.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/state/admin_providers_provider.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

void main() {
  test('providersNeedAttention concuerda en singular y plural', () {
    expect(AppStrings.providersNeedAttention(1), '⚠ 1 needs attention');
    expect(AppStrings.providersNeedAttention(2), '⚠ 2 need attention');
  });

  test('lastfmStopProblem desconocido es neutro', () {
    expect(
      AppStrings.lastfmStopProblem('algo_nuevo'),
      'Last.fm stopped this server',
    );
    expect(
      AppStrings.lastfmStopProblem('suspended'),
      'Last.fm suspended this server',
    );
    expect(
      AppStrings.lastfmStopProblem('invalid_key'),
      'Last.fm rejected the key',
    );
  });

  test('providerChipLabel tiene texto propio para cada chip', () {
    for (final ProviderChip chip in ProviderChip.values) {
      expect(AppStrings.providerChipLabel(chip), isNotEmpty);
    }
    expect(AppStrings.providerChipLabel(ProviderChip.configured), 'Configured');
  });
}
