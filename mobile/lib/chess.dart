// Just enough chess to show a position and the moves on it. The server knows the
// rules: it sends the legal moves (UCI, e.g. "e2e4", "e7e8q") and grades the answer.

/// Squares are 0..63: a1 = 0, b1 = 1, ..., h8 = 63.
int squareIndex(String name) => (name.codeUnitAt(0) - 97) + 8 * (name.codeUnitAt(1) - 49);

String squareName(int i) => '${String.fromCharCode(97 + i % 8)}${i ~/ 8 + 1}';

/// A piece code as the artwork names it: "wK", "bP", ...
String pieceCode(String fenChar) =>
    (fenChar == fenChar.toUpperCase() ? 'w' : 'b') + fenChar.toUpperCase();

class Position {
  /// FEN piece letters by square (null: empty).
  final List<String?> board;

  /// "w" or "b": who is to move.
  final String turn;

  Position(this.board, this.turn);

  factory Position.fromFen(String fen) {
    final fields = fen.split(' ');
    final board = List<String?>.filled(64, null);
    final ranks = fields[0].split('/');
    for (var r = 0; r < 8; r++) {
      var file = 0;
      for (final ch in ranks[r].split('')) {
        final n = int.tryParse(ch);
        if (n != null) {
          file += n;
        } else {
          board[(7 - r) * 8 + file] = ch;
          file++;
        }
      }
    }
    return Position(board, fields.length > 1 ? fields[1] : 'w');
  }

  bool get whiteToMove => turn == 'w';

  bool isWhite(String piece) => piece == piece.toUpperCase();

  /// The position after ``uci`` (no legality checks: moves come from the
  /// server's list). Returns the new position and whether it captured.
  (Position, bool) play(String uci) {
    final from = squareIndex(uci.substring(0, 2)), to = squareIndex(uci.substring(2, 4));
    final b = List<String?>.from(board);
    final p = b[from];
    if (p == null) return (this, false);
    var capture = b[to] != null;
    final kind = p.toLowerCase();
    if (kind == 'k' && (to % 8 - from % 8).abs() == 2) {
      // Castling: bring the rook across too.
      final rank = from ~/ 8 * 8;
      final (rf, rt) = to % 8 == 6 ? (rank + 7, rank + 5) : (rank, rank + 3);
      b[rt] = b[rf];
      b[rf] = null;
    }
    if (kind == 'p' && to % 8 != from % 8 && b[to] == null) {
      b[to + (isWhite(p) ? -8 : 8)] = null; // en passant
      capture = true;
    }
    b[to] = uci.length > 4 ? (isWhite(p) ? uci[4].toUpperCase() : uci[4].toLowerCase()) : p;
    b[from] = null;
    return (Position(b, whiteToMove ? 'b' : 'w'), capture);
  }
}

/// The legal moves from one square, by destination (several when promoting).
Map<int, List<String>> movesFrom(List<String> legal, int from) {
  final out = <int, List<String>>{};
  final name = squareName(from);
  for (final uci in legal) {
    if (uci.startsWith(name)) {
      out.putIfAbsent(squareIndex(uci.substring(2, 4)), () => []).add(uci);
    }
  }
  return out;
}
