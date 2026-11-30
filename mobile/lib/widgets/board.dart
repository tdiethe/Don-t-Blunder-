import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_svg/flutter_svg.dart';

import '../chess.dart';
import '../pieces.dart';

class Arrow {
  final String uci;
  final Color color;
  const Arrow(this.uci, this.color);
}

/// A chess board: tap a piece, then a square, to move. Moves are
/// limited to ``legal`` (UCI from the server); promotions ask which piece.
class Board extends StatefulWidget {
  final Position position;
  final List<String> legal;
  final bool interactive;
  final bool flipped;
  final String? lastMove;

  /// The side to move is in check: its king's square is marked red.
  final bool check;
  final List<Arrow> arrows;
  final PieceSet pieces;
  final BoardTheme theme;
  final void Function(String uci)? onMove;

  const Board({
    super.key,
    required this.position,
    required this.pieces,
    required this.theme,
    this.legal = const [],
    this.interactive = false,
    this.flipped = false,
    this.lastMove,
    this.check = false,
    this.arrows = const [],
    this.onMove,
  });

  @override
  State<Board> createState() => _BoardState();
}

class _BoardState extends State<Board> {
  int? selected;

  @override
  void didUpdateWidget(Board old) {
    super.didUpdateWidget(old);
    if (old.position != widget.position || !widget.interactive) selected = null;
  }

  Map<int, List<String>> get _targets =>
      selected == null ? const {} : movesFrom(widget.legal, selected!);

  int _squareAt(Offset p, double size) {
    final s = size / 8;
    var file = (p.dx / s).floor().clamp(0, 7), rank = 7 - (p.dy / s).floor().clamp(0, 7);
    if (widget.flipped) {
      file = 7 - file;
      rank = 7 - rank;
    }
    return rank * 8 + file;
  }

  bool _movable(int sq) {
    final p = widget.position.board[sq];
    return p != null && widget.position.isWhite(p) == widget.position.whiteToMove &&
        widget.legal.any((m) => m.startsWith(squareName(sq)));
  }

  Future<void> _tap(int sq) async {
    if (!widget.interactive) return;
    final options = _targets[sq];
    if (options != null) {
      final uci = options.length == 1 ? options.first : await _choosePromotion(options);
      setState(() => selected = null);
      if (uci != null) widget.onMove?.call(uci);
      return;
    }
    setState(() => selected = _movable(sq) && selected != sq ? sq : null);
  }

  Future<String?> _choosePromotion(List<String> options) {
    final white = widget.position.whiteToMove;
    return showModalBottomSheet<String>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            const Text('Promote to'),
            const SizedBox(height: 12),
            Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
              for (final k in ['q', 'r', 'b', 'n'])
                if (options.any((o) => o.endsWith(k)))
                  InkWell(
                    onTap: () => Navigator.pop(ctx, options.firstWhere((o) => o.endsWith(k))),
                    child: SizedBox(
                      width: 64,
                      height: 64,
                      child: SvgPicture.asset(widget.pieces.asset('${white ? 'w' : 'b'}${k.toUpperCase()}'),
                          semanticsLabel: const {'q': 'Queen', 'r': 'Rook', 'b': 'Bishop', 'n': 'Knight'}[k]),
                    ),
                  ),
            ]),
          ]),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return AspectRatio(
      aspectRatio: 1,
      child: LayoutBuilder(builder: (context, c) {
        final size = c.maxWidth, s = size / 8;
        final targets = _targets;
        final last = widget.lastMove;
        final lastSquares = last == null
            ? const <int>{}
            : {squareIndex(last.substring(0, 2)), squareIndex(last.substring(2, 4))};
        Offset topLeft(int sq) {
          var file = sq % 8, rank = sq ~/ 8;
          if (widget.flipped) {
            file = 7 - file;
            rank = 7 - rank;
          }
          return Offset(file * s, (7 - rank) * s);
        }

        final children = <Widget>[];
        for (var sq = 0; sq < 64; sq++) {
          final light = (sq % 8 + sq ~/ 8) % 2 == 1;
          var color = light ? widget.theme.light : widget.theme.dark;
          if (lastSquares.contains(sq)) color = Color.alphaBlend(const Color(0x66F6E05E), color);
          if (sq == selected) color = Color.alphaBlend(const Color(0x8814A3C7), color);
          final o = topLeft(sq);
          final piece = widget.position.board[sq];
          final inCheck = widget.check && piece == (widget.position.whiteToMove ? 'K' : 'k');
          children.add(Positioned(
            left: o.dx,
            top: o.dy,
            width: s,
            height: s,
            child: Container(
              decoration: BoxDecoration(
                color: color,
                gradient: inCheck
                    ? const RadialGradient(colors: [Color(0xFFFF0000), Color(0xFFE70000), Color(0x00A90000)],
                        stops: [0, .25, .89])
                    : null,
              ),
              child: Stack(fit: StackFit.expand, children: [
                if (piece != null)
                  SvgPicture.asset(widget.pieces.asset(pieceCode(piece)), key: ValueKey('$sq$piece')),
                if (targets.containsKey(sq))
                  Center(
                    child: piece == null
                        ? Container(
                            width: s * .3,
                            height: s * .3,
                            decoration: const BoxDecoration(color: Color(0x55000000), shape: BoxShape.circle))
                        : Container(
                            decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                border: Border.all(color: const Color(0x55000000), width: s * .08))),
                  ),
              ]),
            ),
          ));
        }
        children.add(Positioned.fill(
          child: IgnorePointer(child: CustomPaint(painter: _Arrows(widget.arrows, topLeft, s))),
        ));
        children.addAll(_coordinates(s));
        return Semantics(
          label: 'Chess board',
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTapUp: (d) => _tap(_squareAt(d.localPosition, size)),
            child: Stack(children: children),
          ),
        );
      }),
    );
  }

  List<Widget> _coordinates(double s) {
    final style = TextStyle(fontSize: s * .16, fontWeight: FontWeight.w600);
    final out = <Widget>[];
    for (var i = 0; i < 8; i++) {
      final file = widget.flipped ? 7 - i : i, rank = widget.flipped ? i + 1 : 8 - i;
      final fileOnLight = (file + (widget.flipped ? 7 : 0)) % 2 == 1;
      out.add(Positioned(
        left: i * s + s * .82,
        top: 8 * s - s * .22,
        child: Text(String.fromCharCode(97 + file),
            style: style.copyWith(color: fileOnLight ? widget.theme.dark : widget.theme.light)),
      ));
      final rankOnLight = (rank - 1 + (widget.flipped ? 7 : 0)) % 2 == 1;
      out.add(Positioned(
        left: s * .05,
        top: i * s + s * .03,
        child: Text('$rank', style: style.copyWith(color: rankOnLight ? widget.theme.dark : widget.theme.light)),
      ));
    }
    return out;
  }
}

class _Arrows extends CustomPainter {
  final List<Arrow> arrows;
  final Offset Function(int) topLeft;
  final double s;
  _Arrows(this.arrows, this.topLeft, this.s);

  @override
  void paint(Canvas canvas, Size size) {
    for (final a in arrows) {
      if (a.uci.length < 4) continue;
      final from = topLeft(squareIndex(a.uci.substring(0, 2))) + Offset(s / 2, s / 2);
      final to = topLeft(squareIndex(a.uci.substring(2, 4))) + Offset(s / 2, s / 2);
      final angle = math.atan2(to.dy - from.dy, to.dx - from.dx);
      final head = s * .38;
      final end = to - Offset(math.cos(angle), math.sin(angle)) * head * .8;
      final paint = Paint()
        ..color = a.color.withValues(alpha: .8)
        ..strokeWidth = s * .16
        ..strokeCap = StrokeCap.round;
      canvas.drawLine(from, end, paint);
      final path = Path()
        ..moveTo(to.dx, to.dy)
        ..lineTo(to.dx - head * math.cos(angle - .5), to.dy - head * math.sin(angle - .5))
        ..lineTo(to.dx - head * math.cos(angle + .5), to.dy - head * math.sin(angle + .5))
        ..close();
      canvas.drawPath(path, Paint()..color = a.color.withValues(alpha: .8));
    }
  }

  @override
  bool shouldRepaint(_Arrows old) => old.arrows != arrows || old.s != s;
}
