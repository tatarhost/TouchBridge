package fun.cheatlab.touchbridge;

import android.app.Activity;
import android.app.PendingIntent;
import android.content.*;
import android.hardware.usb.*;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.*;
import java.util.*;

public class MainActivity extends Activity {
    private static final String ACTION_USB_PERMISSION = "fun.cheatlab.touchbridge.USB_PERMISSION";
    private UsbManager usbManager;
    private LinearLayout deviceList;
    private TextView status;

    private final BroadcastReceiver usbReceiver = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            String action = intent.getAction();
            if (ACTION_USB_PERMISSION.equals(action)) {
                UsbDevice device = intent.getParcelableExtra(UsbManager.EXTRA_DEVICE);
                boolean granted = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false);
                setStatus(granted ? "USB permission granted" : "USB permission denied");
                refreshDevices();
            } else if (UsbManager.ACTION_USB_DEVICE_ATTACHED.equals(action)
                    || UsbManager.ACTION_USB_DEVICE_DETACHED.equals(action)) {
                refreshDevices();
            }
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        usbManager = (UsbManager) getSystemService(USB_SERVICE);
        buildUi();
        IntentFilter filter = new IntentFilter();
        filter.addAction(ACTION_USB_PERMISSION);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_ATTACHED);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_DETACHED);
        if (android.os.Build.VERSION.SDK_INT >= 33) {\n            registerReceiver(usbReceiver, filter, Context.RECEIVER_NOT_EXPORTED);\n        } else {\n            registerReceiver(usbReceiver, filter);\n        }
        refreshDevices();
    }

    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(24, 28, 24, 24);
        root.setBackgroundColor(0xFF080808);

        TextView brand = new TextView(this);
        brand.setText("TOUCHBRIDGE");
        brand.setTextColor(0xFFFFFFFF);
        brand.setTextSize(25);
        brand.setLetterSpacing(0.12f);
        root.addView(brand);

        TextView subtitle = new TextView(this);
        subtitle.setText("USB CONTROL • ANDROID");
        subtitle.setTextColor(0xFF999999);
        subtitle.setTextSize(11);
        subtitle.setPadding(0, 6, 0, 24);
        root.addView(subtitle);

        status = new TextView(this);
        status.setTextColor(0xFFFFFFFF);
        status.setTextSize(14);
        status.setPadding(14, 14, 14, 14);
        status.setBackgroundColor(0xFF191919);
        root.addView(status);

        TextView heading = new TextView(this);
        heading.setText("CONNECTED USB DEVICES");
        heading.setTextColor(0xFFBBBBBB);
        heading.setTextSize(12);
        heading.setPadding(0, 28, 0, 12);
        root.addView(heading);

        deviceList = new LinearLayout(this);
        deviceList.setOrientation(LinearLayout.VERTICAL);
        root.addView(deviceList, new LinearLayout.LayoutParams(-1, 0, 1));

        Button refresh = new Button(this);
        refresh.setText("REFRESH USB");
        refresh.setOnClickListener(v -> refreshDevices());
        root.addView(refresh);

        TextView note = new TextView(this);
        note.setText("Stage 0.1 • USB detection only. Screen streaming and remote touch require an authenticated ADB connection on the second phone.");
        note.setTextColor(0xFF777777);
        note.setTextSize(11);
        note.setPadding(0, 14, 0, 0);
        root.addView(note);
        setContentView(root);
    }

    private void setStatus(String value) { status.setText(value); }

    private void refreshDevices() {
        deviceList.removeAllViews();
        HashMap<String, UsbDevice> devices = usbManager.getDeviceList();
        if (devices.isEmpty()) {
            setStatus("NO USB DEVICE DETECTED");
            TextView empty = new TextView(this);
            empty.setText("Connect the target phone with a USB data cable. USB debugging and an approved computer authorization will be needed for remote control.");
            empty.setTextColor(0xFF888888);
            empty.setTextSize(14);
            empty.setPadding(0, 12, 0, 12);
            deviceList.addView(empty);
            return;
        }
        setStatus(devices.size() + " USB DEVICE(S) FOUND");
        for (UsbDevice device : devices.values()) {
            TextView item = new TextView(this);
            item.setText(device.getDeviceName() + "\\nVID " + hex(device.getVendorId())
                    + "  •  PID " + hex(device.getProductId())
                    + "\\n" + device.getInterfaceCount() + " interface(s)");
            item.setTextColor(0xFFFFFFFF);
            item.setTextSize(14);
            item.setPadding(14, 16, 14, 16);
            item.setBackgroundColor(0xFF191919);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
            lp.bottomMargin = 10;
            deviceList.addView(item, lp);
            item.setOnClickListener(v -> requestUsbPermission(device));
        }
    }

    private String hex(int value) { return String.format(Locale.US, "%04X", value); }

    private void requestUsbPermission(UsbDevice device) {
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (android.os.Build.VERSION.SDK_INT >= 31) flags |= PendingIntent.FLAG_MUTABLE;
        PendingIntent permissionIntent = PendingIntent.getBroadcast(this, 0,
                new Intent(ACTION_USB_PERMISSION).setPackage(getPackageName()), flags);
        usbManager.requestPermission(device, permissionIntent);
        setStatus("REQUESTING USB PERMISSION…");
    }

    @Override protected void onDestroy() {
        super.onDestroy();
        try { unregisterReceiver(usbReceiver); } catch (Exception ignored) {}
    }
}
