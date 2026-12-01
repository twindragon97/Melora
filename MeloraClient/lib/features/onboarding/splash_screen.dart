/// Splash, copiado del prototipo (M:L41-56): logo de 150 px con halo violeta,
/// "Melora" y la tagline, sobre un fondo con resplandor; al pie, 26 barras con
/// degradado que respiran. Pasa sola a "Connect to your server" a los 2,2 s
/// (`AppSpacing.splashDuration`).
library;

import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../domain/session.dart';
import '../../state/session_controller.dart';
import '../../ui/reduced_motion.dart';
import '../../ui/strings/app_strings.dart';
import 'onboarding_widgets.dart';

class SplashScreen extends ConsumerStatefulWidget {
  const SplashScreen({super.key});

  @override
  ConsumerState<SplashScreen> createState() => _SplashScreenState();
}

class _SplashScreenState extends ConsumerState<SplashScreen>
    with SingleTickerProviderStateMixin {
  Timer? _advanceTimer;

  /// Animación `glow` del prototipo: opacidad 0,5 → 0,95 → 0,5 en 1,6 s.
  /// No arranca aquí: [didChangeDependencies] decide si respira o se queda
  /// quieta según «Reduced motion».
  late final AnimationController _glow = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 1600),
  );

  @override
  void initState() {
    super.initState();
    _advanceTimer = Timer(AppSpacing.splashDuration, _advance);
  }

  /// Un `AnimationController` crudo no mira `disableAnimations`, así que se
  /// consulta aquí; también se llama cuando el ajuste cambia con la pantalla
  /// puesta. Quieto, el resplandor se queda en el valor alto (0,95) para que
  /// las barras se lean, no en el extremo apagado.
  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (isReducedMotion(context)) {
      _glow.stop();
      _glow.value = 1;
    } else if (!_glow.isAnimating) {
      _glow.repeat(reverse: true);
    }
  }

  /// `docs/specifications/m4-sessions.md` §8.4: si hay una credencial
  /// guardada, intenta reanudar la sesión antes de decidir pantalla.
  /// [SessionController.resume] no hace nada si no hay nada que reanudar,
  /// así que el destino se decide siempre por la fase final del estado.
  Future<void> _advance() async {
    await ref.read(sessionControllerProvider.notifier).resume();
    if (!mounted) {
      return;
    }
    final ConnectionPhase phase = ref.read(sessionControllerProvider).phase;
    switch (phase) {
      case ConnectionPhase.authenticated:
        context.go(Routes.home);
      case ConnectionPhase.authRequired:
      case ConnectionPhase.serverOk:
        context.go(Routes.login);
      case ConnectionPhase.disconnected:
      case ConnectionPhase.checking:
      case ConnectionPhase.serverError:
      case ConnectionPhase.incompatible:
        context.go(Routes.connect);
    }
  }

  @override
  void dispose() {
    _advanceTimer?.cancel();
    _glow.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    // Sin AppBar, la barra de estado conserva el estilo del arranque nativo
    // (iconos claros) y con la paleta clara el reloj no se lee. En Android
    // `statusBarIconBrightness` es el brillo de los ICONOS: fondo claro, dark.
    final bool isLightPalette =
        AppColors.active.brightness == Brightness.light;
    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: SystemUiOverlayStyle(
        statusBarColor: Colors.transparent,
        statusBarIconBrightness:
            isLightPalette ? Brightness.dark : Brightness.light,
        // iOS: brillo del fondo, el inverso del de los iconos.
        statusBarBrightness: isLightPalette ? Brightness.light : Brightness.dark,
      ),
      child: _buildScaffold(),
    );
  }

  Widget _buildScaffold() {
    return Scaffold(
      backgroundColor: AppColors.app,
      body: DecoratedBox(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: <Color>[AppColors.app, AppColors.splash, AppColors.app],
            stops: <double>[0, 0.6, 1],
          ),
        ),
        child: DecoratedBox(
          decoration: const BoxDecoration(
            gradient: RadialGradient(
              center: Alignment(0, -0.24),
              radius: 0.75,
              colors: <Color>[Color(0x478B3DFF), Color(0x008B3DFF)],
              stops: <double>[0, 0.7],
            ),
          ),
          child: Stack(
            children: <Widget>[
              Center(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    DecoratedBox(
                      decoration: const BoxDecoration(
                        boxShadow: <BoxShadow>[
                          BoxShadow(
                            color: Color(0x5E8B3DFF),
                            blurRadius: 40,
                            offset: Offset(0, 18),
                          ),
                        ],
                      ),
                      child: Image.asset(
                        meloraLogoAsset,
                        width: 150,
                        height: 150,
                      ),
                    ),
                    const SizedBox(height: 26),
                    Text(
                      'Melora',
                      style: AppTypography.display.copyWith(
                        fontSize: 40,
                        height: 1,
                        letterSpacing: -1.4,
                      ),
                    ),
                    const SizedBox(height: 10),
                    Text(
                      AppStrings.splashTagline.toUpperCase(),
                      style: AppTypography.tagline,
                    ),
                  ],
                ),
              ),
              Positioned(
                left: 0,
                right: 0,
                bottom: 96,
                child: FadeTransition(
                  opacity: Tween<double>(begin: 0.5, end: 0.95).animate(_glow),
                  child: const _Bars(),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Las 26 barras del pie: alto `6 + 26·|sen(i·0,8)|` y degradado azul → rosa
/// (M:L1367).
class _Bars extends StatelessWidget {
  const _Bars();

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 34,
      child: Row(
        mainAxisAlignment: MainAxisAlignment.center,
        crossAxisAlignment: CrossAxisAlignment.end,
        children: <Widget>[
          for (int i = 0; i < 26; i++) ...<Widget>[
            if (i > 0) const SizedBox(width: 3),
            Container(
              width: 3,
              height: 6 + (26 * math.sin(i * 0.8).abs()).roundToDouble(),
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(2),
                gradient: LinearGradient(
                  begin: Alignment.topCenter,
                  end: Alignment.bottomCenter,
                  colors: <Color>[AppColors.blue, AppColors.pink],
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
