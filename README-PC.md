# TouchBridge PC (Windows)

Desktop controller for an Android phone connected by USB.

## Features
- USB device discovery through bundled Android Debug Bridge (ADB).
- Live screen preview using repeated Android `screencap` frames.
- Mouse click sends an Android tap; mouse drag sends a swipe.
- Back, Home, Recents, and volume buttons.
- **Dead Zone squeeze:** compresses the mirrored image into the usable part of the preview and leaves the selected edge blank. Input coordinates are mapped back to the original Android screen.
- **Edge crop:** crops the preview by left/right/top/bottom percentages and maps mouse input to the matching original coordinates.

The preview currently uses repeated screenshots rather than the high-frame-rate video transport used by scrcpy. Frame rate depends on the phone and USB connection. The display transform affects the PC preview and its input mapping only; it does not change Android's system UI or physically repair the touchscreen.

## Use
1. On Android, enable Developer options and USB debugging.
2. Connect the phone to the Windows PC with a data-capable USB cable.
3. Accept the USB debugging authorization prompt on the phone.
4. Open `TouchBridge-PC.exe`, select the device, and press **START**.
5. Click or drag inside the preview to control the phone.
6. Select **Сжатие Dead Zone** and choose the broken edge and its size, or select **Обрезка краёв** to crop the preview.

If Windows does not show the device, install the phone manufacturer's ADB USB driver and reconnect it.
