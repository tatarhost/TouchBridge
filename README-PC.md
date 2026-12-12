# TouchBridge PC — native C++

Windows desktop controller for an Android phone connected over USB.

## Features
- Continuous screen stream through Android Debug Bridge (ADB).
- Mouse click = tap; mouse drag = swipe.
- Back, Home and Recents buttons.
- Dead Zone squeeze: scales the whole screen into the usable preview area, leaves a blank strip on the selected edge and maps pointer positions back to the real Android screen coordinates.
- Crop left, right, top and bottom; touch coordinates are mapped to the cropped part.

## Run
1. Enable Developer options and USB debugging on Android.
2. Connect the phone to Windows with a USB data cable.
3. Accept the USB debugging authorization prompt on Android.
4. Extract all files from the Actions artifact into one folder.
5. Run `TouchBridge-PC.exe`. Keep `adb.exe`, `AdbWinApi.dll` and `AdbWinUsbApi.dll` in the same folder.
6. Press **ОБНОВИТЬ**, select the authorized phone and press **СТАРТ**.

If ADB does not detect the phone, install the manufacturer's Windows USB driver and try another data cable/USB port.

## Notes
This build is a native Win32 C++ application. Dead Zone and crop alter the PC preview and remap mouse input; they do not resize Android's actual system interface. The live view uses a continuous stream of PNG screenshots over ADB, which is more efficient than starting a new process for every frame, but is not a hardware video encoder stream.
