/// Mismo servidor: esquema, host y puerto. `Uri` ya normaliza mayúsculas y da
/// el puerto por defecto. Es la única comparación de origen del cliente: la usan
/// el interceptor de sesión (para no enviar el Bearer a otro servidor) y el
/// filtro de URL de carátulas, y no deben divergir.
bool isSameServerOrigin(Uri a, Uri b) =>
    a.scheme == b.scheme && a.host == b.host && a.port == b.port;
