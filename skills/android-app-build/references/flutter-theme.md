# Flutter: implementing the DESIGN.md tokens

- One file, `lib/theme/tokens.dart` (the only file with colour literals): every token as `Color(0xFFRRGGBB)` for light and dark, exactly the DESIGN.md hex values.
- `lib/theme/theme.dart` builds `ThemeData` for light and dark from those tokens: `ColorScheme(...)` with every role set explicitly (`ColorScheme.fromSeed` alone does not implement the tokens), `textTheme` from the type scale, component themes (cards, buttons, navigation bar, bottom sheets) from the components section.
- `MaterialApp(theme: light, darkTheme: dark, themeMode: ThemeMode.system)`.
- Fonts DESIGN.md names are bundled under `fonts:` in pubspec.yaml from files you have the licence for (record them as assets), or DESIGN.md says why the system font serves the product.
- Assets declared under `assets:` and loaded by the code that renders them (`Image.asset`, `SvgPicture.asset` only if `flutter_svg` is already in the pub cache, or `CustomPaint` for native drawing).
- Screens read colours from `Theme.of(context).colorScheme` / the tokens, never literals.
