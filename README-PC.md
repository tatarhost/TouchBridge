# TouchBridge PC — Python for Windows

Python desktop controller for an Android phone connected by USB.

## Features
- Device discovery through bundled Android Debug Bridge (ADB).
- Continuous screen capture stream using `adb exec-out`.
- Mouse click = Android tap; mouse drag = swipe; long press.
- Back, Home, Recents and volume controls.
- Dead Zone preview and crop with pointer-coordinate remapping.
- Latest-frame buffer prevents delayed frames from piling up; ADB input commands run sequentially.
- **ADB input diagnostics:** detects `INJECT_EVENTS` denials, shows Android manufacturer/model/version, shell identity and the shell permission check result.

## Run
1. Enable Developer options and USB debugging on Android.
2. Connect the phone to Windows with a USB data cable.
3. Accept the USB debugging authorization prompt on Android.
4. Run `TouchBridge-PC.exe`.
5. Press **ОБНОВИТЬ**, select the authorized phone and press **СТАРТ**.
6. Press **ПРОВЕРИТЬ УПРАВЛЕНИЕ** before using the mouse. The check sends `KEYCODE_UNKNOWN` (keycode 0), which is intended to be a no-op while testing whether Android accepts injected events.

## When the screen works but clicks are denied
If the app reports `INJECT_EVENTS`, ADB transport and screen capture can still be working; Android is rejecting injected input. The program now reports diagnostic details instead of presenting the device as fully controllable.

On some phone firmware, Developer options has a separate **USB debugging (Security settings)** or similarly named permission for simulated input. Enable it only if your model explicitly provides it, keep USB debugging authorized only for your own PC, disconnect/reconnect the cable, press **ОБНОВИТЬ**, then run **ПРОВЕРИТЬ УПРАВЛЕНИЕ** again. The exact menu varies by manufacturer and XOS version.

Do not try to grant `INJECT_EVENTS` using `pm grant`: it is a signature/privileged permission and a normal app cannot grant it.

## Notes
Dead Zone and crop alter the PC preview and remap mouse input; they do not resize Android's actual system interface. The live view uses repeated PNG screenshots over ADB, which is not as fast as scrcpy's hardware-assisted video pipeline.

Source: `desktop/touchbridge_pc.py`
