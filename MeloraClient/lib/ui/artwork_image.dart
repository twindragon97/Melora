import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';
import '../domain/artwork.dart';
import '../domain/server_artwork.dart';
import '../state/artwork_providers.dart';
import '../state/artwork_store.dart';
import 'artwork_provider.dart';
import 'artwork_shimmer.dart';
import 'blurhash_image.dart';
import 'equalizer_bars.dart';

/// Qué brillo lleva la portada encima. El prototipo usa dos intensidades: una
/// para portadas sueltas y otra, algo más suave, para la miniatura de una fila.
enum CoverGloss { none, cover, row }

/// Portada de una pista, álbum, artista o playlist.
///
/// Reproduce el "cover tile" del prototipo: un degradado propio del artista o
/// del álbum, un brillo diagonal encima y dos iniciales en blanco. El prototipo
/// no contiene ninguna imagen, y por decisión del owner (2026-09-21) M0 dibuja
/// las portadas exactamente así. Cuando MeloraServer sirva la carátula real
/// (`D-41`), la imagen irá encima de esto y este dibujo quedará como respaldo
/// para cuando falte o esté cargando.
///
/// El degradado y las iniciales se resuelven en este orden:
/// 1. [gradientKey] e [initials], si quien pinta los pasa (playlists, mixes);
/// 2. los que trae [artwork] (`Artwork.placeholderGradient` e
///    `Artwork.placeholderInitials`), que es lo normal para pistas, álbumes y
///    artistas;
/// 3. derivados de [fallbackText], para lo que no tenga nada de lo anterior.
class ArtworkImage extends StatelessWidget {
  const ArtworkImage({
    required this.fallbackText,
    this.artwork,
    this.artworkId,
    this.fallbackSeed,
    this.gradientKey,
    this.initials,
    this.size = 48,
    this.radius,
    this.initialsFontSize,
    this.gloss = CoverGloss.cover,
    this.dimmed = false,
    this.nowPlaying = false,
    this.isPlaying = true,
    this.circle = false,
    this.icon,
    super.key,
  }) : _fromServer = false;

  /// Portada del servidor (m27-artwork §3.5): lee el almacén por
  /// [artworkId] y pinta iniciales, BlurHash o la portada según el estado.
  /// [fallbackText] da las iniciales (D-41). Un id que el almacén no conoce
  /// pinta lo mismo que el constructor de siempre.
  ///
  /// Un [artworkId] `null` (el servidor no mandó carátula) no consulta el
  /// almacén ni pide nada: pinta solo las iniciales, igual que el constructor
  /// de siempre. Nunca se debe pasar aquí el id de una pista, álbum o artista.
  const ArtworkImage.server({
    required this.artworkId,
    required this.fallbackText,
    this.fallbackSeed,
    this.gradientKey,
    this.initials,
    this.size = 48,
    this.radius,
    this.initialsFontSize,
    this.gloss = CoverGloss.cover,
    this.dimmed = false,
    this.nowPlaying = false,
    this.isPlaying = true,
    this.circle = false,
    this.icon,
    super.key,
  }) : artwork = null,
       _fromServer = artworkId != null;

  final bool _fromServer;

  /// Texto legible del que salen las iniciales si nadie las da.
  final String fallbackText;

  final Artwork? artwork;

  /// Id del artwork cuando quien pinta no tiene el [Artwork] completo. Solo se
  /// usa como semilla estable del degradado de respaldo.
  final String? artworkId;

  /// Semilla estable del degradado de respaldo. Por defecto, el id del
  /// artwork o el texto.
  final String? fallbackSeed;

  final String? gradientKey;
  final String? initials;
  final double size;

  /// Radio de las esquinas. Ignorado si [circle] es `true`.
  final BorderRadius? radius;

  /// Tamaño de las iniciales. Por defecto, en la proporción que usa el
  /// prototipo para cada tamaño de portada.
  final double? initialsFontSize;

  final CoverGloss gloss;

  /// Pista no disponible o fallida: la portada se apaga (`TrackRow.dc.html`).
  final bool dimmed;

  /// Pista sonando: velo oscuro y ecualizador encima de la portada.
  final bool nowPlaying;

  /// Con [nowPlaying], si suena de verdad. En pausa el ecualizador se queda
  /// quieto y vuelve a moverse al reanudar, igual que el prototipo.
  final bool isPlaying;

  /// Portada circular, como la de un artista.
  final bool circle;

  /// Icono centrado en lugar de las iniciales (la portada de Liked Songs, que
  /// no es de nadie y no tiene nombre del que sacarlas).
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    if (_fromServer) return _ServerCover(image: this);
    return _frame(_stack());
  }

  Widget _frame(Widget content) {
    final BorderRadius borderRadius = circle
        ? BorderRadius.circular(size / 2)
        : radius ?? BorderRadius.circular(size * 0.23);

    return ClipRRect(
      borderRadius: borderRadius,
      child: SizedBox(width: size, height: size, child: content),
    );
  }

  /// Capas de la portada. [blurhash] y [cover] son las del servidor: van
  /// encima del respaldo y, con el BlurHash puesto, las iniciales se quitan
  /// (escalera de §3.5: iniciales, BlurHash, portada).
  Widget _stack({ui.Image? blurhash, Widget? cover}) {
    return Stack(
      fit: StackFit.expand,
      children: <Widget>[
        DecoratedBox(decoration: BoxDecoration(gradient: _gradient())),
        if (gloss != CoverGloss.none)
          DecoratedBox(
            decoration: BoxDecoration(
              gradient: gloss == CoverGloss.row
                  ? AppGradients.rowCoverGloss
                  : AppGradients.coverGloss,
            ),
          ),
        // Sonando, el prototipo quita las iniciales y deja solo el ecualizador
        // (`TrackRow.dc.html`).
        if (!nowPlaying && icon != null && blurhash == null)
          Center(
            child: Icon(icon, size: size * 0.42, color: AppColors.textPrimary),
          )
        else if (!nowPlaying && blurhash == null)
          Center(
            child: Text(
              _initials(),
              style: AppTypography.coverInitials.copyWith(
                fontSize: initialsFontSize ?? _defaultInitialsSize(),
                letterSpacing:
                    -(initialsFontSize ?? _defaultInitialsSize()) * 0.035,
              ),
            ),
          ),
        if (blurhash != null)
          RawImage(
            key: blurhashLayerKey,
            image: blurhash,
            fit: BoxFit.cover,
            filterQuality: FilterQuality.medium,
          ),
        // `cover` lleva el brillo (C6) mientras espera: encima del BlurHash y
        // debajo de la portada, que lo reemplaza al llegar.
        ?cover,
        if (dimmed) const ColoredBox(color: AppColors.coverDim),
        if (nowPlaying)
          ColoredBox(
            color: AppColors.coverNowPlaying,
            child: Align(
              alignment: Alignment.bottomCenter,
              child: Padding(
                padding: EdgeInsets.only(bottom: size * 0.3),
                child: EqualizerBars(isAnimating: isPlaying),
              ),
            ),
          ),
      ],
    );
  }

  LinearGradient _gradient() {
    final String? key = gradientKey ?? artwork?.placeholderGradient;
    if (key != null) {
      return AppGradients.cover(key);
    }
    final ArtworkFallback fallback = ArtworkFallback.derive(
      sourceId: fallbackSeed ?? artwork?.id ?? artworkId ?? fallbackText,
      text: fallbackText,
    );
    final List<LinearGradient> palette = AppGradients.artworkFallbacks;
    return palette[fallback.gradientIndex % palette.length];
  }

  String _initials() {
    final String? explicit = initials ?? artwork?.placeholderInitials;
    if (explicit != null && explicit.isNotEmpty) {
      return explicit;
    }
    return ArtworkFallback.derive(
      sourceId: fallbackText,
      text: fallbackText,
    ).initials;
  }

  /// Proporción que usa el prototipo: 15 px sobre 48, 30 sobre 132, 36 sobre
  /// 128 en el hero, 76 en el reproductor. Queda alrededor de un cuarto del
  /// lado.
  double _defaultInitialsSize() => (size * 0.24).clamp(11, 80);
}

/// Duración del fundido de la portada sobre el BlurHash (§3.5).
const Duration artworkFadeDuration = Duration(milliseconds: 200);

/// Clave de la capa del BlurHash; las pruebas y C6 la usan para localizarla.
const Key blurhashLayerKey = ValueKey<String>('artwork-blurhash-layer');

/// BlurHash ya convertidos en imagen, por cadena. Son 32 x 32 px y se
/// conservan para que una portada que reaparece lo haga sin parpadeo.
final Map<String, ui.Image> _blurhashImages = <String, ui.Image>{};

class _ServerCover extends ConsumerStatefulWidget {
  const _ServerCover({required this.image});

  final ArtworkImage image;

  @override
  ConsumerState<_ServerCover> createState() => _ServerCoverState();
}

class _ServerCoverState extends ConsumerState<_ServerCover> {
  String? _hash;
  ui.Image? _blurhash;

  // La ventana del brillo se cuenta una vez por aparición de la portada y vive
  // aquí, no en la capa del brillo: esa se remonta al pasar de pendiente a
  // disponible y reiniciaría los plazos (el tope de 5 s es WCAG 2.2.2).
  Timer? _shimmerShowTimer;
  Timer? _shimmerStopTimer;
  bool _shimmerDelayElapsed = false;
  bool _shimmerExpired = false;

  @override
  void initState() {
    super.initState();
    _startShimmerWindow();
  }

  @override
  void didUpdateWidget(_ServerCover oldWidget) {
    super.didUpdateWidget(oldWidget);
    // Una fila reciclada para otra portada empieza su propia ventana.
    if (oldWidget.image.artworkId != widget.image.artworkId) {
      _startShimmerWindow();
    }
  }

  @override
  void dispose() {
    _shimmerShowTimer?.cancel();
    _shimmerStopTimer?.cancel();
    super.dispose();
  }

  void _startShimmerWindow() {
    _shimmerShowTimer?.cancel();
    _shimmerStopTimer?.cancel();
    _shimmerDelayElapsed = false;
    _shimmerExpired = false;
    _shimmerShowTimer = Timer(shimmerDelay, () {
      setState(() => _shimmerDelayElapsed = true);
    });
    _shimmerStopTimer = Timer(shimmerMaxDuration, () {
      setState(() => _shimmerExpired = true);
    });
  }

  /// Sólo apunta el hash y busca lo ya convertido; la conversión es asíncrona
  /// y llama a `setState` cuando termina.
  void _syncBlurhash(String? hash) {
    if (hash == _hash) return;
    _hash = hash;
    _blurhash = hash == null ? null : _blurhashImages[hash];
    if (hash == null || _blurhash != null) return;
    final DecodedBlurHash? decoded = BlurHashDecoder.decode(hash);
    if (decoded == null) return;
    ui.decodeImageFromPixels(
      decoded.rgba,
      decoded.width,
      decoded.height,
      ui.PixelFormat.rgba8888,
      (ui.Image converted) {
        _blurhashImages[hash] = converted;
        if (mounted && _hash == hash) setState(() => _blurhash = converted);
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final ArtworkImage image = widget.image;
    final ServerArtwork? artwork = ref.watch(
      artworkStoreProvider.select(
        (Map<String, ServerArtwork> store) => store[image.artworkId!],
      ),
    );
    _syncBlurhash(artwork?.blurhash);
    return image._frame(
      image._stack(blurhash: _blurhash, cover: _cover(context, artwork)),
    );
  }

  Widget? _cover(BuildContext context, ServerArtwork? artwork) {
    if (artwork == null) return null;
    // R11: las dos señales, porque «Reducir movimiento» de iOS sólo llega por
    // `accessibilityFeatures`.
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    // Sin movimiento reducido y con BlurHash, lo que aún no ha llegado brilla.
    final bool isShimmerWindowOpen =
        _shimmerDelayElapsed && !_shimmerExpired;
    final Widget? shimmer = reduceMotion || !isShimmerWindowOpen
        ? null
        : _shimmer(artwork.blurhash);
    if (artwork.state == ServerArtworkState.pending) return shimmer;
    if (artwork.state != ServerArtworkState.available) return null;
    final ArtworkLoader? loader = ref.watch(artworkLoaderProvider);
    final ArtworkProfile? profile = pickArtworkProfile(
      ref.watch(artworkProfilesProvider),
      widget.image.size,
      MediaQuery.devicePixelRatioOf(context),
    );
    if (loader == null || profile == null) return shimmer;

    return Image(
      image: ArtworkImageProvider(
        artworkId: artwork.artworkId,
        profile: profile.name,
        loader: loader,
      ),
      fit: BoxFit.cover,
      gaplessPlayback: true,
      excludeFromSemantics: true,
      frameBuilder:
          (
            BuildContext context,
            Widget child,
            int? frame,
            bool wasSynchronouslyLoaded,
          ) {
            // Una portada síncrona llega con `frame` y nunca ve el brillo.
            if (frame == null) return shimmer ?? const SizedBox.shrink();
            if (wasSynchronouslyLoaded || reduceMotion) return child;
            return _FadeIn(child: child);
          },
      // Un fallo deja el BlurHash quieto, sin volver a las iniciales (D-246.3).
      errorBuilder:
          (BuildContext context, Object error, StackTrace? stackTrace) =>
              const SizedBox.shrink(),
    );
  }
}

Widget? _shimmer(String? hash) {
  final DecodedBlurHash? decoded = BlurHashDecoder.decode(hash);
  if (decoded == null) return null;
  return ArtworkShimmer(
    isLightBackground: ArtworkShimmer.isLight(decoded.averageColor),
  );
}

/// Sube de 0 a 1 en [artworkFadeDuration] al montarse.
class _FadeIn extends StatefulWidget {
  const _FadeIn({required this.child});

  final Widget child;

  @override
  State<_FadeIn> createState() => _FadeInState();
}

class _FadeInState extends State<_FadeIn> {
  double _opacity = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) setState(() => _opacity = 1);
    });
  }

  @override
  Widget build(BuildContext context) => AnimatedOpacity(
    opacity: _opacity,
    duration: artworkFadeDuration,
    child: widget.child,
  );
}
