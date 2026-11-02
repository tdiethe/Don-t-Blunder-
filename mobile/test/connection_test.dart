import 'dart:async';

import 'package:dont_blunder/screens/connection_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

void main() {
  test('reports status, timeouts and errors', () async {
    final ok = MockClient((req) async => http.Response('{}', req.method == 'POST' ? 400 : 200));
    final checks = connectionChecks('https://x', platform: ok, dart: ok);
    for (final c in checks) {
      await runCheck(c);
    }
    expect(checks.map((c) => c.passed), everyElement(isTrue)); // the POST expects a 400

    final hangs = Check('h', 'GET', 'https://x/', MockClient((_) => Completer<http.Response>().future));
    await runCheck(hangs, timeout: const Duration(milliseconds: 50));
    expect((hangs.passed, hangs.result), (false, 'No answer in 0 s'));

    final fails = Check('f', 'GET', 'https://x/', MockClient((_) async => throw const FormatException('boom')));
    await runCheck(fails);
    expect(fails.passed, isFalse);
    expect(fails.result, contains('boom'));
  });

  testWidgets('shows each result', (tester) async {
    final client = MockClient((req) async => http.Response('{}', req.url.host == 'example.com' ? 500 : 200));
    await tester.pumpWidget(MaterialApp(
      home: ConnectionScreen(base: 'https://x', checks: [
        Check('Server health (GET)', 'GET', 'https://x/api/health', client),
        Check('Another website (example.com)', 'GET', 'https://example.com/', client),
      ]),
    ));
    await tester.pumpAndSettle();
    expect(find.byIcon(Icons.check_circle), findsOneWidget);
    expect(find.byIcon(Icons.error), findsOneWidget);
    expect(find.textContaining('HTTP 500'), findsOneWidget);
  });
}
