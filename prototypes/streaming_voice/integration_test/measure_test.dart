import 'dart:convert';

import 'package:flutter_soloud/flutter_soloud.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:streaming_voice/bench.dart';

/// Runs every measurement on a device and prints each as a line of JSON.
void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('measure', (tester) async {
    await tester.runAsync(() async {
      await startEngine();
      final rows = <Row>[];
      for (final measure in measurements) {
        final row = await measure();
        // ignore: avoid_print
        print('RESULT ${jsonEncode(row)}');
        rows.add(row);
      }
      // What the recommended setup must keep to.
      for (final row in rows) {
        if (row['arrival'] == 'steady' &&
            row['prebufferMs'] == 300 &&
            row['joining'] == 'streamPerSentence') {
          expect(row['midSentenceMs'], isEmpty, reason: '$row');
          expect(row['heardMs'], closeTo(3600, 30), reason: '$row');
        }
        if (row['test'] == 'interruption') {
          expect(row['silentAfterMs'] ?? 0, lessThan(100), reason: '$row');
          expect(row['nextReplyHz'], closeTo(660, 10), reason: '$row');
        }
      }
      SoLoud.instance.deinit();
    });
  }, timeout: const Timeout(Duration(minutes: 8)));
}
