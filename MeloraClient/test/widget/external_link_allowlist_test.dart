import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/features/recommendations/listenbrainz_screen.dart';

void main() {
  group('isAllowedExternalUrl', () {
    test('acepta https en los tres sitios permitidos', () {
      expect(isAllowedExternalUrl('https://listenbrainz.org'), isTrue);
      expect(isAllowedExternalUrl('https://musicbrainz.org/'), isTrue);
      expect(
        isAllowedExternalUrl(
          'https://creativecommons.org/licenses/by-nc-sa/3.0/',
        ),
        isTrue,
      );
    });

    for (final String url in <String>[
      'http://listenbrainz.org',
      'javascript:alert(1)',
      'file:///etc/passwd',
      'intent://listenbrainz.org#Intent;end',
      'https://listenbrainz.org.evil.com',
      'https://evil.com/listenbrainz.org',
      'not a url',
    ]) {
      test('rechaza $url', () {
        expect(isAllowedExternalUrl(url), isFalse);
      });
    }
  });

  testWidgets('openExternalLink no lanza ni abre una URL no permitida', (
    WidgetTester tester,
  ) async {
    final List<Uri> opened = <Uri>[];
    late WidgetRef capturedRef;
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          systemBrowserLauncherProvider.overrideWithValue((Uri url) async {
            opened.add(url);
            return true;
          }),
        ],
        child: MaterialApp(
          home: Scaffold(
            body: Consumer(
              builder: (BuildContext context, WidgetRef ref, _) {
                capturedRef = ref;
                return const SizedBox();
              },
            ),
          ),
        ),
      ),
    );
    final BuildContext context = tester.element(find.byType(Scaffold));

    await openExternalLink(context, capturedRef, 'https://evil.com/');
    await openExternalLink(context, capturedRef, 'http://listenbrainz.org');
    expect(opened, isEmpty);

    await openExternalLink(context, capturedRef, 'https://listenbrainz.org');
    expect(opened, <Uri>[Uri.parse('https://listenbrainz.org')]);
  });
}
