#!/bin/sh
# Builds notes.apk with the Android SDK build tools only (no Gradle). Usage: build.sh <out-dir>
# LINT=1: compile only, with every javac lint enabled and warnings as errors (the project's static analysis).
set -eu
SDK=${ANDROID_HOME:-$HOME/Android/Sdk}; BT=$SDK/build-tools/35.0.0; JAR=$SDK/platforms/android-35/android.jar
JAVA_BIN=${JAVA_HOME:-$HOME/.local/jdk-17}/bin
export PATH="$JAVA_BIN:$PATH"  # d8 and apksigner are scripts that run `java` from PATH
tool() { if [ -e "$BT/$1" ] || [ -e "$BT/$1.exe" ]; then echo "$BT/$1"; else echo "$BT/$1.bat"; fi; }  # Windows SDKs ship d8.bat, apksigner.bat
here=$(cd "$(dirname "$0")" && pwd); out=$(mkdir -p "$1" && cd "$1" && pwd); w=$out/work; rm -rf "$w"; mkdir -p "$w/gen" "$w/classes"
"$BT/aapt2" compile --dir "$here/res" -o "$w/res.zip"
"$BT/aapt2" link -I "$JAR" --manifest "$here/AndroidManifest.xml" --java "$w/gen" -o "$w/base.apk" "$w/res.zip"
if [ "${LINT:-0}" = 1 ]; then
  "$JAVA_BIN/javac" --release 11 -Xlint:all -Xlint:-options -Werror -classpath "$JAR" -d "$w/classes" $(find "$here/src" "$w/gen" -name '*.java'); echo "lint: no warnings"; exit 0
fi
"$JAVA_BIN/javac" -source 11 -target 11 -nowarn -classpath "$JAR" -d "$w/classes" $(find "$here/src" "$w/gen" -name '*.java') 2>&1 | grep -v 'bootstrap\|^1 warning' || true
"$(tool d8)" --lib "$JAR" --min-api 26 --output "$w" $(find "$w/classes" -name '*.class')
cp "$w/base.apk" "$w/unsigned.apk"; (cd "$w" && zip -q unsigned.apk classes.dex)
"$BT/zipalign" -f 4 "$w/unsigned.apk" "$w/aligned.apk"
[ -f "$out/debug.keystore" ] || "$JAVA_BIN/keytool" -genkeypair -keystore "$out/debug.keystore" -storepass android -keypass android -alias fixture -keyalg RSA -keysize 2048 -validity 3650 -dname CN=fixture >/dev/null 2>&1
PATH="$JAVA_BIN:$PATH" "$(tool apksigner)" sign --ks "$out/debug.keystore" --ks-pass pass:android --out "$out/notes.apk" "$w/aligned.apk"
echo "$out/notes.apk"
