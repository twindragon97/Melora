/// Identifica la interfaz visual (shell) activa de la aplicación.
///
/// Melora es una única app Flutter con dos shells deliberadamente distintos:
/// móvil y escritorio. Este enum es el único lugar del proyecto donde se
/// declara esa distinción; el resto del código la recibe como parámetro y
/// nunca la deriva mirando `Platform` u otra señal del sistema operativo.
enum MeloraShell { mobile, desktop }
