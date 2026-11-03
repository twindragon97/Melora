/// Comportamiento común de "Made for you" en móvil y escritorio (M23b C2/C3):
/// región anunciada, aparición sin animación con «reducir movimiento»,
/// reintento de la primera carga fallida al volver a ver Home y enlace de la
/// atribución de Last.fm. La disposición (carril o rejilla) la pone cada shell.
library;

import 'package:flutter/foundation.dart' show ValueListenable;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_typography.dart';
import '../../data/api/mixes_repository.dart' show MixSummary;
import '../../data/system_browser.dart';
import '../../state/mixes_providers.dart';
import '../../ui/strings/app_strings.dart';

const Duration _mixesAppearDuration = Duration(milliseconds: 250);

/// Dibuja la sección con los [mixes] ya cargados; [openLastFm] abre Last.fm en
/// el navegador del sistema (para el enlace de la cabecera).
typedef MadeForYouBuilder =
    Widget Function(
      BuildContext context,
      List<MixSummary> mixes,
      VoidCallback openLastFm,
    );

/// Sin mixes no se pinta nada (la tarjeta de espera es la de personalización
/// de Home). Si la primera carga falló, la reintenta cada vez que Home vuelve a
/// ser visible; el estado `error` de un `FutureProvider` no se rehace solo.
class MadeForYouRegion extends ConsumerStatefulWidget {
  const MadeForYouRegion({
    required this.mixes,
    required this.builder,
    super.key,
  });

  final List<MixSummary> mixes;
  final MadeForYouBuilder builder;

  @override
  ConsumerState<MadeForYouRegion> createState() => _MadeForYouRegionState();
}

class _MadeForYouRegionState extends ConsumerState<MadeForYouRegion> {
  ValueListenable<TickerModeData>? _isVisible;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final ValueListenable<TickerModeData> next = TickerMode.getValuesNotifier(
      context,
    );
    if (next != _isVisible) {
      _isVisible?.removeListener(_retryWhenVisible);
      _isVisible = next..addListener(_retryWhenVisible);
    }
  }

  @override
  void dispose() {
    _isVisible?.removeListener(_retryWhenVisible);
    super.dispose();
  }

  void _retryWhenVisible() {
    if (!_isVisible!.value.enabled) {
      return;
    }
    // El aviso llega durante la construcción del navegador: invalidar ahí
    // marcaría para reconstruir al `ProviderScope` en plena fase de build.
    Future<void>.microtask(() {
      if (mounted && ref.read(mixesProvider).hasError) {
        ref.invalidate(mixesProvider);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

    // La aparición se anuncia como cambio de región (D-303) y se desvanece,
    // salvo con «reducir movimiento».
    return Semantics(
      key: const ValueKey<String>('madeForYouRegion'),
      container: true,
      liveRegion: true,
      child: AnimatedSwitcher(
        duration: reduceMotion ? Duration.zero : _mixesAppearDuration,
        child: widget.mixes.isEmpty
            ? const SizedBox.shrink(key: ValueKey<String>('noMixes'))
            : KeyedSubtree(
                key: const ValueKey<String>('mixes'),
                child: widget.builder(
                  context,
                  widget.mixes,
                  () => openLastFmSite(context, ref),
                ),
              ),
      ),
    );
  }
}

/// «Powered by Last.fm», subrayado y enlazado; va una vez en la cabecera.
class LastFmAttributionLink extends StatelessWidget {
  const LastFmAttributionLink({required this.onTap, super.key});

  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      link: true,
      child: GestureDetector(
        onTap: onTap,
        child: Text(
          AppStrings.lastFmPoweredBy,
          style: AppTypography.caption.copyWith(
            decoration: TextDecoration.underline,
          ),
        ),
      ),
    );
  }
}

/// Abre Last.fm en el navegador del sistema; si no se puede, lo dice. Lo usan
/// la atribución de Home y la de la página de mix.
Future<void> openLastFmSite(BuildContext context, WidgetRef ref) async {
  final ScaffoldMessengerState messenger = ScaffoldMessenger.of(context);
  final bool isOpened = await ref.read(systemBrowserLauncherProvider)(
    Uri.parse(lastFmUrlPrefix),
  );
  if (!isOpened) {
    messenger
      ..hideCurrentSnackBar()
      ..showSnackBar(
        const SnackBar(content: Text(AppStrings.homeLastFmLinkNotOpened)),
      );
  }
}
