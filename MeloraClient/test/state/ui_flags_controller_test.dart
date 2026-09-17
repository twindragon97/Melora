// Pruebas de `UiFlagsController` (bloque B3a): fijar y limpiar cada
// interruptor del panel `M0 demo states`, y `resetAll`.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/ui_flags_controller.dart';

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  UiFlagsController controller() =>
      container.read(uiFlagsControllerProvider.notifier);

  test('el estado inicial no fuerza nada', () {
    final UiFlagsState state = container.read(uiFlagsControllerProvider);
    expect(state.forcedRole, isNull);
    expect(state.forcedLastFmState, isNull);
    expect(state.forcedReadiness, isNull);
    expect(state.forcedConnectionPhase, isNull);
    expect(state.homeState, SectionLoadState.normal);
    expect(state.searchState, SectionLoadState.normal);
    expect(state.libraryState, SectionLoadState.normal);
    expect(state.downloadsState, SectionLoadState.normal);
  });

  test('fijar y limpiar el rol forzado', () {
    controller().setForcedRole(Role.listener);
    expect(
      container.read(uiFlagsControllerProvider).forcedRole,
      Role.listener,
    );

    controller().clearForcedRole();
    expect(container.read(uiFlagsControllerProvider).forcedRole, isNull);
  });

  test('fijar y limpiar el estado de Last.fm forzado', () {
    controller().setForcedLastFmState(LastFmLinkState.linking);
    expect(
      container.read(uiFlagsControllerProvider).forcedLastFmState,
      LastFmLinkState.linking,
    );

    controller().clearForcedLastFmState();
    expect(
      container.read(uiFlagsControllerProvider).forcedLastFmState,
      isNull,
    );
  });

  test('fijar y limpiar la disponibilidad de personalización forzada', () {
    controller().setForcedReadiness(PersonalizationReadiness.warming);
    expect(
      container.read(uiFlagsControllerProvider).forcedReadiness,
      PersonalizationReadiness.warming,
    );

    controller().clearForcedReadiness();
    expect(
      container.read(uiFlagsControllerProvider).forcedReadiness,
      isNull,
    );
  });

  test('fijar y limpiar la fase de conexión forzada', () {
    controller().setForcedConnectionPhase(ConnectionPhase.incompatible);
    expect(
      container.read(uiFlagsControllerProvider).forcedConnectionPhase,
      ConnectionPhase.incompatible,
    );

    controller().clearForcedConnectionPhase();
    expect(
      container.read(uiFlagsControllerProvider).forcedConnectionPhase,
      isNull,
    );
  });

  test('fijar el estado de cada sección de forma independiente', () {
    controller().setHomeState(SectionLoadState.loading);
    controller().setSearchState(SectionLoadState.empty);
    controller().setLibraryState(SectionLoadState.error);
    controller().setDownloadsState(SectionLoadState.loading);

    final UiFlagsState state = container.read(uiFlagsControllerProvider);
    expect(state.homeState, SectionLoadState.loading);
    expect(state.searchState, SectionLoadState.empty);
    expect(state.libraryState, SectionLoadState.error);
    expect(state.downloadsState, SectionLoadState.loading);
  });

  test('resetAll limpia todos los interruptores a la vez', () {
    controller().setForcedRole(Role.admin);
    controller().setForcedLastFmState(LastFmLinkState.error);
    controller().setForcedReadiness(PersonalizationReadiness.ready);
    controller().setForcedConnectionPhase(ConnectionPhase.serverError);
    controller().setHomeState(SectionLoadState.error);
    controller().setSearchState(SectionLoadState.loading);
    controller().setLibraryState(SectionLoadState.empty);
    controller().setDownloadsState(SectionLoadState.error);

    controller().resetAll();

    expect(container.read(uiFlagsControllerProvider), const UiFlagsState());
  });
}
