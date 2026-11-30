import 'dart:async';

import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../api.dart';
import '../chess.dart';
import '../prefs.dart';
import '../widgets/board.dart';

enum _Phase { countdown, loading, playing, submitting, result, paused, error }

const _headlines = {
  'timeout': ('Time!', "The clock ran out. In a real game, that's a loss too."),
  'pass': ('Safe!', 'That holds the position.'),
  'partial': ('Inaccurate', 'Not a disaster, but you let some of the advantage slip.'),
  'fail': ('Blunder??', 'That throws the position away.'),
};

String fmtEval(Map m) {
  final mate = m['mate'];
  if (mate != null) return mate > 0 ? '#$mate' : '#-${(mate as num).abs()}';
  final v = (m['cp'] as num) / 100;
  return '${v > 0 ? '+' : ''}${v.toStringAsFixed(2)}';
}

String ratingText(Map r) => '${r['elo']}${r['provisional'] == true ? '?' : ''}';

/// Puzzles: "3, 2, 1, Go!", then find a move that doesn't lose before the clock runs out.
class PlayScreen extends StatefulWidget {
  final Api api;
  final Prefs prefs;
  const PlayScreen({super.key, required this.api, required this.prefs});

  @override
  State<PlayScreen> createState() => _PlayScreenState();
}

class _PlayScreenState extends State<PlayScreen> with WidgetsBindingObserver {
  _Phase phase = _Phase.countdown;
  int count = 3;
  Map<String, dynamic>? puzzle;
  Position? position;
  Map<String, dynamic>? result;
  String? played;
  String? error;
  String? errorDetails;
  Timer? _timer;
  Stopwatch? _clock;
  double left = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _countIn();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    super.dispose();
  }

  // Leaving the app mid-puzzle pauses it, as the pause button does.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused || state == AppLifecycleState.hidden) _pause();
  }

  Future<void> _countIn() async {
    _timer?.cancel();
    setState(() {
      phase = _Phase.countdown;
      count = 3;
      puzzle = null;
      result = null;
      played = null;
    });
    final done = Completer<void>();
    _timer = Timer.periodic(const Duration(milliseconds: 700), (t) {
      if (!mounted) return t.cancel();
      setState(() => count--);
      if (count <= 0) {
        t.cancel();
        done.complete();
      }
    });
    await done.future;
    await _load();
  }

  Future<void> _load() async {
    setState(() => phase = _Phase.loading);
    try {
      final p = await widget.api.get('/api/puzzle/next?clock=${widget.prefs.clock}');
      if (!mounted) return;
      widget.api.updateMe(p['me'] as Map<String, dynamic>?);
      setState(() {
        puzzle = p;
        position = Position.fromFen(p['fen'] as String);
        phase = _Phase.playing;
      });
      _startClock((p['time_limit'] as num).toDouble(), untimed: p['clock'] == 'untimed');
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() {
        phase = _Phase.error;
        error = e.message;
        errorDetails = e.details;
      });
    }
  }

  /// ``untimed``: no countdown and no timeout; ``left`` counts up instead.
  void _startClock(double limit, {bool untimed = false}) {
    _timer?.cancel();
    _clock = Stopwatch()..start();
    left = untimed ? 0 : limit;
    _timer = Timer.periodic(const Duration(milliseconds: 100), (t) {
      if (!mounted) return t.cancel();
      if (untimed) {
        setState(() => left = _clock!.elapsedMilliseconds / 1000);
        return;
      }
      final remaining = limit - _clock!.elapsedMilliseconds / 1000;
      setState(() => left = remaining.clamp(0, limit));
      if (remaining <= 0) _submit(null);
    });
  }

  double? _stopClock() {
    final c = _clock;
    if (c == null) return null;
    _timer?.cancel();
    _clock = null;
    return c.elapsedMilliseconds / 1000;
  }

  Future<void> _submit(String? uci) async {
    final used = _stopClock();
    if (used == null || puzzle == null) return; // already answered
    setState(() {
      phase = _Phase.submitting;
      played = uci;
      if (uci != null) position = position!.play(uci).$1;
    });
    try {
      final r = await widget.api.post('/api/puzzle/${puzzle!['id']}/attempt',
          {'ticket': puzzle!['ticket'], 'uci': uci, 'time_used': used});
      if (!mounted) return;
      final user = r['user']?['after'];
      if (user != null) widget.api.updateMe({'rating': user});
      setState(() {
        result = r;
        phase = _Phase.result;
      });
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() {
        phase = _Phase.error;
        error = e.message;
        errorDetails = e.details;
      });
    }
  }

  void _pause() {
    if (phase == _Phase.countdown) _timer?.cancel();
    if (phase != _Phase.playing && phase != _Phase.countdown && phase != _Phase.loading) return;
    final live = _stopClock() != null;
    if (live) {
      // Set aside unrated (it's been seen). Ends a streak, as on the website.
      unawaited(widget.api
          .post('/api/puzzle/${puzzle!['id']}/skip', {'ticket': puzzle!['ticket']})
          .then((_) {}, onError: (_) {}));
    }
    setState(() {
      phase = _Phase.paused;
      puzzle = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    final prefs = widget.prefs;
    final p = puzzle;
    final showBoard = p != null && phase != _Phase.paused;
    final lastMove = p?['last_move']?['uci'] as String?;
    final arrows = <Arrow>[];
    final r = result;
    if (r != null) {
      final game = r['game'] as Map;
      arrows.add(Arrow(game['blunder_uci'] as String, const Color(0xFFD32F2F)));
      final best = (r['moves'] as List).first as Map;
      if (best['uci'] != played) arrows.add(Arrow(best['uci'] as String, const Color(0xFF2E7D32)));
    }
    return Scaffold(
      appBar: AppBar(
        title: const Text("Don't Blunder??"),
        actions: [
          if (phase == _Phase.playing)
            IconButton(icon: const Icon(Icons.pause), tooltip: 'Pause', onPressed: _pause),
        ],
      ),
      body: SafeArea(
        child: ListenableBuilder(
          listenable: prefs,
          builder: (context, _) => ListView(
            padding: const EdgeInsets.all(12),
            children: [
              _prompt(context),
              const SizedBox(height: 8),
              Stack(alignment: Alignment.center, children: [
                Board(
                  position: showBoard ? position! : Position.fromFen('8/8/8/8/8/8/8/8 w - - 0 1'),
                  legal: showBoard ? (p['legal'] as List).cast<String>() : const [],
                  interactive: phase == _Phase.playing,
                  flipped: showBoard && p['fen'].toString().split(' ')[1] == 'b',
                  lastMove: r == null ? lastMove : played,
                  check: r == null && showBoard && p['check'] == true,
                  arrows: arrows,
                  pieces: prefs.pieces,
                  theme: prefs.board,
                  onMove: _submit,
                ),
                if (phase == _Phase.countdown)
                  Text(count > 0 ? '$count' : 'Go!',
                      style: Theme.of(context).textTheme.displayLarge?.copyWith(fontWeight: FontWeight.w800)),
                if (phase == _Phase.loading || phase == _Phase.submitting) const CircularProgressIndicator(),
                if (phase == _Phase.paused)
                  FilledButton.icon(onPressed: _countIn, icon: const Icon(Icons.play_arrow), label: const Text('Resume')),
              ]),
              const SizedBox(height: 8),
              if (phase == _Phase.playing) _clockBar(context),
              if (r != null) ..._result(context, r),
              if (phase == _Phase.result || phase == _Phase.error) ...[
                const SizedBox(height: 12),
                FilledButton(onPressed: _countIn, child: Text(phase == _Phase.error ? 'Try again' : 'Next puzzle')),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _prompt(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final p = puzzle;
    switch (phase) {
      case _Phase.countdown || _Phase.loading:
        return Text("Get ready… A position where someone blundered. Find a move that doesn't.", style: t.bodyLarge);
      case _Phase.paused:
        return Text("Paused. Any puzzle you were on is set aside: it won't count for your rating, "
            "but it does end your streak. Resume when you're ready.", style: t.bodyLarge);
      case _Phase.error:
        return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(error ?? 'Something went wrong.', style: t.bodyLarge),
          if (errorDetails != null)
            ExpansionTile(
              title: const Text('Details'),
              tilePadding: EdgeInsets.zero,
              childrenPadding: const EdgeInsets.only(bottom: 8),
              expandedAlignment: Alignment.centerLeft,
              children: [
                SelectableText(errorDetails!, style: t.bodySmall),
                Text('Settings → Connection test can help find the cause.', style: t.bodySmall),
              ],
            ),
        ]);
      default:
        if (p == null) return const SizedBox.shrink();
        final white = p['fen'].toString().split(' ')[1] == 'w';
        final last = p['last_move'];
        final mine = p['your_blunder'] == true;
        return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('${white ? 'White' : 'Black'} to move: find a move that doesn\'t lose.',
              style: t.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
          if (p['check'] == true)
            Text("You're in check.", style: t.bodyMedium?.copyWith(color: const Color(0xFFD32F2F), fontWeight: FontWeight.w700)),
          if (last != null)
            Text('${white ? 'Black' : 'White'} just played ${white ? '…' : ''}${last['san']}.', style: t.bodyMedium),
          if (mine) Text('From your game: you blundered here.', style: t.bodyMedium),
          Text('Puzzle rating ${ratingText(p['rating'] as Map)}', style: t.bodySmall),
        ]);
    }
  }

  Widget _clockBar(BuildContext context) {
    if (puzzle!['clock'] == 'untimed') {
      final s = left.floor();
      return Row(children: [
        const Expanded(child: Text('Untimed: take your time')),
        Text('${s ~/ 60}:${(s % 60).toString().padLeft(2, '0')}',
            style: const TextStyle(fontFeatures: [FontFeature.tabularFigures()])),
      ]);
    }
    final limit = (puzzle!['time_limit'] as num).toDouble();
    final low = left < (limit / 3 < 5 ? limit / 3 : 5);
    return Row(children: [
      Expanded(
        child: ClipRRect(
          borderRadius: BorderRadius.circular(4),
          child: LinearProgressIndicator(
            value: left / limit,
            minHeight: 10,
            color: low ? const Color(0xFFD32F2F) : Theme.of(context).colorScheme.primary,
          ),
        ),
      ),
      const SizedBox(width: 8),
      SizedBox(
        width: 48,
        child: Text('${left.toStringAsFixed(left < 10 ? 1 : 0)}s',
            textAlign: TextAlign.right, style: const TextStyle(fontFeatures: [FontFeature.tabularFigures()])),
      ),
    ]);
  }

  List<Widget> _result(BuildContext context, Map r) {
    final t = Theme.of(context).textTheme;
    final time = r['time'] as Map;
    final moves = (r['moves'] as List).cast<Map>();
    final best = moves.first;
    final mine = moves.where((m) => m['uci'] == played).firstOrNull;
    final game = r['game'] as Map;
    final (title, sub) = time['timed_out'] == true
        ? _headlines['timeout']!
        : r['outcome'] == 'pass' && r['classification'] == 'best'
            ? ('Best move!', "That's the engine's top choice.")
            : _headlines[r['outcome']] ?? ('', '');
    final colour = switch (r['outcome']) {
      'pass' => const Color(0xFF2E7D32),
      'partial' => const Color(0xFFE09B12),
      _ => const Color(0xFFD32F2F),
    };
    final who = game['your_blunder'] == true
        ? 'you'
        : game['mover_elo'] != null
            ? 'a ${game['mover_elo']}-rated player'
            : 'the player';
    final streak = r['streak'] as Map?;
    final badges = (r['new_badges'] as List? ?? []).cast<Map>();
    String delta(Map before, Map after) {
      final d = (after['elo'] as num) - (before['elo'] as num);
      return '${d > 0 ? '+' : ''}$d';
    }

    return [
      Card(
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title, style: t.headlineSmall?.copyWith(color: colour, fontWeight: FontWeight.w800)),
            Text(sub),
            if (streak != null && (streak['current'] as int) >= 2)
              Text('🔥 ${streak['current']} in a row${streak['new_best'] == true ? ' · new personal best!' : ' · best ${streak['best']}'}',
                  style: const TextStyle(fontWeight: FontWeight.w700)),
            if (streak != null && (streak['current'] as int) < 2 && ((streak['ended'] ?? 0) as int) >= 2)
              Text('That ends a streak of ${streak['ended']}. Best: ${streak['best']}.', style: t.bodySmall),
            for (final b in badges)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text('${b['icon']} New badge: ${b['name']}. ${b['desc']}.',
                    style: const TextStyle(fontWeight: FontWeight.w600)),
              ),
            const SizedBox(height: 8),
            Text(mine != null
                ? 'You played ${mine['san']} (${fmtEval(mine)}, −${(mine['loss'] as num).toStringAsFixed(1)}% win chance) '
                    'in ${(time['used'] as num).toStringAsFixed(1)}s${puzzle?['clock'] == 'untimed' ? '' : ' of ${time['limit']}s'}.'
                    '${best['uci'] != played ? ' Best was ${best['san']} (${fmtEval(best)}).' : ''}'
                : 'No move in ${time['limit']}s. Best was ${best['san']} (${fmtEval(best)}).'),
            const SizedBox(height: 6),
            Text('In the game, $who played ${game['blunder_san']}??, throwing away '
                '${(game['blunder_loss'] as num).toStringAsFixed(0)}% win chance.'),
            if (game['url'] != null)
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton(
                  style: TextButton.styleFrom(padding: EdgeInsets.zero),
                  onPressed: () => launchUrl(Uri.parse(game['url'] as String)),
                  child: const Text('See the game'),
                ),
              ),
            const SizedBox(height: 6),
            Text(r['rated'] == true
                ? 'Your rating ${ratingText(r['user']['after'])} (${delta(r['user']['before'], r['user']['after'])}) · '
                    'puzzle ${ratingText(r['puzzle']['after'])} (${delta(r['puzzle']['before'], r['puzzle']['after'])})'
                : 'Already attempted: not rated.'),
          ]),
        ),
      ),
      const SizedBox(height: 8),
      Card(
        child: Column(children: [
          for (final m in moves)
            ListTile(
              dense: true,
              selected: m['uci'] == played,
              title: Text('${m['san']}${m['uci'] == game['blunder_uci'] ? '  ⟵ played in game' : m['uci'] == played ? '  ⟵ you' : ''}'),
              subtitle: Text('${fmtEval(m)} · win ${(m['win'] as num).toStringAsFixed(0)}%'),
              trailing: _Tag(m['classification'] as String),
            ),
        ]),
      ),
    ];
  }
}

class _Tag extends StatelessWidget {
  final String kind;
  const _Tag(this.kind);

  @override
  Widget build(BuildContext context) {
    final colour = switch (kind) {
      'best' || 'good' => const Color(0xFF2E7D32),
      'inaccuracy' => const Color(0xFFE09B12),
      _ => const Color(0xFFD32F2F),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(color: colour.withValues(alpha: .15), borderRadius: BorderRadius.circular(10)),
      child: Text(kind, style: TextStyle(color: colour, fontWeight: FontWeight.w600, fontSize: 12)),
    );
  }
}
