// El historial de la barra de título de escritorio: la única máquina de
// estados de navegación propia de la app. Se rompe en silencio (un "atrás"
// que registra la ubicación a la que llega mata la pila de "adelante"), así
// que aquí se fijan sus reglas.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/routing/desktop_history.dart';

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  DesktopHistoryController history() =>
      container.read(desktopHistoryProvider.notifier);

  DesktopHistoryState state() => container.read(desktopHistoryProvider);

  test('al empezar no se puede ir a ningún lado', () {
    expect(state().current, isNull);
    expect(state().canGoBack, isFalse);
    expect(state().canGoForward, isFalse);
    expect(history().back(), isNull);
    expect(history().forward(), isNull);
  });

  test('registrar ubicaciones permite retroceder por ellas', () {
    history()
      ..recordLocation('/home')
      ..recordLocation('/search')
      ..recordLocation('/library');

    expect(state().current, '/library');
    expect(state().canGoBack, isTrue);
    expect(state().canGoForward, isFalse);

    expect(history().back(), '/search');
    expect(history().back(), '/home');
    expect(state().canGoBack, isFalse);
    expect(history().back(), isNull);
  });

  test('volver atrás y adelante recorre la misma lista', () {
    history()
      ..recordLocation('/home')
      ..recordLocation('/search');

    history().back();
    expect(state().current, '/home');
    expect(state().canGoForward, isTrue);

    expect(history().forward(), '/search');
    expect(state().canGoForward, isFalse);
    expect(history().forward(), isNull);
  });

  test('el "atrás" no se registra como navegación nueva', () {
    // `DesktopShell` llama a `recordLocation` con la ubicación a la que se
    // acaba de llegar, incluida la del propio "atrás". Si eso contara como
    // navegar, se perdería el "adelante".
    history()
      ..recordLocation('/home')
      ..recordLocation('/search');

    final String? target = history().back();
    history().recordLocation(target!);

    expect(state().current, '/home');
    expect(state().canGoForward, isTrue);
    expect(history().forward(), '/search');
  });

  test('navegar después de retroceder corta la rama de adelante', () {
    history()
      ..recordLocation('/home')
      ..recordLocation('/search')
      ..recordLocation('/library');

    // Como en el shell: se retrocede y se registra la ubicación a la que se
    // llega, y solo después se navega a un sitio nuevo.
    history().recordLocation(history().back()!); // -> /search
    history().recordLocation('/downloads');

    expect(state().entries, <String>['/home', '/search', '/downloads']);
    expect(state().current, '/downloads');
    expect(state().canGoForward, isFalse);
  });

  test('replaceCurrent sustituye la entrada y el registro siguiente no la '
      'duplica', () {
    history()
      ..recordLocation('/search')
      ..recordLocation('/catalog/album/a');

    history().replaceCurrent('/external/album/x');
    history().recordLocation('/external/album/x'); // lo que hace el shell

    expect(state().entries, <String>['/search', '/external/album/x']);
    expect(history().back(), '/search');
    expect(history().forward(), '/external/album/x');
  });

  test('replaceCurrent a la entrada anterior quita la actual en vez de '
      'duplicar', () {
    history()
      ..recordLocation('/a')
      ..recordLocation('/external/album/x')
      ..recordLocation('/catalog/album/c');

    history().replaceCurrent('/external/album/x');
    history().recordLocation('/external/album/x'); // lo que hace el shell

    expect(state().entries, <String>['/a', '/external/album/x']);
    expect(state().index, 1);
    expect(history().back(), '/a');
    history().recordLocation('/a');
    expect(history().forward(), '/external/album/x');
    history().recordLocation('/external/album/x');
    // Nada pendiente de suprimir: la siguiente navegación real se registra.
    history().recordLocation('/search');
    expect(state().entries, <String>['/a', '/external/album/x', '/search']);
  });

  test('replaceCurrent sin historial no hace nada', () {
    history().replaceCurrent('/external/album/x');

    expect(state().entries, isEmpty);
  });

  test('invalidar el historial (cierre de sesión) tampoco arrastra la '
      'supresión pendiente de un Atrás', () {
    history()
      ..recordLocation('/a')
      ..recordLocation('/b');
    history().back(); // deja pendiente la supresión del siguiente registro

    container.invalidate(desktopHistoryProvider);
    history().recordLocation('/c');

    expect(state().entries, <String>['/c']);
  });

  test('registrar la misma ubicación dos veces no duplica entradas', () {
    history()
      ..recordLocation('/home')
      ..recordLocation('/home');

    expect(state().entries, <String>['/home']);
    expect(state().canGoBack, isFalse);
  });
}
