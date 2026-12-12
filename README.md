# TouchBridge

Android-to-Android USB touch assistance prototype.

## Current milestone
- Native Android app (Kotlin).
- USB host device discovery and permission request.
- Dead Zone workspace preview and adjustable safe-area controls.
- Dark monochrome UI.
- GitHub Actions debug APK build.

## Important platform limits
This first milestone does not yet mirror another phone's screen or inject taps into other apps. Android restricts cross-device control. The target phone will need an explicit, visible companion component and user-granted permissions; the controller will need a compatible USB transport. USB device discovery is implemented first so hardware compatibility can be verified before adding remote-control transport.

## Build
Open the project in Android Studio, or run the Android Debug APK GitHub Actions workflow. The workflow publishes TouchBridge-debug-apk.

## USB test
Connect the target phone with a USB data cable and an OTG adapter where required. This milestone only reports USB devices exposed to Android's USB host API.
