/// Guarda la sesión de audio localizada y decide si una nueva búsqueda ha dado
/// otra sesión de verdad, comparando una identidad estable (id del dispositivo
/// + identificador de instancia de la sesión) y no la dirección de memoria del
/// objeto COM: `GetSession` puede devolver un envoltorio nuevo en cada
/// enumeración para la misma sesión.
///
/// Separado de `WindowsSessionVolume` para poder probar la decisión sin COM.
library;

class LocatedSession<T> {
  const LocatedSession({required this.handle, required this.identity});

  final T handle;
  final String identity;
}

class SessionHolder<T> {
  LocatedSession<T>? _current;

  T? get handle => _current?.handle;

  String? get identity => _current?.identity;

  /// Adopta [found] si no había sesión o es otra distinta; devuelve `true`
  /// en ese caso. Si es la misma, libera [found] y devuelve `false`.
  bool replaceIfDifferent(
    LocatedSession<T>? found,
    void Function(T handle) release,
  ) {
    if (found == null) {
      return false;
    }
    final LocatedSession<T>? current = _current;
    if (current != null && current.identity == found.identity) {
      release(found.handle);
      return false;
    }
    if (current != null) {
      release(current.handle);
    }
    _current = found;
    return true;
  }

  void adopt(LocatedSession<T> found) {
    _current = found;
  }

  void clear(void Function(T handle) release) {
    final LocatedSession<T>? current = _current;
    if (current != null) {
      release(current.handle);
    }
    _current = null;
  }
}
