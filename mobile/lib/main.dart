import 'package:flutter/material.dart';

import 'api.dart';
import 'licences.dart';
import 'prefs.dart';
import 'screens/leaderboard_screen.dart';
import 'screens/play_screen.dart';
import 'screens/profile_screen.dart';
import 'screens/settings_screen.dart';

const accent = Color(0xFFE2557F);
const ink = Color(0xFF15171C);

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  registerLicences();
  runApp(DontBlunderApp(api: Api(), prefs: await Prefs.load()));
}

class DontBlunderApp extends StatelessWidget {
  final Api api;
  final Prefs prefs;
  const DontBlunderApp({super.key, required this.api, required this.prefs});

  ThemeData _theme(Brightness b) => ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: accent, brightness: b, primary: accent),
        scaffoldBackgroundColor: b == Brightness.dark ? ink : null,
        useMaterial3: true,
      );

  @override
  Widget build(BuildContext context) => MaterialApp(
        title: "Don't Blunder??",
        theme: _theme(Brightness.light),
        darkTheme: _theme(Brightness.dark),
        home: Home(api: api, prefs: prefs),
      );
}

class Home extends StatefulWidget {
  final Api api;
  final Prefs prefs;
  const Home({super.key, required this.api, required this.prefs});

  @override
  State<Home> createState() => _HomeState();
}

class _HomeState extends State<Home> {
  int tab = 0;
  // Built when first opened, then kept, so a puzzle in progress survives a tab switch.
  final _screens = <int, Widget>{};

  @override
  void initState() {
    super.initState();
    widget.api.addListener(_onApi);
  }

  @override
  void dispose() {
    widget.api.removeListener(_onApi);
    super.dispose();
  }

  void _onApi() {
    if (!widget.api.sessionEnded || !mounted) return;
    widget.api.sessionEnded = false;
    ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('Your session ended, so you\'re playing as a guest. Sign in on the Profile tab.')));
  }

  Widget _screen(int i) => _screens.putIfAbsent(i, () => switch (i) {
        0 => PlayScreen(api: widget.api, prefs: widget.prefs),
        1 => LeaderboardScreen(api: widget.api),
        2 => ProfileScreen(api: widget.api),
        _ => SettingsScreen(api: widget.api, prefs: widget.prefs),
      });

  @override
  Widget build(BuildContext context) {
    _screen(tab);
    return Scaffold(
      body: IndexedStack(
        index: tab,
        children: [for (var i = 0; i < 4; i++) _screens[i] ?? const SizedBox.shrink()],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: tab,
        onDestinationSelected: (i) => setState(() {
          // Reopening Leaderboard or Profile refreshes it.
          if (i == 1 || i == 2) _screens.remove(i);
          tab = i;
        }),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.extension), label: 'Puzzles'),
          NavigationDestination(icon: Icon(Icons.leaderboard), label: 'Leaderboard'),
          NavigationDestination(icon: Icon(Icons.person), label: 'Profile'),
          NavigationDestination(icon: Icon(Icons.settings), label: 'Settings'),
        ],
      ),
    );
  }
}
