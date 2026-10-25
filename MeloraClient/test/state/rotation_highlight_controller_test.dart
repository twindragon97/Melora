// M15 V2: el resaltado de una rotacion se apaga con su plazo y tambien al
// cambiar de usuario (como las dos capas optimistas), y su plazo lo gobierna
// optimismSchedulerProvider.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/state/optimism_scheduler.dart';
import 'package:melora_client/state/rotation_highlight.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';

void main() {
  late List<void Function()> elapsed;
  late ProviderContainer container;

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    elapsed = <void Function()>[];
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        optimismSchedulerProvider.overrideWithValue(
          (Duration _, void Function() onElapsed) => elapsed.add(onElapsed),
        ),
      ],
    );
    addTearDown(container.dispose);
    container.listen(rotationHighlightProvider, (_, _) {});
  });

  test('un cambio de usuario quita el resaltado', () {
    container.read(rotationHighlightProvider.notifier).mark('row-1');
    expect(container.read(rotationHighlightProvider), {'row-1'});

    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs('user-b');

    expect(container.read(rotationHighlightProvider), isEmpty);
  });

  test('el plazo de un usuario anterior no apaga el resaltado del nuevo', () {
    final RotationHighlightController highlight = container.read(
      rotationHighlightProvider.notifier,
    );
    highlight.mark('row-1');
    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs('user-b');
    highlight.mark('row-1');

    elapsed.first();

    expect(container.read(rotationHighlightProvider), {'row-1'});
    elapsed.last();
    expect(container.read(rotationHighlightProvider), isEmpty);
  });

  test('el plazo planificado apaga el resaltado', () {
    container.read(rotationHighlightProvider.notifier).mark('row-1');

    elapsed.single();

    expect(container.read(rotationHighlightProvider), isEmpty);
  });
}
