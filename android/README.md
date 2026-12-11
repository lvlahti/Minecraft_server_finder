# Minecraft Server Finder for Android

The Android project uses the desktop status, storage and SSH Bridge engines with a touch interface. Minimum Android API 24. The packaging targets ARM64 and x86-64.

## Features

- Finder includes Java and Bedrock scan settings, live progress, pause and stop, refresh, result filters, notes, favorites, snapshots and CSV export.
- Server details include icons, public player samples, Java Query, monitoring with alerts, and ping and player charts.
- Operator Panel uses the same Minecraft Finder Bridge over SSH. It includes saved SSH credentials protected by Android Keystore, host fingerprint checks, player lists, bans, inventory, group actions, AuthMe, EssentialsX, LuckPerms, TimeLimit, server profile editing, and world settings.
- In **Automatic Update**, the app follows `android-vX.Y.Z` releases and checks the APK size and SHA-256, package name, version code, and signing certificate. Android asks for installation confirmation. Older versions can migrate through the unprefixed `v1.26.0` release. Update the system WebView for the best compatibility.
- The classic layout uses one column on phones and puts the scan options beside results on wider screens. Rotating the device preserves the current view and connection.
- Android opens exported `servers.dat` files through the document picker. Save the updated list and import it into your Android Java launcher. The Bedrock action hands the server address to a compatible Minecraft app. For item artwork, select a Minecraft client JAR or a ZIP of its resources through Item icons.
- Bridge 1.11.0 adds Health, per-player login destinations, and dimension access rules. Plugins → PlayerStatus uses the plugin's protocol 2 data and loads one category or history page at a time.

## Build

Use Android SDK platform 35, build tools 35.0.0, JDK 17 or newer, Python 3.13 and Gradle 8.13. Open the `android` directory in Android Studio or run the following from the repository root.

```sh
python -m pip wheel --no-deps --wheel-dir android/app/calendar-wheels jalaali==0.0.1
gradle -p android :app:assembleRelease
```

Set `FINDER_ANDROID_KEYSTORE` and `FINDER_ANDROID_KEYSTORE_PASSWORD` to sign a release with a keystore containing the alias `minecraft-finder`. Keep that keystore private and retain it for future updates. The build output is under `android/app/build/outputs/apk/release/`. GitHub Actions builds an unsigned release artifact for signing.

## Test

Install the desktop Python dependencies and run the shared-engine tests.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s android/tests
```

For SSH testing, use Bridge 1.10.0 and install TimeLimit 1.4.0 to use its new controls. Compare the SSH host fingerprint with an independently verified value. The app supports password login and private key files selected on the device.
