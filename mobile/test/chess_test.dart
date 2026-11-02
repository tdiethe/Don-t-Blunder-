import 'package:dont_blunder/chess.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('squares', () {
    expect(squareIndex('a1'), 0);
    expect(squareIndex('h8'), 63);
    expect(squareName(12), 'e2');
    expect(pieceCode('n'), 'bN');
    expect(pieceCode('Q'), 'wQ');
  });

  test('reads a FEN', () {
    final p = Position.fromFen('rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1');
    expect(p.board[squareIndex('e4')], 'P');
    expect(p.board[squareIndex('e2')], isNull);
    expect(p.board[squareIndex('e8')], 'k');
    expect(p.whiteToMove, isFalse);
  });

  test('castling moves the rook', () {
    final p = Position.fromFen('r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1');
    final (short, _) = p.play('e1g1');
    expect(short.board[squareIndex('f1')], 'R');
    expect(short.board[squareIndex('h1')], isNull);
    final (long, _) = short.play('e8c8');
    expect(long.board[squareIndex('d8')], 'r');
    expect(long.board[squareIndex('a8')], isNull);
  });

  test('en passant removes the pawn, and promotion makes the piece', () {
    final p = Position.fromFen('8/8/8/3pP3/8/8/8/k6K w - d6 0 1');
    final (ep, captured) = p.play('e5d6');
    expect(captured, isTrue);
    expect(ep.board[squareIndex('d5')], isNull);
    expect(ep.board[squareIndex('d6')], 'P');
    final (promo, _) = Position.fromFen('8/4P3/8/8/8/8/8/k6K w - - 0 1').play('e7e8n');
    expect(promo.board[squareIndex('e8')], 'N');
  });

  test('moves from a square, grouping promotions', () {
    final legal = ['e7e8q', 'e7e8r', 'e7e8b', 'e7e8n', 'h1g1'];
    final m = movesFrom(legal, squareIndex('e7'));
    expect(m.keys, [squareIndex('e8')]);
    expect(m[squareIndex('e8')], hasLength(4));
  });
}
