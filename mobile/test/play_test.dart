import 'dart:convert';

import 'package:dont_blunder/api.dart';
import 'package:dont_blunder/main.dart';
import 'package:dont_blunder/prefs.dart';
import 'package:dont_blunder/widgets/board.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fake_server.dart';

const rating = {'mu': 25, 'sigma': 5, 'elo': 1500, 'provisional': true};

Map<String, dynamic> attemptResult(String uci) => {
      'outcome': 'pass',
      'classification': 'best',
      'loss': 0.0,
      'rated': true,
      'streak': {'current': 3, 'best': 5, 'new_best': false, 'ended': 0},
      'new_badges': [
        {'id': 'solved-10', 'icon': '✅', 'name': 'Solved 10', 'desc': 'Solved 10 puzzles'}
      ],
      'time': {'limit': 30, 'used': 2.5, 'timed_out': false, 'expected_pass': .6},
      'user': {
        'before': rating,
        'after': {...rating, 'elo': 1512}
      },
      'puzzle': {
        'before': rating,
        'after': {...rating, 'elo': 1490}
      },
      'game': {'blunder_uci': 'd2d4', 'blunder_san': 'd4', 'blunder_loss': 31.0, 'mover_elo': 1700, 'url': null},
      'moves': [
        {'uci': 'e2e4', 'san': 'e4', 'cp': 30, 'mate': null, 'win': 55.0, 'loss': 0.0, 'classification': 'best'},
        {'uci': 'd2d4', 'san': 'd4', 'cp': -400, 'mate': null, 'win': 20.0, 'loss': 35.0, 'classification': 'blunder'},
      ],
    };

void main() {
  testWidgets('count in, play a move, see the result', (tester) async {
    await tester.binding.setSurfaceSize(const Size(500, 1400));
    final server = FakeServer();
    String? sent;
    server.routes['GET /api/puzzle/next'] = (_) => {
          'id': 7,
          'ticket': 'tk',
          'time_limit': 30,
          'clock': 'varied',
          'fen': 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1',
          'last_move': null,
          'legal': ['e2e4', 'd2d4', 'g1f3'],
          'rating': rating,
          'attempts': 3,
          'passes': 1,
          'your_blunder': false,
          'me': server.me,
        };
    server.routes['POST /api/puzzle/7/attempt'] = (req) {
      final body = jsonDecode(req.body) as Map;
      sent = body['uci'] as String?;
      expect(body['ticket'], 'tk');
      return attemptResult(sent!);
    };
    final api = Api(base: 'https://x', client: server.client, store: MemoryTokenStore());
    await tester.pumpWidget(DontBlunderApp(api: api, prefs: Prefs(null)));
    expect(find.textContaining('Get ready'), findsOneWidget);
    await tester.pump(const Duration(milliseconds: 2200)); // 3, 2, 1, Go!
    await tester.pump();
    await tester.pump();
    expect(find.textContaining('White to move'), findsOneWidget);

    // Tap e2, then e4. The board is 476 px wide here (500 less padding): 59.5 px squares.
    final board = tester.getTopLeft(find.byType(Board));
    const s = 476 / 8;
    await tester.tapAt(board + const Offset(4.5 * s, 6.5 * s)); // e2
    await tester.pump();
    await tester.tapAt(board + const Offset(4.5 * s, 4.5 * s)); // e4
    await tester.pump();
    await tester.pump();
    expect(sent, 'e2e4');
    expect(find.text('Best move!'), findsOneWidget);
    expect(find.textContaining('3 in a row'), findsOneWidget);
    expect(find.textContaining('New badge: Solved 10'), findsOneWidget);
    expect(find.textContaining('Your rating 1512? (+12)'), findsOneWidget);
    expect(find.text('Next puzzle'), findsOneWidget);
    await tester.pumpWidget(const SizedBox()); // stop the timers
  });

  testWidgets('pausing mid-puzzle sets it aside', (tester) async {
    final server = FakeServer();
    var skipped = false;
    server.routes['GET /api/puzzle/next'] = (_) => {
          'id': 8, 'ticket': 'tk8', 'time_limit': 30, 'clock': 'varied',
          'fen': '4k3/8/8/8/8/8/8/4K3 b - - 0 1', 'last_move': {'uci': 'e2e1', 'san': 'Ke1'},
          'legal': ['e8d8'], 'rating': rating, 'attempts': 0, 'passes': 0, 'me': server.me,
        };
    server.routes['POST /api/puzzle/8/skip'] = (_) {
      skipped = true;
      return {'ok': true};
    };
    final api = Api(base: 'https://x', client: server.client, store: MemoryTokenStore());
    await tester.pumpWidget(DontBlunderApp(api: api, prefs: Prefs(null)));
    await tester.pump(const Duration(milliseconds: 2200));
    await tester.pump();
    await tester.pump();
    expect(find.textContaining('Black to move'), findsOneWidget);
    expect(find.textContaining('White just played Ke1'), findsOneWidget);
    await tester.tap(find.byTooltip('Pause'));
    await tester.pump();
    expect(skipped, isTrue);
    expect(find.text('Resume'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });
}
