# Minecraft Server Finder for Android

This branch contains the Android app and the shared Finder modules that its build imports.

- [Download the signed Android APK](https://github.com/lvlahti/Minecraft_server_finder/releases/latest)
- [Build and test Android](android/README.md)
- [Android UI source](android/app/src/main/assets)

The Android interface runs in a WebView. Start with `index.html` and `app.css` for the layout and appearance. The JavaScript files in the same directory connect the interface to Finder and Operator Panel. Gradle copies the Android app's shared Python modules from `finder/`.

Desktop sources are available on [main](https://github.com/lvlahti/Minecraft_server_finder/tree/main), [windows98-theme](https://github.com/lvlahti/Minecraft_server_finder/tree/windows98-theme), and [modern](https://github.com/lvlahti/Minecraft_server_finder/tree/modern).
