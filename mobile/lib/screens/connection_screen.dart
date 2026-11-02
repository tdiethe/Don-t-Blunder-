import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';

import '../api.dart';

/// One request to try, and how it went.
class Check {
  final String name, method, url;
  final http.Client client;
  final bool Function(int status) ok;
  String? result;
  bool? passed;
  Check(this.name, this.method, this.url, this.client, {bool Function(int)? ok})
      : ok = ok ?? ((s) => s < 400);
}

/// The requests the connection test makes. None of them signs in or creates
/// anything: the POST sends a made-up sign-in code, which the server turns down.
List<Check> connectionChecks(String base, {http.Client? platform, http.Client? dart}) {
  platform ??= platformClient();
  dart ??= IOClient();
  return [
    Check('Server health (GET)', 'GET', '$base/api/health', platform),
    Check('Server, a POST request', 'POST', '$base/api/app/token', platform, ok: (s) => s == 400),
    Check('Server health, with Dart\'s own HTTP client', 'GET', '$base/api/health', dart),
    Check('Another website (example.com)', 'GET', 'https://example.com/', platform),
  ];
}

Future<void> runCheck(Check c, {Duration timeout = const Duration(seconds: 15)}) async {
  final watch = Stopwatch()..start();
  try {
    final uri = Uri.parse(c.url);
    final r = await (c.method == 'GET'
            ? c.client.get(uri)
            : c.client.post(uri, headers: {'Content-Type': 'application/json'}, body: '{"code":"connection-test"}'))
        .timeout(timeout);
    c.passed = c.ok(r.statusCode);
    c.result = 'HTTP ${r.statusCode} in ${watch.elapsedMilliseconds} ms';
  } on TimeoutException {
    c.passed = false;
    c.result = 'No answer in ${timeout.inSeconds} s';
  } catch (e) {
    c.passed = false;
    c.result = '${e.runtimeType} after ${watch.elapsedMilliseconds} ms: $e';
  }
}

/// Settings → Connection test: a few requests, to tell a network that blocks the
/// app from a problem with the server.
class ConnectionScreen extends StatefulWidget {
  final String base;
  final List<Check>? checks; // for tests
  const ConnectionScreen({super.key, required this.base, this.checks});

  @override
  State<ConnectionScreen> createState() => _ConnectionScreenState();
}

class _ConnectionScreenState extends State<ConnectionScreen> {
  late List<Check> checks;
  bool running = false;

  @override
  void initState() {
    super.initState();
    _run();
  }

  Future<void> _run() async {
    setState(() {
      checks = widget.checks ?? connectionChecks(widget.base);
      for (final c in checks) {
        c.result = null;
        c.passed = null;
      }
      running = true;
    });
    for (final c in checks) {
      await runCheck(c);
      if (!mounted) return;
      setState(() {});
    }
    setState(() => running = false);
  }

  String get _report => [
        'Don\'t Blunder?? connection test',
        for (final c in checks) '${c.passed == true ? 'OK  ' : 'FAIL'} ${c.name}: ${c.method} ${c.url} (${c.client.runtimeType}) → ${c.result ?? '…'}',
      ].join('\n');

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Connection test')),
      body: ListView(padding: const EdgeInsets.all(12), children: [
        for (final c in checks)
          ListTile(
            leading: c.passed == null
                ? const SizedBox(width: 24, height: 24, child: CircularProgressIndicator(strokeWidth: 2))
                : Icon(c.passed! ? Icons.check_circle : Icons.error,
                    color: c.passed! ? const Color(0xFF2E7D32) : const Color(0xFFD32F2F)),
            title: Text(c.name),
            subtitle: Text('${c.method} ${c.url}\n${c.client.runtimeType}${c.result == null ? '' : ' → ${c.result}'}'),
            isThreeLine: true,
          ),
        const SizedBox(height: 12),
        Row(children: [
          Expanded(
            child: OutlinedButton(onPressed: running ? null : _run, child: const Text('Run again')),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: FilledButton(
              onPressed: running
                  ? null
                  : () {
                      Clipboard.setData(ClipboardData(text: _report));
                      ScaffoldMessenger.of(context)
                          .showSnackBar(const SnackBar(content: Text('Copied. Paste it wherever you like.')));
                    },
              child: const Text('Copy results'),
            ),
          ),
        ]),
      ]),
    );
  }
}
