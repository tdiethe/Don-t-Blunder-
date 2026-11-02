import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

/// A pretend server for the app's tests: routes "METHOD /path" to handlers,
/// checks bearer tokens, and records requests.
class FakeServer {
  final tokens = <String>{};
  final requests = <http.Request>[];
  final routes = <String, Object? Function(http.Request)>{};
  var _n = 0;

  FakeServer() {
    routes['POST /api/app/session'] = (_) {
      final t = 'guest${++_n}';
      tokens.add(t);
      return {'token': t};
    };
    routes['GET /api/me'] = (_) => {'user': me};
  }

  Map<String, dynamic> me = {
    'rating': {'elo': 1500, 'provisional': true},
    'attempts': 0,
    'passes': 0,
    'name': 'Guest',
    'signed_in': false,
    'accounts': [],
  };

  http.Client get client => MockClient((req) async {
        requests.add(req);
        final key = '${req.method} ${req.url.path}';
        final auth = req.headers['authorization'];
        if (key != 'POST /api/app/session' && key != 'POST /api/app/token' &&
            (auth == null || !tokens.contains(auth.substring(7)))) {
          return http.Response(jsonEncode({'detail': 'Your session has ended.'}), 401);
        }
        final handler = routes[key];
        if (handler == null) return http.Response(jsonEncode({'detail': 'Not found'}), 404);
        final out = handler(req);
        if (out is http.Response) return out;
        return http.Response(jsonEncode(out), 200, headers: {'content-type': 'application/json'});
      });
}
