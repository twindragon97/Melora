/// Los estados de carga/fallo que comparten las dos pantallas de detalle del
/// catálogo real (`catalog_artist_screen.dart`, `catalog_album_screen.dart`,
/// M6 §6.2, §7 paso 7): vive aquí una sola vez para que ninguna de las dos
/// pueda dibujar el mismo fallo de forma distinta.
///
/// `CatalogDetailStatus` no tiene un `empty` propio (`server_catalog_
/// controller.dart`: un `200` siempre trae el recurso pedido; su ausencia es
/// `404`). Por eso solo hay tres vistas aquí: cargando, fallo (que a su vez
/// distingue "no encontrado" de "servidor no disponible") y ninguna para
/// "cargado" -- esa la dibuja cada pantalla con `DetailScaffold`.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/catalog_result.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/loading_state.dart';
import '../../ui/strings/app_strings.dart';

/// Pantalla completa mientras llega `GET /api/v1/artists/{id}` o
/// `GET /api/v1/albums/{id}`.
class CatalogDetailLoadingView extends StatelessWidget {
  const CatalogDetailLoadingView({super.key});

  @override
  Widget build(BuildContext context) {
    return const Scaffold(
      backgroundColor: AppColors.app,
      body: Center(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: LoadingState(lineCount: 6),
        ),
      ),
    );
  }
}

/// Pantalla completa cuando la petición falló.
///
/// `not_found` (`404`) se dibuja como estado vacío, sin reintento: pedirlo
/// otra vez no va a crear el artista o el álbum. Cualquier otro código
/// (`unavailable`, `invalid_response`, `network`...) se dibuja como fallo con
/// reintento: son transitorios y sí puede tener sentido pulsar otra vez.
class CatalogDetailFailureView extends ConsumerWidget {
  const CatalogDetailFailureView({
    required this.code,
    required this.notFoundIcon,
    required this.notFoundTitle,
    required this.onRetry,
    super.key,
  });

  final CatalogErrorCode? code;
  final IconData notFoundIcon;
  final String notFoundTitle;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    if (code == CatalogErrorCode.notFound) {
      return Scaffold(
        backgroundColor: AppColors.app,
        body: Center(
          child: EmptyState(icon: notFoundIcon, title: notFoundTitle, shell: shell),
        ),
      );
    }
    return Scaffold(
      backgroundColor: AppColors.app,
      body: Center(
        child: ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.catalogServerUnavailable,
          shell: shell,
          onRetry: onRetry,
        ),
      ),
    );
  }
}
