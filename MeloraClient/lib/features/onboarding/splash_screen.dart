/// Bandeja de arranque (`m0-client-architecture.md` §9.1 #1). Es la única
/// pantalla de relleno del bloque B5 que se implementa de verdad: logo,
/// nombre, tagline, barras animadas y paso automático a `connect` a los
/// 2,2 s (`AppSpacing.splashDuration`).
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../ui/equalizer_bars.dart';
import '../../ui/strings/app_strings.dart';

class SplashScreen extends ConsumerStatefulWidget {
  const SplashScreen({super.key});

  @override
  ConsumerState<SplashScreen> createState() => _SplashScreenState();
}

class _SplashScreenState extends ConsumerState<SplashScreen> {
  Timer? _advanceTimer;

  @override
  void initState() {
    super.initState();
    _advanceTimer = Timer(AppSpacing.splashDuration, () {
      if (mounted) {
        context.go(Routes.connect);
      }
    });
  }

  @override
  void dispose() {
    _advanceTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);

    return Scaffold(
      backgroundColor: AppColors.app,
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Container(
              width: AppSpacing.xxxl * 2,
              height: AppSpacing.xxxl * 2,
              decoration: BoxDecoration(
                gradient: AppGradients.primary(shell),
                borderRadius: BorderRadius.circular(
                  AppSpacing.radiusCardMobileLarge,
                ),
              ),
            ),
            const SizedBox(height: AppSpacing.lg),
            Text(AppStrings.appName, style: AppTypography.screenTitle(shell)),
            const SizedBox(height: AppSpacing.xs),
            const Text(AppStrings.splashTagline, style: AppTypography.body),
            const SizedBox(height: AppSpacing.xl),
            const EqualizerBars(isAnimating: true, color: AppColors.blueLight),
          ],
        ),
      ),
    );
  }
}
