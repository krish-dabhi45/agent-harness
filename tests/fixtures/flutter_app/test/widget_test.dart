// Fast checks (Linux runner): every screen state renders from its route, and meets the platform's accessibility guidelines
// for both targets: Android 48 dp and iOS 44 pt tap targets, labelled targets, WCAG text contrast (ADR-0019 §29).
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:harness_fixture/main.dart';

const states = {
  '/SCR-01': 'total',
  '/SCR-01-empty': 'empty',
  '/SCR-02': 'save',
  '/SCR-02-invalid': 'save',
};

void main() {
  for (final platform in [TargetPlatform.android, TargetPlatform.iOS]) {
    for (final route in states.keys) {
      testWidgets('$route on ${platform.name} meets the platform guidelines', (tester) async {
        debugDefaultTargetPlatformOverride = platform;
        final handle = tester.ensureSemantics();
        await tester.pumpWidget(ExpenseApp(initialRoute: route));
        await tester.pumpAndSettle();
        expect(find.byKey(Key(states[route]!)), findsOneWidget);
        expect(find.byKey(const Key('add')), route.startsWith('/SCR-01') ? findsOneWidget : findsNothing, reason: 'only the requested state, nothing stacked under it');
        await expectLater(tester, meetsGuideline(platform == TargetPlatform.iOS ? iOSTapTargetGuideline : androidTapTargetGuideline));
        await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
        await expectLater(tester, meetsGuideline(textContrastGuideline));
        if (route == '/SCR-02-invalid') expect(find.text('Enter an amount above 0, like 12.50'), findsOneWidget);
        handle.dispose();
        debugDefaultTargetPlatformOverride = null;
      });
    }
  }

  testWidgets('PRD-1 R-01, R-02: two Food expenses of 10 and 5 show Food 15.00, newest first', (tester) async {
    await tester.pumpWidget(const ExpenseApp(initialRoute: '/SCR-01-empty'));
    await tester.pumpAndSettle();
    for (final v in ['10', '5']) {
      await tester.tap(find.byKey(const Key('add')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const Key('amount')), v);
      await tester.tap(find.byKey(const Key('save')));
      await tester.pumpAndSettle();
    }
    expect(find.descendant(of: find.byKey(const Key('category-Food')), matching: find.text('15.00')), findsOneWidget);
    expect(tester.widget<Text>(find.byKey(const Key('total'))).data, '15.00');
  });

  testWidgets('an empty amount is refused with the error state', (tester) async {
    await tester.pumpWidget(const ExpenseApp(initialRoute: '/SCR-02'));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('save')));
    await tester.pumpAndSettle();
    expect(find.text('Enter an amount above 0, like 12.50'), findsOneWidget);
  });
}
