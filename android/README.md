# Minecraft Server Finder for Android

The Android project uses the desktop status, storage and SSH Bridge engines with a touch interface. Minimum Android API 24. The packaging targets ARM64 and x86-64.

## Features

- Finder includes Java and Bedrock scan settings, live progress, pause and stop, refresh, result filters, notes, favorites, snapshots and CSV export.
- Server details include icons, public player samples, Java Query, monitoring with alerts, and ping and player charts.
- Operator Panel uses the same Minecraft Finder Bridge over an SSH direct TCP channel. It includes saved server profiles, optional Android Keystore-protected passwords, host fingerprint checks, online and offline players, bans, inventory, group actions, AuthMe and server settings including Whitelist.
- Android opens exported `servers.dat` files through the document picker. Save the updated list and import it into your Android Java launcher. The Bedrock action hands the server address to a compatible Minecraft app. For item artwork, select a Minecraft client JAR or a ZIP of its resources through Item icons.

## Build

Use Android SDK platform 35, build tools 35.0.0, JDK 17 or newer, Python 3.13 and Gradle 8.13. Open the `android` directory in Android Studio or run the following from the repository root.

```sh
gradle -p android :app:assembleRelease
```

Set `FINDER_ANDROID_KEYSTORE` and `FINDER_ANDROID_KEYSTORE_PASSWORD` to sign a release with a keystore containing the alias `minecraft-finder`. Keep that keystore private and retain it for future updates. The build output is under `android/app/build/outputs/apk/release/`. GitHub Actions builds an unsigned release artifact for signing.

## Test

Install the desktop Python dependencies and run the shared-engine tests.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s android/tests
```

For SSH testing, use a server running Bridge 1.4.0. Compare the host fingerprint with an independently verified value. A forwarding-only SSH account is suitable. The Android app supports password login and private key files selected on the device.
