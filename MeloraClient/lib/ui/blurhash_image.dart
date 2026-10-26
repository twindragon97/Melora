import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' show Color;

/// Resultado de decodificar un BlurHash: píxeles RGBA de 8 bits, fila a fila,
/// y el color medio (el componente DC del hash).
class DecodedBlurHash {
  const DecodedBlurHash({
    required this.width,
    required this.height,
    required this.rgba,
    required this.averageColor,
  });

  final int width;
  final int height;
  final Uint8List rgba;
  final Color averageColor;
}

/// Decodificador BlurHash propio en Dart puro (ADR-0030, D-249), con caché en
/// memoria por la cadena del hash. Igual en Windows y Android.
class BlurHashDecoder {
  BlurHashDecoder._();

  /// Lado de la decodificación (spec M27 §3.4).
  static const int decodeSize = 32;

  static const String _alphabet =
      '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz#\$%*+,-.:;=?@[]^_{|}~';

  static final Map<String, DecodedBlurHash?> _cache = {};

  /// Devuelve el resultado en caché (la misma instancia) o lo decodifica.
  /// Una cadena inválida da `null` y nunca lanza.
  static DecodedBlurHash? decode(String? hash) {
    if (hash == null || hash.isEmpty) return null;
    if (_cache.containsKey(hash)) return _cache[hash];
    final decoded = _decodeUncached(hash);
    _cache[hash] = decoded;
    return decoded;
  }

  static void clearCache() => _cache.clear();

  static int _decode83(String text, int from, int to) {
    var value = 0;
    for (var i = from; i < to; i++) {
      final digit = _alphabet.indexOf(text[i]);
      if (digit < 0) return -1;
      value = value * 83 + digit;
    }
    return value;
  }

  static double _srgbToLinear(int value) {
    final v = value / 255;
    return v <= 0.04045
        ? v / 12.92
        : math.pow((v + 0.055) / 1.055, 2.4).toDouble();
  }

  static int _linearToSrgb(double value) {
    final v = value.clamp(0.0, 1.0);
    final srgb = v <= 0.0031308
        ? v * 12.92
        : 1.055 * math.pow(v, 1 / 2.4) - 0.055;
    return (srgb * 255 + 0.5).toInt();
  }

  static double _signPow(double value, double exponent) =>
      value.sign * math.pow(value.abs(), exponent).toDouble();

  static DecodedBlurHash? _decodeUncached(String hash) {
    if (hash.length < 6) return null;
    final sizeFlag = _decode83(hash, 0, 1);
    if (sizeFlag < 0) return null;
    final numY = sizeFlag ~/ 9 + 1;
    final numX = sizeFlag % 9 + 1;
    if (hash.length != 4 + 2 * numX * numY) return null;

    final quantisedMax = _decode83(hash, 1, 2);
    final dc = _decode83(hash, 2, 6);
    if (quantisedMax < 0 || dc < 0) return null;
    final maxAc = (quantisedMax + 1) / 166;

    final colors = <List<double>>[
      [
        _srgbToLinear(dc >> 16),
        _srgbToLinear((dc >> 8) & 255),
        _srgbToLinear(dc & 255),
      ],
    ];
    for (var i = 1; i < numX * numY; i++) {
      final ac = _decode83(hash, 4 + i * 2, 6 + i * 2);
      if (ac < 0) return null;
      colors.add([
        _signPow((ac ~/ (19 * 19) - 9) / 9, 2) * maxAc,
        _signPow(((ac ~/ 19) % 19 - 9) / 9, 2) * maxAc,
        _signPow((ac % 19 - 9) / 9, 2) * maxAc,
      ]);
    }

    const size = decodeSize;
    final rgba = Uint8List(size * size * 4);
    for (var y = 0; y < size; y++) {
      for (var x = 0; x < size; x++) {
        var r = 0.0, g = 0.0, b = 0.0;
        for (var j = 0; j < numY; j++) {
          for (var i = 0; i < numX; i++) {
            final basis =
                math.cos(math.pi * x * i / size) *
                math.cos(math.pi * y * j / size);
            final color = colors[i + j * numX];
            r += color[0] * basis;
            g += color[1] * basis;
            b += color[2] * basis;
          }
        }
        final offset = (y * size + x) * 4;
        rgba[offset] = _linearToSrgb(r);
        rgba[offset + 1] = _linearToSrgb(g);
        rgba[offset + 2] = _linearToSrgb(b);
        rgba[offset + 3] = 255;
      }
    }

    return DecodedBlurHash(
      width: size,
      height: size,
      rgba: rgba,
      averageColor: Color.fromARGB(
        255,
        _linearToSrgb(colors[0][0]),
        _linearToSrgb(colors[0][1]),
        _linearToSrgb(colors[0][2]),
      ),
    );
  }
}
