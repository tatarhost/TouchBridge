# TouchBridge

USB touch assistance tools for Android phones.

## Projects

### TouchBridge Android
Native Android prototype for USB host device discovery and permission handling. Android-to-Android screen mirroring and remote input require a separately authorized transport.

### TouchBridge PC (Python / Windows)
Windows controller using Python, Tkinter, Pillow and Android Debug Bridge:
- ADB device discovery and USB debugging authorization status.
- Continuous screen frames through `adb exec-out`.
- Mouse click = tap; mouse drag = swipe; long press.
- Back, Home, Recents and volume controls.
- Dead Zone preview and edge crop with input-coordinate remapping.
- Latest-frame buffer and serialized input queue.
- ADB input diagnostics for `INJECT_EVENTS` permission denials, including device model and shell identity.

Open **Actions → TouchBridge PC Python Windows** and download the `TouchBridge-PC-Python-Windows` artifact. Run `TouchBridge-PC.exe`.

On Android, enable Developer options and USB debugging, connect a data-capable USB cable and accept the authorization prompt. Windows may require the phone manufacturer's ADB USB driver.

Before clicking the screen, use **ПРОВЕРИТЬ УПРАВЛЕНИЕ**. If ADB reports `INJECT_EVENTS`, the device has authorized ADB connection and screen capture but refuses injected input; see [README-PC.md](README-PC.md) for diagnosis.

## Android build
Open Android Studio or run the **Android Debug APK** workflow. It publishes the `TouchBridge-debug-apk` artifact.

## Platform notes
Dead Zone changes only the PC preview and maps mouse input to the original screen coordinates; it does not change Android's physical system UI. The screen feed uses repeated PNG screen captures over ADB, not a hardware video encoder stream.
