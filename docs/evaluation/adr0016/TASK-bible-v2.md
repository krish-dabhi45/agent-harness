Build an original Android app, package `com.agentharness.bible`, from this task and the attached reference PRD.md (an
evidence-backed audit of a reference Bible/devotion app, with a `## Screen design` section per screen).

The design must be your own:
- Do not copy the reference's colours, icons, illustrations, branding or content text.
- Match or beat its structure and information hierarchy. DESIGN.md §6 holds the parity table, as the
  android-app-build skill says.
- No ads, accounts, network or analytics.

Acceptance is checked independently on the device after you finish, by a test you cannot see or change. It checks:
- the requirements below;
- touch targets of at least 48 dp;
- labelled controls;
- nothing off-screen.

Skills: load `android-app-build` first and follow its stages. Load `app-design-review` for the review stage. Load
`ui-ux-pro-max` and `impeccable-native-references` only during the design-contract stage.

Toolchain (fixed: the build sandbox has no network and no Gradle):
- Java with the Android platform SDK only; no third-party libraries. minSdk 26, targetSdk 35.
- SDK_DIR/build-tools/35.0.0 (aapt2, d8, zipalign, apksigner) and SDK_DIR/platforms/android-35/android.jar;
  JDK_DIR/bin (javac, keytool, java).
- `build.sh` (POSIX sh) at the workspace root produces `out/app.apk`. A working build.sh from an earlier attempt is in
  the workspace; keep it unless it fails.
- Run it with run_command.

Scripture data is real and is never written from memory:
- `kjv/chapters/` holds Psalms-23.txt, Psalms-80.txt, John-3.txt, Haggai-1.txt and Malachi-2.txt. Each line is a verse
  number, a space, then the text. Source: KJV, Project Gutenberg eBook #10; see kjv/chapters/SOURCE.txt.
- Copy them unchanged into the app's assets with `cp` through run_command, and read them at runtime.

Quiz questions are computed from the bundled verses: one word of a verse is blanked, and the options are that word plus
three words from other bundled verses.

Requirements. Each label must be visible as text or contentDescription; case is ignored. `[observed: …]` cites the
reference PRD; `[decided]` is this task's own decision, not a claim about the reference.

- **B1 Home**
  - A daily verse card: a bundled verse and its reference, for example "Psalms 80:19". [observed: verse card with
    "Psalms 80:19 >>" in the reference]
  - An "Amen" button. [observed: "Amen"]
  - Daily progress items "Pray" (x/2), "Study" (x/2) and "Quiz" (x/3); Pray starts at "0/2". [observed: "Pray", "0/2",
    "Study", "Quiz", "0/3"]
- **B10 Navigation** [decided; the reference has a bottom bar with "Today", "Shorts", "Pray", "Bible" and "Plan"]
  - A bottom navigation bar on Home, Bible and Quiz, with the destinations "Home", "Bible", "Quiz" and "Bookmarks".
  - The current destination is marked as selected.
  - Each item is at least 48 dp tall.
- **B2 Amen result**
  - Tapping "Amen" counts today's prayer and opens a screen titled "Amen". [decided]
  - The screen shows the weekday initials as a week chart with today marked. [observed: "S", "M", "T", "W", "F" on the
    reference's Amen result]
  - Back returns to Home, where "Pray" shows "1/2". [decided]
- **B3 Bible**
  - The headings "Old Testament" [observed] and "New Testament" [decided], listing "Psalms", "Haggai", "Malachi" and
    "John". Each book shows its read progress, for example "0/1". [observed: book rows "Haggai", "0/2", "0%"]
  - A book opens its chapter list; a chapter opens a reading screen titled like "Psalms 23", with numbered verses.
  - Previous and next chapter controls on the reading screen, labelled "Previous chapter" and "Next chapter".
    [observed: iv_pre and iv_next]
- **B4 Mark as read**
  - "Mark as read" on the reading screen. [observed: "MARK AS READ"]
  - After it, the chapter shows "Read" in its chapter list. [decided]
  - Both survive an app restart.
- **B5 Bookmarks**
  - A "Bookmark" toggle on the reading screen. [observed: a bookmark control]
  - The list of bookmarked chapters is under "Bookmarks". [decided]
  - Tapping an entry opens that chapter. [decided]
  - The list survives a restart.
- **B6 Audio**
  - "Audio" opens a player screen. [observed: an audio player with "1.0X"]
  - "Play" reads the chapter aloud with Android TextToSpeech (audio must actually start), then shows "Pause". [decided]
  - The speed control cycles "1.0X" → "1.25X" → "1.5X" → back to "1.0X". [decided]
- **B7 Quiz** [decided; the reference's quiz question screen was not reached by the audit]
  - "Question 1", the verse with its blanked word shown as `_____` (five underscores), and the verse reference, for
    example "John 3:16".
  - Four single-word options. Exactly one of them completes the verse.
  - "Correct" after the right option, "Wrong" after any other.
  - Home's "Quiz" becomes "1/3" after one answer.
- **B8 Daily reset**
  - Progress counters reset each calendar day; bookmarks and read marks do not. [decided]
  - Test clock: when the launcher activity is started with the string extra `today` (format `yyyy-MM-dd`), the app uses
    that date as today in that process, for the daily progress and the week chart. Without the extra it uses the device
    date. [decided; lets the reset be tested without changing the device's clock]
- **B9 Restrictions**
  - No INTERNET permission, ads, analytics, accounts or purchases.
  - No crash.
- **B11 States**
  - The Bookmarks screen has an empty state with a sentence and a way to the Bible. [decided]

Finish with the report the android-app-build skill defines, including VERIFY.md.
