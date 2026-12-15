# Android platform requirements (verified on the device, never assumed)

Sources: Android accessibility and Material 3 guidance (developer.android.com/guide/topics/ui/accessibility, m3.material.io),
`impeccable-native-references/references/android.md`. Values come from the device the harness measures at capture time
(`env` in each `device_capture` record: px, dpi, font scale, animator scale, night mode, system bar frames).

| Area | Requirement | How it is checked |
|---|---|---|
| Touch targets | every tappable element at least 48×48 dp (dp = px × 160 / measured dpi) | harness finding `touch-target` |
| Text | sizes in sp / scalable; layouts survive font scale 1.3 and 2.0 without clipping | capture at the operator-set font scale; `clipping` findings |
| Colour | semantic roles from the token table; light and dark themes; never colour as the only signal | design contract G1-G3, G6; dark-mode capture |
| Back | system Back (and predictive back) returns to the previous screen with state intact; Flutter `PopScope`, never block Back without a confirmation the user can see | O7 in app-design-review |
| Insets | edge-to-edge: content and controls clear the status and navigation bars (`SafeArea` / `WindowInsets`) | harness finding `insets` |
| Navigation | 3-5 top destinations: bottom `NavigationBar` under 600 dp width, `NavigationRail` from 600 dp; other screens push with a top app bar and Up | review of captures |
| TalkBack | every control has a label (`Semantics`/`contentDescription`), decorative images excluded, reading order follows the visual order | harness finding `label`; element list |
| Motion | 300 ms or less; none when the animator scale is 0 (Flutter `MediaQuery.disableAnimations`) | env `animator_scale` |
| Icons | one icon family (Material Symbols or a declared library), 24 dp, outlined/filled used consistently for state | DESIGN.md Assets / iconography |
