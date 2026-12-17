// On the real iOS simulator / Android emulator (CI): screenshot every screen state as the harness captures prototype
// evidence (SCR-nn-<state>.png), and walk the add-expense journey by tapping, since a rendered route does not prove that
// navigation works (ADR-0019 §13).
import 'dart:io' show Platform;
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:harness_fixture/main.dart';

const shots = {'/SCR-01': 'SCR-01-default', '/SCR-01-empty': 'SCR-01-empty', '/SCR-02': 'SCR-02-default', '/SCR-02-invalid': 'SCR-02-invalid'};

void main() {
  final binding = IntegrationTestWidgetsFlutterBinding.ensureInitialized();
  // Android draws Flutter into a surface the screenshot API cannot read until it is converted; the conversion is reset after
  // every test (found on the emulator: "Call convertFlutterSurfaceToImage() before taking a screenshot")
  Future<void> shot(WidgetTester tester, String name) async {
    if (Platform.isAndroid) { await binding.convertFlutterSurfaceToImage(); await tester.pumpAndSettle(); }
    await binding.takeScreenshot(name);
  }

  for (final e in shots.entries) {
    testWidgets('capture ${e.value}', (tester) async {
      await tester.pumpWidget(ExpenseApp(initialRoute: e.key));
      await tester.pumpAndSettle();
      await shot(tester, e.value);
    });
  }

  testWidgets('journey: add 10 and 5 in Food by tapping, Food shows 15.00', (tester) async {
    await tester.pumpWidget(const ExpenseApp(initialRoute: '/SCR-01-empty'));
    await tester.pumpAndSettle();
    for (final v in ['10', '5']) {
      await tester.tap(find.byKey(const Key('add')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const Key('amount')), v);
      await tester.testTextInput.receiveAction(TextInputAction.done);
      await tester.tap(find.byKey(const Key('save')));
      await tester.pumpAndSettle();
    }
    expect(find.descendant(of: find.byKey(const Key('category-Food')), matching: find.text('15.00')), findsOneWidget);
    await shot(tester, 'journey-after-two-adds');
  });
}
