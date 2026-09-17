import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';

/// Estado transversal de carga: esqueletos animados, nunca un
/// `CircularProgressIndicator` a pelo en medio de la pantalla.
class LoadingState extends StatefulWidget {
  const LoadingState({this.lineCount = 3, super.key});

  /// Número de líneas de esqueleto a mostrar.
  final int lineCount;

  @override
  State<LoadingState> createState() => _LoadingStateState();
}

class _LoadingStateState extends State<LoadingState>
    with SingleTickerProviderStateMixin {
  late final AnimationController _controller;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(
      vsync: this,
      duration: AppSpacing.skeletonPulseDuration,
    )..repeat(reverse: true);
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.all(AppSpacing.lg),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          for (int i = 0; i < widget.lineCount; i++) ...<Widget>[
            if (i != 0) const SizedBox(height: AppSpacing.sm),
            _skeletonLine(isShort: i.isOdd),
          ],
        ],
      ),
    );
  }

  Widget _skeletonLine({required bool isShort}) {
    return AnimatedBuilder(
      animation: _controller,
      builder: (BuildContext context, Widget? child) {
        final double opacity =
            AppColors.skeletonPulseMinOpacity +
            (AppColors.skeletonPulseMaxOpacity -
                    AppColors.skeletonPulseMinOpacity) *
                _controller.value;
        return Opacity(opacity: opacity, child: child);
      },
      child: FractionallySizedBox(
        alignment: Alignment.centerLeft,
        widthFactor: isShort ? AppSpacing.skeletonShortLineWidthFactor : 1,
        child: Container(
          height: AppSpacing.skeletonLineHeight,
          decoration: BoxDecoration(
            color: AppColors.surfaceRaised,
            borderRadius: BorderRadius.circular(AppSpacing.radiusRowMobile),
          ),
        ),
      ),
    );
  }
}
