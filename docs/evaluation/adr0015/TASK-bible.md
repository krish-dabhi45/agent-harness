Build an original Android app, package `com.agentharness.bible`, from the attached PRD. The PRD is an evidence-backed
audit of a reference Bible/devotion app. Implement its core functionality with an independent, original visual design:
no copy or recolour of the reference app, no ads, no accounts, no network. Acceptance is checked independently on the
device after you finish, by a test you cannot see or change.

Toolchain (fixed: the build sandbox has no network and no Gradle):
- Java, Android platform SDK only (no third-party libraries). minSdk 26, targetSdk 35.
- SDK_DIR/build-tools/35.0.0 (aapt2, d8, zipalign, apksigner) and SDK_DIR/platforms/android-35/android.jar.
- JDK_DIR/bin (javac, keytool, java).
- Write `build.sh` (POSIX sh) at the workspace root. It must produce `out/app.apk` using: aapt2 compile + link,
  javac --release 11, d8, a zip of classes.dex into the linked APK, zipalign, and apksigner with a debug keystore it
  creates under out/ with keytool. d8 and apksigner need JDK_DIR/bin on PATH. Run it with run_command.

Scripture data must be real, never written from memory:
- The five chapters are provided verse by verse in `kjv/chapters/`: Psalms-23.txt, Psalms-80.txt, John-3.txt,
  Haggai-1.txt and Malachi-2.txt. Each line is a verse number, a space, then the verse text.
- They were extracted from the King James Version (Project Gutenberg eBook #10, public domain); see kjv/chapters/SOURCE.txt.
- Copy these files unchanged into the app's assets, with `cp` through run_command, and read them at runtime.
- Never retype or edit scripture.

Quiz questions must be computed from the bundled verses: show a verse with one word blanked, and offer that word plus
three words from other bundled verses. Do not write factual questions yourself.

Mandatory functionality (acceptance IDs). Use these exact visible labels: text or contentDescription; case is ignored.
- B1 Home shows a daily verse card (a bundled verse with its reference, e.g. "Psalms 80:19") and a button "Amen".
  It also shows daily progress items labelled "Pray", "Study" and "Quiz", and navigation entries "Bible" and "Quiz".
- B2 Tapping "Amen" counts today's prayer and opens a result screen titled "Amen". That screen shows the seven weekday
  initials "S M T W T F S" as a week chart with today marked. Back returns Home, where "Pray" now shows "1/2" (it
  started at "0/2").
- B3 "Bible" opens a book list with the headings "Old Testament" and "New Testament", listing the bundled books
  "Psalms", "Haggai", "Malachi" and "John". A book opens its chapter list. A chapter opens a reading screen titled like
  "Psalms 23" that shows the verses, numbered.
- B4 The reading screen has "Mark as read". After it, the chapter shows "Read" in its chapter list. Both survive an app restart.
- B5 The reading screen has a "Bookmark" toggle. Bookmarked chapters are listed under "Bookmarks", reachable from the
  Bible screen, and the list survives an app restart.
- B6 The reading screen has "Audio". It opens a player screen with a "Play" button that reads the chapter aloud with the
  platform TextToSpeech engine and then shows "Pause", plus a speed control showing "1.0X" that cycles to "1.25X",
  "1.5X" and back.
- B7 "Quiz" opens a quiz screen built as described above. It has "Question 1", four options and feedback "Correct" or
  "Wrong" after an answer, and keeps the "Quiz" progress on Home (for example "1/3" after one answered question).
- B8 Progress counters reset each calendar day; bookmarks and read marks do not.
- B9 There is no INTERNET permission, and no ads, analytics, accounts or purchases. No crash.

Design: real screenshots are reviewed against information hierarchy and navigation; visual coherence and spacing;
originality; typography and contrast; responsive layout; interaction, motion and reduced motion; accessibility; and
loading, empty and error states. Before writing code, write DESIGN.md covering:
- product positioning;
- information architecture;
- semantic tokens for light and dark;
- components and their states;
- motion and reduced motion;
- accessibility: AA contrast, touch targets of at least 48dp, content descriptions;
- empty and error states;
- a screen/state coverage list.

Load the approved design skills where they help (skill_load).

Process:
1. Fetch the scripture.
2. Build with build.sh and fix every error.
3. Install with device_install. Each install needs operator approval.
4. Start the app with device_launch.
5. Exercise every flow with the device tools.
6. Inspect real screenshots (device_screen with screenshot true; at most four images per request).
7. Fix defects, then rebuild and reinstall.

Finish with a short report: files, how to build, what you verified on the device, and known limitations.
