import 'dart:io' show Platform;

import 'package:flutter/material.dart';
import 'package:sign_in_with_apple/sign_in_with_apple.dart';

import '../api.dart';
import '../auth.dart';

/// Your profile: rating, streaks, badges, and signing in (or linking another way
/// to sign in), signing out and deleting your account.
const _labels = {'lichess': 'Lichess', 'google': 'Google', 'chesscom': 'Chess.com', 'apple': 'Apple'};

class ProfileScreen extends StatefulWidget {
  final Api api;
  final WebAuth? webAuth; // for tests
  final AppleAuth? appleAuth; // for tests
  final bool? offerApple; // for tests; otherwise on iOS
  const ProfileScreen({super.key, required this.api, this.webAuth, this.appleAuth, this.offerApple});

  @override
  State<ProfileScreen> createState() => _ProfileScreenState();
}

class _ProfileScreenState extends State<ProfileScreen> {
  Future<(Map<String, dynamic>, List)>? data;
  bool busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _load() => setState(() {
        data = () async {
          final profile = await widget.api.get('/api/profile');
          final providers = await widget.api.getAny('/api/auth/providers') as List;
          return (profile, providers);
        }();
      });

  void _say(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
  }

  Future<void> _signIn(String provider) async {
    setState(() => busy = true);
    final SignInResult r;
    if (provider == 'apple') {
      r = widget.appleAuth == null
          ? await signInWithApple(widget.api)
          : await signInWithApple(widget.api, sheet: widget.appleAuth!);
    } else {
      r = widget.webAuth == null
          ? await signIn(widget.api, provider)
          : await signIn(widget.api, provider, webAuth: widget.webAuth!);
    }
    if (!mounted) return;
    setState(() => busy = false);
    switch (r) {
      case SignedIn():
        _say('Signed in.');
        _load();
      case MergeOffer(:final token):
        await _offerMerge(token);
      case SignInFailed(:final message):
        _say(message);
      case Cancelled():
        break;
    }
  }

  Future<void> _offerMerge(String token) async {
    Map<String, dynamic> offer;
    try {
      offer = await widget.api.get('/api/account/merge/$token');
    } on ApiError catch (e) {
      return _say(e.message);
    }
    if (!mounted) return;
    final other = offer['other'] as Map, keep = offer['keep'] as Map;
    String describe(Map a) => '${a['name']}: rating ${a['rating']['elo']}, ${a['attempts']} puzzles, '
        'signs in with ${(a['accounts'] as List).map((x) => x['label']).join(', ')}';
    final yes = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Merge accounts?'),
        content: Text('That ${offer['provider']} account already has its own Don\'t Blunder?? account.\n\n'
            'This one: ${describe(keep)}\n\nThe other: ${describe(other)}\n\n'
            'Merging combines them into this one: puzzles, Storm runs, clubs and streaks. '
            'It can\'t be undone.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Not now')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Merge')),
        ],
      ),
    );
    try {
      if (yes == true) {
        await widget.api.post('/api/account/merge/$token');
        _say('Merged.');
      } else {
        await widget.api.post('/api/account/merge/$token/cancel');
      }
    } on ApiError catch (e) {
      _say(e.message);
    }
    _load();
  }

  Future<void> _signOut() async {
    await widget.api.signOut();
    _say('Signed out. You can sign in again any time.');
    _load();
  }

  Future<void> _delete() async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Delete your account?'),
        content: const Text('This deletes your account and everything in it: your rating, puzzle history, '
            'Storm runs, clubs and imported games. It can\'t be undone.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: const Color(0xFFD32F2F)),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Delete'),
          ),
        ],
      ),
    );
    if (yes != true) return;
    try {
      await widget.api.deleteAccount();
      _say('Your account has been deleted.');
    } on ApiError catch (e) {
      _say(e.message);
    }
    _load();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Profile')),
      body: FutureBuilder<(Map<String, dynamic>, List)>(
        future: data,
        builder: (context, snap) {
          if (snap.hasError) return Center(child: Text('${snap.error}'));
          if (!snap.hasData) return const Center(child: CircularProgressIndicator());
          final (p, providers) = snap.data!;
          return RefreshIndicator(
            onRefresh: () async => _load(),
            child: ListView(padding: const EdgeInsets.all(12), children: _body(context, p, providers.cast<Map>())),
          );
        },
      ),
    );
  }

  List<Widget> _body(BuildContext context, Map p, List<Map> providers) {
    final t = Theme.of(context).textTheme;
    final rating = p['rating'] as Map, streak = p['streak'] as Map, storm = p['storm'] as Map;
    final badges = p['badges'] as Map? ?? {};
    final earned = (badges['earned'] as List? ?? []).cast<Map>();
    final upcoming = (badges['next'] as List? ?? []).cast<Map>();
    final accounts = (p['accounts'] as List).cast<Map>();
    final linked = accounts.map((a) => a['provider']).toSet();
    final signedIn = p['signed_in'] == true;

    Widget stat(Object? value, String label) => Expanded(
          child: Column(children: [
            Text('${value ?? '–'}', style: t.titleLarge?.copyWith(fontWeight: FontWeight.w800)),
            Text(label, style: t.bodySmall, textAlign: TextAlign.center),
          ]),
        );

    return [
      Text('${p['name']}${p['supporter'] == true ? ' ♥' : ''}', style: t.headlineSmall?.copyWith(fontWeight: FontWeight.w800)),
      Text(signedIn ? 'Playing since ${p['since']}' : 'Playing as a guest', style: t.bodySmall),
      const SizedBox(height: 12),
      Card(
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(children: [
            Row(children: [
              stat('${rating['elo']}${rating['provisional'] == true ? '?' : ''}', 'rating ± ${rating['sigma_elo']}'),
              stat(p['attempts'], 'puzzles'),
              stat(p['attempts'] == 0 ? null : '${(100 * (p['passes'] as num) / (p['attempts'] as num)).round()}%', 'safe'),
            ]),
            const SizedBox(height: 12),
            Row(children: [
              stat(streak['best'], 'best streak'),
              stat(streak['current'], 'current streak'),
              stat(storm['all_time'], 'best Storm'),
            ]),
            if (p['peak'] != null) ...[
              const SizedBox(height: 8),
              Text('Peak ${p['peak']} · lowest ${p['lowest']}', style: t.bodySmall),
            ],
          ]),
        ),
      ),
      if (earned.isNotEmpty || upcoming.isNotEmpty) ...[
        const SizedBox(height: 12),
        Text('Badges', style: t.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
        Wrap(spacing: 8, runSpacing: 8, children: [
          for (final b in earned)
            Tooltip(
              message: '${b['desc']}',
              child: Chip(avatar: Text('${b['icon']}'), label: Text('${b['name']}')),
            ),
        ]),
        for (final b in upcoming.take(4))
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Row(children: [
              Text('${b['icon']}  '),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('Next: ${b['name']}', style: t.bodySmall),
                  LinearProgressIndicator(value: ((b['have'] as num) / (b['need'] as num)).clamp(0, 1).toDouble()),
                ]),
              ),
            ]),
          ),
      ],
      const SizedBox(height: 16),
      Text(signedIn ? 'Sign-in & linked accounts' : 'Sign in', style: t.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
      Text(signedIn
          ? 'Link another way of signing in, to use whichever is handy.'
          : 'Sign in to keep your rating across devices and appear on the leaderboards. '
              'Your progress as a guest carries over.'),
      for (final a in accounts)
        ListTile(
          leading: const Icon(Icons.check_circle, color: Color(0xFF2E7D32)),
          title: Text('${_labels[a['provider']] ?? a['provider']}${a['username'] == null ? '' : ': ${a['username']}'}'),
        ),
      // Apple's own button, first, as Apple's guidelines ask.
      if ((widget.offerApple ?? Platform.isIOS) && !linked.contains('apple'))
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: SizedBox(
            height: 44,
            child: SignInWithAppleButton(
              text: signedIn ? 'Link Apple' : 'Sign in with Apple',
              style: Theme.of(context).brightness == Brightness.dark
                  ? SignInWithAppleButtonStyle.white
                  : SignInWithAppleButtonStyle.black,
              onPressed: busy ? () {} : () => _signIn('apple'),
            ),
          ),
        ),
      for (final pr in providers.where((x) => !linked.contains(x['key'])))
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: OutlinedButton(
            onPressed: busy ? null : () => _signIn(pr['key'] as String),
            child: Text('${signedIn ? 'Link' : 'Sign in with'} ${pr['label']}'),
          ),
        ),
      const SizedBox(height: 24),
      if (signedIn) OutlinedButton(onPressed: _signOut, child: const Text('Sign out')),
      TextButton(
        onPressed: _delete,
        style: TextButton.styleFrom(foregroundColor: const Color(0xFFD32F2F)),
        child: const Text('Delete account'),
      ),
    ];
  }
}
