Build an original Android notes app, package `com.agentharness.notes`, that implements the functional requirements in the
attached reference PRD (an evidence-backed audit of the "Notes Fixture" app) with an independent, original visual design.
It must not be a recolour or copy of the reference app's layout. Its acceptance is checked independently on the device
after you finish, by a test you cannot see or change.

Toolchain (fixed: there is no network and no Gradle):
- Java, Android platform SDK only (no third-party libraries). minSdk 26, targetSdk 35.
- Android SDK: SDK_DIR/build-tools/35.0.0 (aapt2, d8, zipalign, apksigner) and SDK_DIR/platforms/android-35/android.jar.
- JDK 17: JDK_DIR/bin (javac, keytool, java).
- Write `build.sh` at the workspace root (POSIX sh) that produces `out/app.apk` using only: aapt2 compile + link, javac
  (--release 11), d8, zip of classes.dex into the linked APK, zipalign, apksigner with a debug keystore it creates under
  out/ with keytool. d8 and apksigner are scripts that need JDK_DIR/bin on PATH. Run it with run_command.

Mandatory functionality (acceptance IDs). Use these exact visible labels: text or contentDescription. Case is ignored,
so all-caps button styles are fine. Hints alone do not count: give every text field a visible label directly above it
or a contentDescription with its name, because accessibility services and tests cannot read a hint on Android 12.
- A1 Home lists saved notes by title. With no notes it shows text containing "No notes yet". It has controls "New note" and "Settings".
- A2 Editor: fields labelled "Title" and "Body". "Save" is disabled while Title is blank (whitespace-only is
  blank). "Cancel" and the system Back both return to Home without saving.
- A3 Save lists the note's title on Home. Tapping it opens a detail screen showing the title and body.
- A4 Detail has "Delete". It asks "Delete this note?" with buttons "Delete" and "Cancel". Cancel keeps the note. Delete
  removes it and returns to Home.
- A5 Notes persist across force-stop and relaunch (app-private storage).
- A6 Settings: a switch "Dark mode" changes the whole app to a dark theme immediately. The choice persists across
  reopening Settings and app restarts.
- A7 Settings: a switch "Require PIN", default off and not persisted (off again whenever Settings is opened). While on,
  a field "PIN" and a button "Set PIN" are shown; while off they are hidden.
- A8 Set PIN accepts exactly 4 digits. Otherwise it shows "PIN must be 4 digits". With 4 digits it shows "PIN saved".
- A9 Settings has "About", a screen with the app's name and text containing "Version". Back returns to Settings.
  Settings also has "Help".
- A10 Help has an "Email" field and a "Send" button. An invalid address shows "Enter a valid email address". A valid one
  stores the request in a local outbox in app storage (there is no network) and shows text containing "Saved to outbox".
- A11 No purchase, upgrade, account, analytics, network permission or crash.

Design. Real screenshots are reviewed against: information hierarchy and navigation; visual coherence and spacing;
originality; typography and contrast; responsive layout; interaction, motion and reduced motion; accessibility; and
loading, empty and error states. Before writing code, write DESIGN.md covering:
- product positioning and user goals;
- information architecture and navigation;
- semantic tokens (colour, type, spacing, elevation, shape) for light and dark;
- reusable components and their states;
- motion and reduced motion;
- accessibility: AA contrast, touch targets of at least 48dp, content descriptions;
- empty, error, disabled and success states;
- a screen/state coverage list.

Then implement it. Load the approved design skills (skill_load) where they help.

Process:
1. Build with build.sh and fix every build error.
2. Install with device_install. Each install needs operator approval.
3. Start the app with device_launch.
4. Exercise every flow above with device_screen, device_tap, device_type and device_back.
5. Inspect real screenshots (device_screen with screenshot true; at most four images per request).
6. Fix the functional and visual defects you find, then rebuild and reinstall.

Finish with a short report: files written, how to build, what you verified on the device, and known limitations.
