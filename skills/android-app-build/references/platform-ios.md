# iOS platform requirements

Sources: Apple Human Interface Guidelines (developer.apple.com/design/human-interface-guidelines: layout, typography,
accessibility, navigation, SF Symbols), `impeccable-native-references/references/ios.md`.

| Area | Requirement |
|---|---|
| Hit regions | at least 44×44 pt |
| Text | Dynamic Type text styles; layouts hold at the accessibility sizes |
| Safe areas | content inside the safe area; no control under the home indicator or the Dynamic Island |
| Navigation | tab bar for top-level destinations, navigation stack with a back button and the edge-swipe back gesture; sheets for modal tasks |
| Appearance | light and dark appearance from semantic colours |
| VoiceOver | every control labelled, traits correct, decorative images hidden |
| Motion | honour Reduce Motion (cross-fades instead of movement) |
| Symbols | SF Symbols or a declared library; never Android Material icons on iOS |

Flutter: share logic and tokens; use `Platform.isIOS` (or adaptive constructors) for navigation, back behaviour, sheets and switches.

**Verification:** iOS runtime behaviour is verified only on iOS (a simulator or device with macOS and Xcode). On Linux it is
BLOCKED: never present Android captures as iOS evidence.
