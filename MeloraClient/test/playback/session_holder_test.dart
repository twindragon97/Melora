/// Identidad de la sesión de audio (ADR-0026): sólo una identidad distinta
/// cuenta como cambio de sesión; una dirección de objeto nueva para la misma
/// sesión, no.
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/playback/session_holder.dart';
import 'package:melora_client/playback/session_volume_sync.dart';
import 'package:melora_client/playback/session_volume.dart';

/// Envoltorio nuevo en cada enumeración, como `GetSession`.
class _Wrapper {
  _Wrapper(this.name);

  final String name;
  bool released = false;
}

LocatedSession<_Wrapper> _located(String identity) =>
    LocatedSession<_Wrapper>(handle: _Wrapper(identity), identity: identity);

/// Sesión de sistema simulada sobre [SessionHolder], con la misma lógica de
/// `WindowsSessionVolume.relocate`.
class _HolderBackedSession implements SessionVolume {
  final SessionHolder<_Wrapper> holder = SessionHolder<_Wrapper>();
  LocatedSession<_Wrapper>? next;
  final List<double> applied = <double>[];

  @override
  bool relocate() => holder.replaceIfDifferent(
    next,
    (_Wrapper handle) => handle.released = true,
  );

  @override
  bool apply({required double volume, required bool muted}) {
    if (holder.handle == null) {
      return false;
    }
    applied.add(volume);
    return true;
  }

  @override
  SessionVolumeSnapshot? read() => null;

  @override
  void dispose() {}
}

void main() {
  test('la misma identidad con un envoltorio nuevo no es un cambio y libera '
      'el envoltorio sobrante', () {
    final SessionHolder<_Wrapper> holder = SessionHolder<_Wrapper>();
    holder.adopt(_located('dev1|sess1'));
    final LocatedSession<_Wrapper> again = _located('dev1|sess1');

    final bool changed = holder.replaceIfDifferent(
      again,
      (_Wrapper handle) => handle.released = true,
    );

    expect(changed, isFalse);
    expect(again.handle.released, isTrue);
  });

  test('otra identidad es un cambio y libera la sesión anterior', () {
    final SessionHolder<_Wrapper> holder = SessionHolder<_Wrapper>();
    final LocatedSession<_Wrapper> old = _located('dev1|sess1');
    holder.adopt(old);

    final bool changed = holder.replaceIfDifferent(
      _located('dev2|sess9'),
      (_Wrapper handle) => handle.released = true,
    );

    expect(changed, isTrue);
    expect(old.handle.released, isTrue);
    expect(holder.identity, 'dev2|sess9');
  });

  test('sin sesión guardada, encontrar una la adopta y cuenta como cambio', () {
    final SessionHolder<_Wrapper> holder = SessionHolder<_Wrapper>();

    final bool changed = holder.replaceIfDifferent(
      _located('dev1|sess1'),
      (_Wrapper handle) => handle.released = true,
    );

    expect(changed, isTrue);
    expect(holder.identity, 'dev1|sess1');
  });

  test('no encontrar nada no cambia la sesión guardada', () {
    final SessionHolder<_Wrapper> holder = SessionHolder<_Wrapper>();
    holder.adopt(_located('dev1|sess1'));

    final bool changed = holder.replaceIfDifferent(
      null,
      (_Wrapper handle) => handle.released = true,
    );

    expect(changed, isFalse);
    expect(holder.identity, 'dev1|sess1');
  });

  group('con SessionVolumeSync', () {
    late _HolderBackedSession session;
    late SessionVolumeSync sync;

    setUp(() {
      session = _HolderBackedSession();
      sync = SessionVolumeSync(
        session: session,
        onMixerChanged: (double volume, bool muted) {},
      );
    });

    test('misma identidad en la re-enumeración: no se reaplica el valor', () {
      session.holder.adopt(_located('dev1|sess1'));
      sync.request(volume: 0.7, muted: false);
      session.applied.clear();

      session.next = _located('dev1|sess1');
      sync.relocate();

      expect(session.applied, isEmpty);
    });

    test('identidad distinta: se reaplica el valor deseado', () {
      session.holder.adopt(_located('dev1|sess1'));
      sync.request(volume: 0.7, muted: false);
      session.applied.clear();

      session.next = _located('dev2|sess9');
      sync.relocate();

      expect(session.applied, <double>[0.7]);
    });

    test('sin sesión guardada y encontrada: se adopta y se aplica ya', () {
      sync.request(volume: 0.7, muted: false); // pendiente: no hay sesión
      expect(session.applied, isEmpty);

      session.next = _located('dev1|sess1');
      sync.relocate();

      expect(session.applied, <double>[0.7]);
    });
  });
}
