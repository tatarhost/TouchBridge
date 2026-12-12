# TouchBridge

USB touch assistance tools for Android phones.

## Projects

### TouchBridge Android
Native Android prototype for USB host device discovery and permission handling. Android-to-Android screen mirroring and remote input still require a separately authorized transport.

### TouchBridge PC (native C++ for Windows)
Native Win32 desktop controller built with MSVC:
- Continuous ADB screen stream from the USB-connected Android phone.
- Mouse click = tap; mouse drag = swipe.
- Back, Home, and Recents buttons.
- Dead Zone squeeze with a blank strip on the selected edge and remapped pointer coordinates.
- Per-edge crop settings with pointer coordinate remapping.

The Dead Zone affects the PC preview and mapped input, not Android's physical system display. USB debugging must be explicitly authorized on the phone.

Open **Actions → TouchBridge PC C++ Windows** and download the `TouchBridge-PC-Cpp-Windows` artifact. Extract all files into one folder and run `TouchBridge-PC.exe`. Keep `adb.exe` and its DLLs beside the executable.

## Android build

Open Android Studio or run the **Android Debug APK** workflow. It publishes the `TouchBridge-debug-apk` artifact.

## Platform notes

Remote input is sent through ADB after the user authorizes USB debugging on the Android device. The app does not bypass Android's authorization prompt.
