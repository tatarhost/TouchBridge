# TouchBridge

USB touch assistance tools for Android phones.

## Projects

### TouchBridge Android
Native Android prototype for USB host device discovery and permission handling. Android-to-Android screen mirroring and remote input still require a separately authorized transport.

### TouchBridge PC (Windows)
A Windows controller for an Android phone connected by USB:
- Live screen preview through ADB screenshots.
- Mouse click and drag mapped to Android tap and swipe.
- Back, Home, Recents, and volume controls.
- Edge crop with coordinate remapping.
- Dead Zone squeeze: compresses the mirrored image into the usable portion of the preview, leaves a blank strip over the broken-touch area, and maps clicks back to original phone coordinates.

The PC preview transform does not change Android's system UI on the physical phone. The preview currently uses repeated screenshots, so its frame rate is lower than a dedicated video-mirroring transport.

## Windows build

Open **Actions → TouchBridge PC Windows** and download the `TouchBridge-PC-Windows` artifact. Extract the ZIP and run `TouchBridge-PC.exe`.

On Android, enable Developer options and USB debugging, connect a data-capable USB cable, and accept the authorization prompt. Windows may require the phone manufacturer's ADB USB driver.

## Android build

Open Android Studio or run the **Android Debug APK** workflow. It publishes the `TouchBridge-debug-apk` artifact.

## Platform notes

Remote input is sent through ADB after the user authorizes USB debugging on the Android device. The app does not bypass Android's authorization prompt.
