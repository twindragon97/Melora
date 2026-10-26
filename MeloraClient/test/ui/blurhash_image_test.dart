import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/blurhash_image.dart';

// Referencia: cadena canónica del README de woltapp/blurhash. Su DC es
// "HV6n" en base83 = 9934485 = 0x979695, es decir sRGB (151, 150, 149); lo
// calculé a mano de la especificación, sin red.
const _reference = 'LEHV6nWB2yk8pyo0adR*.7kCMdnj';

int _channel(double v) => (v * 255).round();

void main() {
  setUp(BlurHashDecoder.clearCache);

  test('decodifica la referencia a 32x32 RGBA opaco', () {
    final decoded = BlurHashDecoder.decode(_reference)!;
    expect(decoded.width, 32);
    expect(decoded.height, 32);
    expect(decoded.rgba.length, 32 * 32 * 4);
    expect(decoded.rgba[3], 255);
  });

  test('el color medio es el DC del hash (151, 150, 149)', () {
    final c = BlurHashDecoder.decode(_reference)!.averageColor;
    expect(_channel(c.r), closeTo(151, 1));
    expect(_channel(c.g), closeTo(150, 1));
    expect(_channel(c.b), closeTo(149, 1));
  });

  test('un hash sin AC es un color liso igual al medio', () {
    // Tamaño 1x1 (flag 0), maxAC 0, DC "HV6n".
    final decoded = BlurHashDecoder.decode('00HV6n')!;
    expect(decoded.rgba[0], 151);
    expect(decoded.rgba[1], 150);
    expect(decoded.rgba[2], 149);
    expect(decoded.rgba[(31 * 32 + 31) * 4], 151);
  });

  test('cadenas inválidas dan null sin lanzar', () {
    expect(BlurHashDecoder.decode(''), isNull);
    expect(BlurHashDecoder.decode(null), isNull);
    expect(BlurHashDecoder.decode('LEHV6n'), isNull);
    expect(BlurHashDecoder.decode('${_reference}A'), isNull);
    expect(BlurHashDecoder.decode('LEHV6nWB2yk8pyo0adR*.7kCMdn '), isNull);
    expect(BlurHashDecoder.decode('00HV6ñ'), isNull);
  });

  test('la caché devuelve la misma instancia', () {
    expect(
      identical(
        BlurHashDecoder.decode(_reference),
        BlurHashDecoder.decode(_reference),
      ),
      isTrue,
    );
  });
}
