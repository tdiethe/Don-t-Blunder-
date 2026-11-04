import 'package:flutter/material.dart';

import '../api.dart';

const _boards = {'rating': 'Rating', 'streak': 'Streaks', 'storm': 'Storm'};

class LeaderboardScreen extends StatefulWidget {
  final Api api;
  const LeaderboardScreen({super.key, required this.api});

  @override
  State<LeaderboardScreen> createState() => _LeaderboardScreenState();
}

class _LeaderboardScreenState extends State<LeaderboardScreen> {
  String board = 'rating';
  Future<Map<String, dynamic>>? data;

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _load() => setState(() {
        data = widget.api.get('/api/leaderboard?board=$board');
      });

  String _value(Map e) => switch (board) {
        'rating' => '${e['value']}',
        'streak' => '${e['value']} in a row',
        _ => '${e['value']} solved',
      };

  String _blurb(Map d) => switch (board) {
        'rating' => 'Ranked by a cautious TrueSkill score (rating − ${d['k']}σ), so a lucky streak '
            "can't put you on top. At least ${d['min_attempts']} rated puzzles to appear.",
        'streak' => 'Most rated puzzles in a row without an inaccuracy, blunder or timeout.',
        _ => 'Best Puzzle Storm runs: puzzles solved in three minutes.',
      };

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Leaderboard')),
      body: Column(children: [
        Padding(
          padding: const EdgeInsets.all(12),
          child: SegmentedButton<String>(
            segments: [for (final e in _boards.entries) ButtonSegment(value: e.key, label: Text(e.value))],
            selected: {board},
            onSelectionChanged: (s) {
              board = s.first;
              _load();
            },
          ),
        ),
        Expanded(
          child: FutureBuilder<Map<String, dynamic>>(
            future: data,
            builder: (context, snap) {
              if (snap.hasError) {
                return Center(child: Text('${snap.error}', textAlign: TextAlign.center));
              }
              if (!snap.hasData) return const Center(child: CircularProgressIndicator());
              final d = snap.data!;
              final entries = (d['entries'] as List).cast<Map>();
              final you = d['you'] as Map?;
              return RefreshIndicator(
                onRefresh: () async => _load(),
                child: ListView(children: [
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 16),
                    child: Text(_blurb(d), style: Theme.of(context).textTheme.bodySmall),
                  ),
                  if (entries.isEmpty)
                    const Padding(padding: EdgeInsets.all(24), child: Text('No one here yet.')),
                  for (final e in [...entries, ?you]) _row(context, e),
                ]),
              );
            },
          ),
        ),
      ]),
    );
  }

  Widget _row(BuildContext context, Map e) => ListTile(
        selected: e['you'] == true,
        leading: SizedBox(width: 36, child: Text('${e['rank']}', textAlign: TextAlign.right)),
        title: Text('${e['name']}${e['supporter'] == true ? ' ♥' : ''}${e['you'] == true ? ' (you)' : ''}'),
        subtitle: board == 'rating'
            ? Text('Rating ${e['elo']} ± ${e['sd']} · ${e['attempts']} puzzles')
            : board == 'streak' && (e['current'] ?? 0) > 0
                ? Text('Current: ${e['current']}')
                : null,
        trailing: Text(_value(e), style: const TextStyle(fontWeight: FontWeight.w700)),
      );
}
