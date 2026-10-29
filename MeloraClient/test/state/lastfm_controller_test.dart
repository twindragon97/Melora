// Pruebas de `LastFmController` (bloque B3b): sin vincular, mixes y
// recomendaciones vacíos (D-14); al vincular/desvincular, invalidación
// selectiva de los providers derivados (D-15) observable sin reconstruir
// el `ProviderContainer`; con readiness insuficiente, sin mixes de relleno
// (D-49).

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/state/lastfm_controller.dart';

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  LastFmController controller() =>
      container.read(lastFmControllerProvider.notifier);

  test('sin vincular, mixes y recomendaciones están vacíos', () {
    expect(
      container.read(lastFmControllerProvider).linkState,
      LastFmLinkState.notLinked,
    );
    expect(container.read(personalizedMixesProvider), isEmpty);
    expect(container.read(recommendationsProvider), isEmpty);
  });

  test('al vincular, los providers derivados se invalidan y pasan a tener '
      'contenido sin reconstruir el contenedor', () {
    // Se leen antes de vincular para forzar que el `Provider` calcule y
    // cachee su primer valor (vacío) con el mismo `container` que se usa
    // después: si la invalidación de `LastFmController.completeLinking`
    // no fuera real, esta lectura seguiría devolviendo la vacía cacheada.
    expect(container.read(personalizedMixesProvider), isEmpty);
    expect(container.read(recommendationsProvider), isEmpty);

    controller().completeLinking('joelrocks99');

    expect(
      container.read(lastFmControllerProvider).linkState,
      LastFmLinkState.linked,
    );
    expect(container.read(personalizedMixesProvider), isNotEmpty);
    expect(container.read(recommendationsProvider), isNotEmpty);
  });

  test('al desvincular, los providers derivados vuelven a estar vacíos', () {
    controller().completeLinking('joelrocks99');
    expect(container.read(personalizedMixesProvider), isNotEmpty);

    controller().unlink();

    expect(
      container.read(lastFmControllerProvider).linkState,
      LastFmLinkState.notLinked,
    );
    expect(container.read(personalizedMixesProvider), isEmpty);
    expect(container.read(recommendationsProvider), isEmpty);
  });

  test('vinculado con readiness insuficiente, no se fabrican mixes', () {
    controller().completeLinking('joelrocks99');
    expect(container.read(personalizedMixesProvider), isNotEmpty);

    controller().setReadiness(PersonalizationReadiness.insufficient);

    expect(
      container.read(lastFmControllerProvider).linkState,
      LastFmLinkState.linked,
    );
    expect(container.read(personalizedMixesProvider), isEmpty);
    expect(container.read(recommendationsProvider), isEmpty);
  });

  test('vinculado en warming up, tampoco hay mixes todavía', () {
    controller().completeLinking('joelrocks99');
    controller().setReadiness(PersonalizationReadiness.warming);

    expect(container.read(personalizedMixesProvider), isEmpty);
    expect(container.read(recommendationsProvider), isEmpty);
  });

  test('un intento de vinculación fallido no deja contenido', () {
    controller().startLinking();
    controller().failLinking('Could not verify your Last.fm session.');

    expect(
      container.read(lastFmControllerProvider).linkState,
      LastFmLinkState.authError,
    );
    expect(container.read(personalizedMixesProvider), isEmpty);
    expect(container.read(recommendationsProvider), isEmpty);
  });
}
