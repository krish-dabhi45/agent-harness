// Expense prototype for CI (tests/fixtures/expense PRD-1/PRD-2): SCR-01 Expenses (default, empty), SCR-02 Add expense
// (default, invalid). Every state is an initial route, as android-app-build §4 asks of a prototype.
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

// DESIGN.md tokens (tests/fixtures/expense/DESIGN.md), light and dark.
class Tokens {
  static const bg = [Color(0xFFFAFAFA), Color(0xFF121212)];
  static const surface = [Color(0xFFFFFFFF), Color(0xFF1E1E1E)];
  static const ink = [Color(0xFF1D1D1D), Color(0xFFE8E8E8)];
  static const inkMuted = [Color(0xFF666666), Color(0xFFAAAAAA)];
  static const brand = [Color(0xFF2E7D32), Color(0xFF81C784)];
  static const onBrand = [Color(0xFFFFFFFF), Color(0xFF1D1D1D)];
  static const danger = [Color(0xFFC62828), Color(0xFFEF9A9A)];
}

ThemeData theme(Brightness b) {
  final i = b == Brightness.light ? 0 : 1;
  return ThemeData(
    brightness: b,
    scaffoldBackgroundColor: Tokens.bg[i],
    colorScheme: ColorScheme(
      brightness: b,
      primary: Tokens.brand[i], onPrimary: Tokens.onBrand[i],
      primaryContainer: Tokens.brand[i], onPrimaryContainer: Tokens.onBrand[i],
      secondary: Tokens.brand[i], onSecondary: Tokens.onBrand[i],
      secondaryContainer: Tokens.surface[i], onSecondaryContainer: Tokens.ink[i],
      error: Tokens.danger[i], onError: Tokens.onBrand[i],
      surface: Tokens.surface[i], onSurface: Tokens.ink[i],
    ),
  );
}

class Expense {
  const Expense(this.amount, this.category);
  final double amount;
  final String category;
}

// PROTOTYPE: fixture data instead of persistence.
const fixture = [Expense(12.50, 'Food'), Expense(30, 'Travel'), Expense(4.20, 'Food')];

void main() {
  // PROTOTYPE: the platform's initial route selects one screen state (device_launch route=, or the test).
  runApp(ExpenseApp(initialRoute: WidgetsBinding.instance.platformDispatcher.defaultRouteName));
}

class ExpenseApp extends StatefulWidget {
  const ExpenseApp({super.key, this.initialRoute = '/'});
  final String initialRoute;
  @override
  State<ExpenseApp> createState() => _ExpenseAppState();
}

class _ExpenseAppState extends State<ExpenseApp> {
  // a route's page is not rebuilt by this State's setState: screens listen to the store instead
  late final items = ValueNotifier<List<Expense>>(widget.initialRoute == '/SCR-01-empty' ? [] : [...fixture]);

  @override
  void dispose() { items.dispose(); super.dispose(); }

  Route<void> _route(RouteSettings s) {
    final name = s.name == '/' ? '/SCR-01' : s.name!;
    Widget page = switch (name) {
      '/SCR-02' => AddScreen(onSave: _add),
      '/SCR-02-invalid' => AddScreen(onSave: _add, showInvalid: true),
      _ => ExpensesScreen(items: items),
    };
    return MaterialPageRoute(builder: (_) => page, settings: RouteSettings(name: name));
  }

  void _add(Expense e) => items.value = [e, ...items.value];

  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'Expenses',
        theme: theme(Brightness.light),
        darkTheme: theme(Brightness.dark),
        // only the requested state: a route like /SCR-02 must not stack /SCR-01 under it
        onGenerateInitialRoutes: (r) => [_route(RouteSettings(name: r))],
        initialRoute: widget.initialRoute,
        onGenerateRoute: _route,
      );
}

String money(double v) => v.toStringAsFixed(2);

class ExpensesScreen extends StatelessWidget {
  const ExpensesScreen({super.key, required this.items});
  final ValueListenable<List<Expense>> items;

  @override
  Widget build(BuildContext context) => ValueListenableBuilder(valueListenable: items, builder: (context, list, _) => _page(context, list));

  Widget _page(BuildContext context, List<Expense> items) {
    final t = Theme.of(context);
    final total = items.fold<double>(0, (a, e) => a + e.amount);
    final byCategory = <String, double>{};
    for (final e in items) {
      byCategory[e.category] = (byCategory[e.category] ?? 0) + e.amount;
    }
    return Scaffold(
      appBar: AppBar(title: const Text('Expenses')),
      floatingActionButton: FloatingActionButton.extended(
        key: const Key('add'),
        onPressed: () => Navigator.of(context).pushNamed('/SCR-02'),
        icon: const Icon(Icons.add),
        label: const Text('Add expense'),
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Text('This month', style: t.textTheme.titleMedium),
          Text(money(total), key: const Key('total'), style: t.textTheme.displayMedium?.copyWith(color: t.colorScheme.primary)),
          const SizedBox(height: 16),
          if (items.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 48),
              child: Text('No expenses yet. Add your first one.', key: const Key('empty'), style: t.textTheme.bodyLarge),
            )
          else ...[
            for (final c in byCategory.entries)
              ListTile(key: Key('category-${c.key}'), title: Text(c.key), trailing: Text(money(c.value), style: t.textTheme.titleMedium)),
            const Divider(),
            for (final e in items) ListTile(title: Text(e.category), trailing: Text(money(e.amount))),
          ],
        ],
      ),
    );
  }
}

class AddScreen extends StatefulWidget {
  const AddScreen({super.key, required this.onSave, this.showInvalid = false});
  final void Function(Expense) onSave;
  final bool showInvalid;
  @override
  State<AddScreen> createState() => _AddScreenState();
}

class _AddScreenState extends State<AddScreen> {
  final amount = TextEditingController();
  String category = 'Food';
  late bool invalid = widget.showInvalid;

  void _save() {
    final v = double.tryParse(amount.text.trim());
    if (v == null || v <= 0) return setState(() => invalid = true);
    widget.onSave(Expense(v, category));
    Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Add expense')),
        body: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            TextField(
              key: const Key('amount'),
              controller: amount,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: InputDecoration(labelText: 'Amount', errorText: invalid ? 'Enter an amount above 0, like 12.50' : null),
            ),
            const SizedBox(height: 16),
            Wrap(spacing: 8, children: [
              for (final c in const ['Food', 'Travel', 'Home'])
                ChoiceChip(key: Key('chip-$c'), label: Text(c), selected: category == c, onSelected: (_) => setState(() => category = c)),
            ]),
            const SizedBox(height: 24),
            SizedBox(height: 48, child: FilledButton(key: const Key('save'), onPressed: _save, child: const Text('Save'))),
          ]),
        ),
      );
}
