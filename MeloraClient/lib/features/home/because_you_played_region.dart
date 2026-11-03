/// "Because you played X" en móvil y escritorio (M23b C6): hay sección sólo si
/// el servidor manda `because_you_played`. Comportamiento común de
/// [HomeRecommendationsRegion]; la disposición la pone cada shell.
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_gradients.dart';
import '../../data/api/mixes_repository.dart' show BecauseYouPlayed;
import '../../ui/strings/app_strings.dart';
import 'home_recommendations_region.dart';

class BecauseYouPlayedRegion extends StatelessWidget {
  const BecauseYouPlayedRegion({required this.builder, super.key});

  final Widget Function(BuildContext context, BecauseYouPlayed section) builder;

  @override
  Widget build(BuildContext context) {
    return HomeRecommendationsRegion<BecauseYouPlayed>(
      name: 'becauseYouPlayed',
      select: (ref, recommendations) {
        final BecauseYouPlayed? section = recommendations?.becauseYouPlayed;
        return section == null || section.albums.isEmpty ? null : section;
      },
      builder: builder,
    );
  }
}

/// Año del álbum bajo el título; sin fecha no se inventa nada (D-32).
String albumYearSubtitle(DateTime? releaseDate) =>
    releaseDate?.year.toString() ?? '';

/// Insignia "New" (M:L185). El servidor la manda sólo durante 7 días desde que
/// cambió X, así que quien la pinta decide con `is_new`.
class NewBadge extends StatelessWidget {
  const NewBadge({super.key});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
      decoration: BoxDecoration(
        gradient: AppGradients.newBadge,
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(
        AppStrings.homeNewBadge.toUpperCase(),
        style: const TextStyle(
          fontSize: 9.5,
          fontWeight: FontWeight.w800,
          letterSpacing: 1.1,
          color: Colors.white,
        ),
      ),
    );
  }
}

/// Animación `rise` del prototipo (M:L21): 0,5 s, sube 10 px mientras aparece.
/// Con «reducir movimiento» no anima.
class RiseIn extends StatelessWidget {
  const RiseIn({required this.child, super.key});

  final Widget child;

  static const Duration duration = Duration(milliseconds: 500);

  @override
  Widget build(BuildContext context) {
    if (shouldReduceMotion(context)) {
      return child;
    }
    return TweenAnimationBuilder<double>(
      tween: Tween<double>(begin: 0, end: 1),
      duration: duration,
      curve: Curves.ease,
      child: child,
      builder: (BuildContext context, double progress, Widget? child) =>
          Opacity(
            opacity: progress,
            child: Transform.translate(
              offset: Offset(0, 10 * (1 - progress)),
              child: child,
            ),
          ),
    );
  }
}
