import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:dont_blunder/api.dart';
import 'package:dont_blunder/auth.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fake_server.dart';

void main() {
  test('a fresh install starts a guest session and sends it as a bearer token', () async {
    final server = FakeServer();
    final store = MemoryTokenStore();
    final api = Api(base: 'https://x', client: server.client, store: store);
    await api.refreshMe();
    expect(store.token, 'guest1');
    expect(server.requests.last.headers['authorization'], 'Bearer guest1');
    expect(api.signedIn, isFalse);
    // A second launch reuses it.
    final again = Api(base: 'https://x', client: server.client, store: store);
    await again.refreshMe();
    expect(server.requests.where((r) => r.url.path == '/api/app/session'), hasLength(1));
  });

  test('an ended session carries on as a new guest', () async {
    final server = FakeServer();
    final api = Api(base: 'https://x', client: server.client, store: MemoryTokenStore('stale'));
    await api.refreshMe();
    expect(api.sessionEnded, isTrue);
    expect(server.requests.last.headers['authorization'], 'Bearer guest1');
  });

  test('server errors carry the message', () async {
    final server = FakeServer();
    final api = Api(base: 'https://x', client: server.client, store: MemoryTokenStore());
    expect(() => api.get('/api/nope'), throwsA(isA<ApiError>().having((e) => e.message, 'message', 'Not found')));
  });

  group('sign-in', () {
    late FakeServer server;
    late Api api;
    String? opened;

    setUp(() {
      server = FakeServer();
      server.routes['POST /api/app/link-code'] = (_) => {'code': 'L1'};
      server.routes['POST /api/app/token'] = (req) {
        if (!req.body.contains('"T1"')) return {'detail': 'expired'};
        server.tokens.add('signed');
        return {'token': 'signed'};
      };
      api = Api(base: 'https://x', client: server.client, store: MemoryTokenStore());
    });

    test('swaps the code for a session token', () async {
      final r = await signIn(api, 'google', webAuth: (url) async {
        opened = url;
        server.me = {...server.me, 'signed_in': true};
        return 'dontblunder://auth?code=T1';
      });
      expect(r, isA<SignedIn>());
      expect(Uri.parse(opened!).path, '/auth/google/login');
      expect(Uri.parse(opened!).queryParameters, {'app': 'L1', 'next': '/profile'});
      expect(server.requests.last.headers['authorization'], 'Bearer signed');
      expect(api.signedIn, isTrue);
    });

    test('passes on a merge offer or an error', () async {
      expect(await signIn(api, 'lichess', webAuth: (_) async => 'dontblunder://auth?merge=M9'),
          isA<MergeOffer>().having((m) => m.token, 'token', 'M9'));
      expect(await signIn(api, 'lichess', webAuth: (_) async => 'dontblunder://auth?error=cancelled'),
          isA<Cancelled>());
      expect(await signIn(api, 'lichess', webAuth: (_) async => 'dontblunder://auth?error=expired'),
          isA<SignInFailed>());
    });
  });

  group('sign in with Apple', () {
    late FakeServer server;
    late Api api;
    Map<String, dynamic>? sent;

    setUp(() {
      server = FakeServer();
      sent = null;
      server.routes['POST /api/app/apple'] = (req) {
        sent = jsonDecode(req.body) as Map<String, dynamic>;
        if (sent!['identity_token'] == 'merge-me') return {'merge': 'M1'};
        server.tokens.add('apple-session');
        return {'token': 'apple-session'};
      };
      api = Api(base: 'https://x', client: server.client, store: MemoryTokenStore());
    });

    test('sends the token, code, raw nonce and name; Apple saw the nonce hashed', () async {
      String? hashed;
      final r = await signInWithApple(api, sheet: (h) async {
        hashed = h;
        return (identityToken: 'tok', code: 'c1', name: 'Ann Lee');
      });
      expect(r, isA<SignedIn>());
      expect(sent!['identity_token'], 'tok');
      expect(sent!['name'], 'Ann Lee');
      expect(sent!['authorization_code'], 'c1');
      expect(hashed, sha256.convert(utf8.encode(sent!['nonce'] as String)).toString());
      expect(server.requests.last.headers['authorization'], 'Bearer apple-session');
    });

    test('cancelled, merge offers, and no name', () async {
      expect(await signInWithApple(api, sheet: (_) async => null), isA<Cancelled>());
      expect(sent, isNull);
      final r = await signInWithApple(api, sheet: (_) async => (identityToken: 'merge-me', code: null, name: null));
      expect(r, isA<MergeOffer>().having((m) => m.token, 'token', 'M1'));
      expect(sent!.containsKey('name'), isFalse);
      expect(sent!.containsKey('authorization_code'), isFalse);
      expect(newNonce(), isNot(newNonce()));
    });
  });
}
