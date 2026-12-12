# TouchBridge PC — Python for Windows

Python desktop controller for an Android phone connected by USB.

## Features
- Device discovery through bundled Android Debug Bridge (ADB).
- Continuous screen capture stream using `adb exec-out`.
- Mouse click = Android tap; mouse drag = swipe; long press.
- Back, Home, Recents and volume controls.
- **Dead Zone squeeze:** creates an empty strip on the selected edge, scales the full screen into the remaining region, and maps mouse input back to the original Android coordinates.
- **Edge crop:** crop left/right/top/bottom and map mouse input into the visible source area.
- Latest-frame buffer prevents delayed frames from piling up; ADB input commands run sequentially.

## Run
1. Enable Developer options and USB debugging on Android.
2. Connect the phone to Windows with a USB data cable.
3. Accept the USB debugging authorization prompt on Android.
4. Run `TouchBridge-PC.exe`.
5. Press **ОБНОВИТЬ**, select the authorized phone and press **СТАРТ**.

If ADB does not detect the phone, install the manufacturer's Windows USB driver, use a data-capable cable and try another USB port.

## Notes
Dead Zone and crop alter the PC preview and remap mouse input; they do not resize Android's actual system interface. The live view uses repeated PNG screenshots over ADB, which is not as fast as scrcpy's hardware-assisted video pipeline.

Source: `desktop/touchbridge_pc.py`
