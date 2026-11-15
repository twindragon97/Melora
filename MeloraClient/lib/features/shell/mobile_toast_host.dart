/// Anfitrión del toast móvil (M:L847-852), montado una sola vez por encima
/// del `Navigator` de la app.
///
/// Antes lo pintaba `MobileShell`, y cualquier ruta montada fuera del shell
/// (editor de playlist, reproductor, cola, importación de Spotify) lo dejaba
/// tapado: el toast se emitía y el usuario no lo veía, incluidos los de error.
/// Aquí vive por encima de todas las rutas, así que las cubre por
/// construcción; `MobileShell` ya no lo dibuja, para que no salga dos veces.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../state/download_completion_toast.dart';
import '../../state/toast_controller.dart';
import '../../ui/toast_actions_row.dart';

/// Distancia al borde inferior útil: encima de la barra de navegación (74) y
/// del mini-player. Es la misma dentro y fuera del shell; fuera no hay barra,
/// pero se conserva el margen para que el toast no cambie de sitio al navegar.
const double mobileToastBottomOffset = 158;

class MobileToastHost extends ConsumerWidget {
  const MobileToastHost({required this.child, super.key});

  /// El `Navigator` de la app.
  final Widget child;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final ToastState toast = ref.watch(toastControllerProvider);
    ref.watch(downloadCompletionToastsProvider);
    // Con el teclado abierto, el `Scaffold` del shell encoge su cuerpo y el
    // toast quedaba 158 px por encima del teclado; aquí, que no está dentro
    // de ningún `Scaffold`, hay que sumar ese inset a mano para ir al mismo
    // sitio.
    final double keyboardInset = MediaQuery.viewInsetsOf(context).bottom;
    final double bottomInset = MediaQuery.paddingOf(context).bottom;

    return Stack(
      fit: StackFit.expand,
      children: <Widget>[
        child,
        if (toast.message != null)
          Positioned(
            left: 16,
            right: 16,
            bottom: mobileToastBottomOffset + bottomInset + keyboardInset,
            // Sin un `Material` por encima, el texto heredaría el estilo de
            // error de `WidgetsApp` (subrayado amarillo); dentro del shell
            // se lo daba el `Scaffold`.
            //
            // Sin tocar: el toast queda por encima de hojas y diálogos, y si
            // recibiera toques taparía lo que haya debajo (la fila Delete de
            // una hoja, por ejemplo).
            // Región viva: el lector de pantalla anuncia cada toast nuevo. No
            // hay animación de entrada que parar con `reduceMotion`.
            //
            // Un toast con acciones sí recibe toques (M20 C5: «Open playlist»).
            child: IgnorePointer(
              ignoring: toast.actions.isEmpty,
              child: Semantics(
                liveRegion: true,
                container: true,
                child: Material(
                  type: MaterialType.transparency,
                  child: _Toast(
                    message: toast.message!,
                    actions: toast.actions,
                  ),
                ),
              ),
            ),
          ),
      ],
    );
  }
}

/// Toast (M:L847-852): tarjeta con un punto de degradado y el mensaje.
class _Toast extends StatelessWidget {
  const _Toast({required this.message, required this.actions});

  final String message;
  final List<ToastAction> actions;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 13),
      decoration: BoxDecoration(
        color: AppColors.surfaceRaised,
        borderRadius: BorderRadius.circular(15),
        border: Border.all(color: const Color(0x14FFFFFF)),
        boxShadow: const <BoxShadow>[
          BoxShadow(
            color: Color(0xF2000000),
            blurRadius: 40,
            offset: Offset(0, 20),
            spreadRadius: -18,
          ),
        ],
      ),
      child: Row(
        children: <Widget>[
          Container(
            width: 8,
            height: 8,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              gradient: AppGradients.badge,
            ),
          ),
          const SizedBox(width: 11),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  message,
                  style: AppTypography.listTitle.copyWith(
                    fontSize: 13.5,
                    height: 1.4,
                  ),
                ),
                if (actions.isNotEmpty) ToastActionsRow(actions: actions),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
