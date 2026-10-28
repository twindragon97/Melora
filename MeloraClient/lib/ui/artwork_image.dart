import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';
import '../data/api/artwork_bytes_client.dart';
import '../domain/artwork.dart';
import '../domain/server_artwork.dart';
import '../state/artwork_providers.dart';
import '../state/artwork_store.dart';
import '../state/artwork_ticket_renewer.dart';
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
    this.showInitials = true,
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
    this.showInitials = true,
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

  /// `false` deja solo el degradado: las celdas de un mosaico no llevan
  /// iniciales (m28 §4.2). El icono y el BlurHash no dependen de esto.
  final bool showInitials;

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
        else if (!nowPlaying && showInitials && blurhash == null)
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

/// Intentos de pedir los bytes de una portada por ciclo de vida de su estado
/// (§3.6): una `pending` sin canal, o un fallo de una `available`.
const int kArtworkMaxFetchTries = 3;

/// Con el canal abierto, la única petición de respaldo de una `pending` (§3.6).
const Duration kArtworkBackupRequestDelay = Duration(seconds: 5);

/// Espera de un reintento cuando el fallo no trae `Retry-After`.
const Duration kArtworkRetryDefaultWait = Duration(seconds: 5);

/// Tras un 401 se espera al ticket renovado; si no llega en este plazo se
/// reintenta una vez con lo que haya (un segundo 401 es definitivo).
const Duration kArtworkRenewalFallbackWait = Duration(seconds: 30);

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

  // Petición de bytes y reintentos (§3.6, C7). Todo se decide en
  // `_requestIfNeeded`, que `build` llama tras guardar las entradas; los
  // temporizadores solo reconstruyen.
  ArtworkLoader? _loader;
  ArtworkProfile? _profile;
  ServerArtwork? _artwork;
  bool _isChannelOpen = false;

  /// Cuenta de reintentos; la lleva el proveedor para que un reintento no sea
  /// «el mismo» y `Image` lo resuelva de nuevo. La primera carga es la 0, igual
  /// que la de quien precarga con un `ArtworkImageProvider` sin generación.
  int _loadGeneration = 0;
  bool _hasRequested = false;
  int _failureHandledGeneration = -1;
  int _tries = 0;

  /// Hay una petición en curso o ya llegó la imagen: no se lanza otra.
  bool _isLoading = false;

  /// Solo un resultado terminal (D-250) apaga el brillo y no vuelve (§3.6); un
  /// `pending` o un `429` con intentos restantes mantienen la ventana abierta.
  bool _hasFailed = false;
  bool _isBackupElapsed = false;

  /// Un `401` renueva el ticket una vez por portada; el siguiente es final.
  bool _hasRenewedAfterUnauthorized = false;
  String? _entryKey;
  String? _loadedEntryKey;
  Timer? _backupTimer;
  Timer? _retryTimer;
  int _coverEpoch = 0;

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
      _resetRequests();
    }
  }

  @override
  void dispose() {
    _shimmerShowTimer?.cancel();
    _shimmerStopTimer?.cancel();
    _backupTimer?.cancel();
    _retryTimer?.cancel();
    super.dispose();
  }

  void _resetRequests() {
    // Un fallo del `Image` anterior puede llegar en un postFrameCallback ya
    // encolado y con generación 0: la época lo distingue del de la portada nueva.
    _coverEpoch++;
    _backupTimer?.cancel();
    _retryTimer?.cancel();
    _backupTimer = null;
    _retryTimer = null;
    _loadGeneration = 0;
    _hasRequested = false;
    _failureHandledGeneration = -1;
    _tries = 0;
    _isLoading = false;
    _hasFailed = false;
    _isBackupElapsed = false;
    _entryKey = null;
    _loadedEntryKey = null;
    _hasRenewedAfterUnauthorized = false;
  }

  /// Con el canal abierto una `pending` solo hace la petición de respaldo; sin
  /// canal hace *fetch-through* con tope de intentos.
  int get _maxTries =>
      _artwork?.state == ServerArtworkState.pending && _isChannelOpen
      ? 1
      : kArtworkMaxFetchTries;

  /// Lanza la carga si toca. Se llama desde `build`, así que solo cambia
  /// campos: la carga arranca en este mismo fotograma y una portada ya
  /// cacheada en memoria sale síncrona.
  void _requestIfNeeded() {
    final ServerArtwork? artwork = _artwork;
    if (artwork == null || _loader == null || _profile == null) return;
    final bool isPending = artwork.state == ServerArtworkState.pending;
    if (!isPending && artwork.state != ServerArtworkState.available) return;
    if (isPending && artwork.urlTemplate == null) return;
    if (_isLoading || _retryTimer != null || _tries >= _maxTries) return;
    if (isPending && _isChannelOpen && !_isBackupElapsed) {
      _backupTimer ??= Timer(kArtworkBackupRequestDelay, () {
        _backupTimer = null;
        if (!mounted) return;
        setState(() => _isBackupElapsed = true);
      });
      return;
    }
    if (_hasRequested) _loadGeneration++;
    _hasRequested = true;
    _tries++;
    _isLoading = true;
    _loadedEntryKey = _entryKey;
  }

  /// Un ticket nuevo o un cambio de estado es información nueva: vuelve a
  /// valer el cupo de intentos y se quita la espera de un reintento viejo.
  void _syncEntry(ServerArtwork? artwork) {
    final String? key = artwork == null
        ? null
        : '${artwork.state.name}|${artwork.urlTemplate}';
    if (key == _entryKey) return;
    _entryKey = key;
    _tries = 0;
    _retryTimer?.cancel();
    _retryTimer = null;
  }

  void _onLoadFailed(int epoch, int generation, Object error) {
    if (!mounted || epoch != _coverEpoch || generation != _loadGeneration) {
      return;
    }
    final ArtworkLoadResult? result = error is ArtworkLoadException
        ? error.result
        : null;
    setState(() {
      _isLoading = false;
      if (_loadedEntryKey != _entryKey) {
        // Fallaron con una URL o un estado que ya no son los vigentes.
        _tries = 0;
        return;
      }
      // D-250: un `pending` o un 429 con intentos por delante no es un fallo;
      // el brillo abierto sigue hasta su tope. Solo lo terminal lo apaga antes.
      if (result is ArtworkUnavailable) {
        _tries = kArtworkMaxFetchTries;
        _hasFailed = true;
        return;
      }
      if (result is ArtworkUnauthorized) {
        // Ticket caducado o inválido (R-M3). Se renueva una sola vez; el ticket
        // nuevo reinicia el cupo y recarga. Un segundo 401 ya es definitivo.
        if (_hasRenewedAfterUnauthorized) {
          _tries = kArtworkMaxFetchTries;
          _hasFailed = true;
          return;
        }
        _hasRenewedAfterUnauthorized = true;
        ref
            .read(artworkTicketRenewerProvider)
            .renewAfterUnauthorized(widget.image.artworkId!);
      }
      if (_tries >= _maxTries) {
        _hasFailed = true;
        return;
      }
      if (result is! ArtworkPending && result is! ArtworkRateLimited) {
        // Un fallo genérico o un 401 renovable ya se ve como fallo.
        _hasFailed = true;
      }
      final Duration wait = switch (result) {
        ArtworkPending(:final Duration retryAfter) => retryAfter,
        ArtworkRateLimited(:final Duration retryAfter) => retryAfter,
        // Tras renovar no se reintenta con el ticket viejo: ese reintento
        // gastaría el único 401 permitido. Lo recarga `_syncEntry` cuando llega
        // el ticket nuevo; este plazo es solo el respaldo si no llega.
        ArtworkUnauthorized() => kArtworkRenewalFallbackWait,
        _ => kArtworkRetryDefaultWait,
      };
      _retryTimer = Timer(wait, () {
        _retryTimer = null;
        if (mounted) setState(() {});
      });
    });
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
    _artwork = artwork;
    _loader = ref.watch(artworkLoaderProvider);
    _profile = pickArtworkProfile(
      ref.watch(artworkProfilesProvider),
      image.size,
      MediaQuery.devicePixelRatioOf(context),
    );
    _isChannelOpen = ref.watch(isArtworkChannelOpenProvider);
    _syncEntry(artwork);
    if (artwork != null && artwork.state != ServerArtworkState.unavailable) {
      ref.read(artworkTicketRenewerProvider).requestIfExpiring(artwork);
    }
    _requestIfNeeded();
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
    final Widget? shimmer = reduceMotion || !isShimmerWindowOpen || _hasFailed
        ? null
        : _shimmer(artwork.blurhash);
    final bool isPending = artwork.state == ServerArtworkState.pending;
    if (isPending && !_hasRequested) return shimmer;
    if (!isPending && artwork.state != ServerArtworkState.available) {
      return null;
    }
    final ArtworkLoader? loader = _loader;
    final ArtworkProfile? profile = _profile;
    if (loader == null || profile == null) return shimmer;

    final int generation = _loadGeneration;
    return Image(
      // Un reintento es una carga nueva: sin la clave, `Image` conservaría el
      // error del intento anterior.
      key: ValueKey<int>(generation),
      image: ArtworkImageProvider(
        artworkId: artwork.artworkId,
        profile: profile.name,
        loader: loader,
        loadGeneration: generation,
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
      // Un fallo deja el BlurHash quieto, sin volver a las iniciales (D-246.3),
      // y programa el reintento.
      errorBuilder:
          (BuildContext context, Object error, StackTrace? stackTrace) {
            if (_failureHandledGeneration != generation) {
              _failureHandledGeneration = generation;
              final int epoch = _coverEpoch;
              WidgetsBinding.instance.addPostFrameCallback(
                (_) => _onLoadFailed(epoch, generation, error),
              );
            }
            // Mientras queden intentos (D-250) el brillo abierto sigue; `shimmer`
            // ya es nulo si el fallo fue terminal.
            return shimmer ?? const SizedBox.shrink();
          },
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
