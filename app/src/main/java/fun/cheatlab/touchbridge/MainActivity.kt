package com.cheatlab.touchbridge

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.usb.UsbDevice
import android.hardware.usb.UsbManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private const val USB_PERMISSION = "com.cheatlab.touchbridge.USB_PERMISSION"
private val Ink = Color(0xFF080808)
private val Panel = Color(0xFF151515)
private val Paper = Color(0xFFF4F4F4)
private val Muted = Color(0xFF929292)

class MainActivity : ComponentActivity() {
    private lateinit var usb: UsbManager
    private var devices by mutableStateOf<List<UsbDevice>>(emptyList())
    private var usbStatus by mutableStateOf("Ожидание USB-устройства")
    private var permissionReceiver: BroadcastReceiver? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        usb = getSystemService(Context.USB_SERVICE) as UsbManager
        refreshDevices()
        registerUsbReceiver()
        setContent {
            MaterialTheme(colorScheme = darkColorScheme(
                background = Ink,
                surface = Panel,
                primary = Paper,
                onBackground = Paper,
                onSurface = Paper,
                secondary = Muted
            )) {
                TouchBridgeScreen(
                    devices = devices,
                    status = usbStatus,
                    hasPermission = { usb.hasPermission(it) },
                    onRefresh = ::refreshDevices,
                    onRequestPermission = ::requestUsbPermission
                )
            }
        }
    }

    private fun refreshDevices() {
        devices = usb.deviceList.values.sortedBy { it.deviceName }
        usbStatus = if (devices.isEmpty()) {
            "Устройства не обнаружены. Проверь OTG и USB-кабель."
        } else {
            "Найдено USB-устройств: ${devices.size}"
        }
    }

    private fun requestUsbPermission(device: UsbDevice) {
        val intent = PendingIntent.getBroadcast(
            this,
            device.deviceId,
            Intent(USB_PERMISSION).setPackage(packageName),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE
        )
        usb.requestPermission(device, intent)
        usbStatus = "Запрошено разрешение для ${device.deviceName}"
    }

    @Suppress("DEPRECATION")
    private fun readUsbDevice(intent: Intent): UsbDevice? {
        return if (Build.VERSION.SDK_INT >= 33) {
            intent.getParcelableExtra(UsbManager.EXTRA_DEVICE, UsbDevice::class.java)
        } else {
            intent.getParcelableExtra(UsbManager.EXTRA_DEVICE)
        }
    }

    private fun registerUsbReceiver() {
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                if (intent.action == USB_PERMISSION) {
                    val granted = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false)
                    val device = readUsbDevice(intent)
                    usbStatus = if (granted && device != null) {
                        "USB-разрешение получено: ${device.deviceName}"
                    } else {
                        "USB-разрешение не предоставлено"
                    }
                    refreshDevices()
                }
            }
        }
        permissionReceiver = receiver
        val filter = IntentFilter(USB_PERMISSION)
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("DEPRECATION")
            registerReceiver(receiver, filter)
        }
    }

    override fun onResume() {
        super.onResume()
        if (::usb.isInitialized) refreshDevices()
    }

    override fun onDestroy() {
        permissionReceiver?.let { runCatching { unregisterReceiver(it) } }
        super.onDestroy()
    }
}

@Composable
private fun TouchBridgeScreen(
    devices: List<UsbDevice>,
    status: String,
    hasPermission: (UsbDevice) -> Boolean,
    onRefresh: () -> Unit,
    onRequestPermission: (UsbDevice) -> Unit
) {
    var top by remember { mutableFloatStateOf(0.08f) }
    var bottom by remember { mutableFloatStateOf(0.12f) }
    var left by remember { mutableFloatStateOf(0f) }
    var right by remember { mutableFloatStateOf(0f) }

    Surface(modifier = Modifier.fillMaxSize(), color = Ink) {
        LazyColumn(
            modifier = Modifier.fillMaxSize().padding(horizontal = 20.dp),
            contentPadding = PaddingValues(top = 24.dp, bottom = 32.dp),
            verticalArrangement = Arrangement.spacedBy(18.dp)
        ) {
            item {
                Text("TOUCHBRIDGE", color = Paper, fontSize = 12.sp, letterSpacing = 4.sp, fontWeight = FontWeight.Bold)
                Spacer(Modifier.height(8.dp))
                Text("USB CONTROL", color = Paper, fontSize = 30.sp, fontWeight = FontWeight.Black)
                Text("Android → Android · prototype 0.1", color = Muted, fontSize = 13.sp)
            }
            item {
                CardBlock {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("USB CONNECTION", color = Muted, fontSize = 10.sp, letterSpacing = 2.sp)
                            Spacer(Modifier.height(7.dp))
                            Text(status, color = Paper, fontSize = 14.sp)
                        }
                        Button(
                            onClick = onRefresh,
                            colors = ButtonDefaults.buttonColors(containerColor = Paper, contentColor = Ink)
                        ) { Text("SCAN") }
                    }
                    if (devices.isEmpty()) {
                        Text("Подключи второй телефон через OTG-адаптер и кабель с передачей данных.", color = Muted, fontSize = 12.sp)
                    }
                }
            }
            item {
                CardBlock {
                    Text("DEAD ZONE", color = Muted, fontSize = 10.sp, letterSpacing = 2.sp)
                    Text("Сжатие рабочей области", color = Paper, fontSize = 19.sp, fontWeight = FontWeight.Bold)
                    Text(
                        "Чёрные участки исключаются из макета. Это пока визуальная настройка-превью; системный экран другого телефона ещё не изменяется.",
                        color = Muted,
                        fontSize = 12.sp
                    )
                    DeadZonePreview(top, bottom, left, right)
                    ZoneSlider("Сверху", top) {
                        top = it.coerceIn(0f, 0.4f)
                        if (top + bottom > 0.65f) bottom = 0.65f - top
                    }
                    ZoneSlider("Снизу", bottom) {
                        bottom = it.coerceIn(0f, 0.4f)
                        if (top + bottom > 0.65f) top = 0.65f - bottom
                    }
                    ZoneSlider("Слева", left) {
                        left = it.coerceIn(0f, 0.35f)
                        if (left + right > 0.6f) right = 0.6f - left
                    }
                    ZoneSlider("Справа", right) {
                        right = it.coerceIn(0f, 0.35f)
                        if (left + right > 0.6f) left = 0.6f - right
                    }
                    TextButton(onClick = {
                        top = 0.08f
                        bottom = 0.12f
                        left = 0f
                        right = 0f
                    }) { Text("СБРОСИТЬ ОБЛАСТЬ", color = Paper) }
                }
            }
            item { Text("USB DEVICES", color = Muted, fontSize = 10.sp, letterSpacing = 2.sp) }
            if (devices.isEmpty()) {
                item {
                    CardBlock {
                        Text("Пока пусто", color = Paper)
                        Text("Нажми SCAN после подключения.", color = Muted, fontSize = 12.sp)
                    }
                }
            }
            items(devices, key = { "${it.deviceId}:${it.deviceName}" }) { device ->
                CardBlock {
                    Text(device.deviceName, color = Paper, fontWeight = FontWeight.SemiBold)
                    Text("VID ${device.vendorId} · PID ${device.productId} · USB ${device.deviceClass}", color = Muted, fontSize = 11.sp)
                    val allowed = hasPermission(device)
                    Text(
                        if (allowed) "РАЗРЕШЕНИЕ ПОЛУЧЕНО" else "ТРЕБУЕТСЯ РАЗРЕШЕНИЕ",
                        color = if (allowed) Color(0xFFB8E3B8) else Muted,
                        fontSize = 10.sp
                    )
                    if (!allowed) {
                        Button(onClick = { onRequestPermission(device) }) { Text("ЗАПРОСИТЬ ДОСТУП") }
                    }
                }
            }
            item {
                Text(
                    "Следующий этап: проверка USB-транспорта, затем отдельный режим Target с явным разрешением на трансляцию экрана.",
                    color = Muted,
                    fontSize = 11.sp
                )
            }
        }
    }
}

@Composable
private fun CardBlock(content: @Composable ColumnScope.() -> Unit) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(Panel, RoundedCornerShape(8.dp))
            .border(1.dp, Color(0xFF303030), RoundedCornerShape(8.dp))
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
        content = content
    )
}

@Composable
private fun ZoneSlider(label: String, value: Float, onChange: (Float) -> Unit) {
    Column {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(label, color = Paper, fontSize = 12.sp)
            Text("${(value * 100).toInt()}%", color = Muted, fontSize = 12.sp)
        }
        Slider(
            value = value,
            onValueChange = onChange,
            valueRange = 0f..0.4f,
            colors = SliderDefaults.colors(
                thumbColor = Paper,
                activeTrackColor = Paper,
                inactiveTrackColor = Color.DarkGray
            )
        )
    }
}

@Composable
private fun DeadZonePreview(top: Float, bottom: Float, left: Float, right: Float) {
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .height(220.dp)
            .background(Color(0xFF050505), RoundedCornerShape(6.dp))
            .border(1.dp, Color.DarkGray, RoundedCornerShape(6.dp))
            .padding(12.dp)
    ) {
        Canvas(Modifier.fillMaxSize()) {
            val x = size.width * left
            val y = size.height * top
            val rw = size.width * (1f - left - right)
            val rh = size.height * (1f - top - bottom)
            drawRect(Color(0xFF252525), Offset(x, y), Size(rw, rh))
            drawRect(
                Color(0xFF777777),
                Offset(x, y),
                Size(rw, rh),
                style = Stroke(width = 2.dp.toPx())
            )
            val grid = 18.dp.toPx()
            var gx = x + grid
            while (gx < x + rw) {
                drawLine(Color(0xFF3D3D3D), Offset(gx, y), Offset(gx, y + rh), 1.dp.toPx())
                gx += grid
            }
            var gy = y + grid
            while (gy < y + rh) {
                drawLine(Color(0xFF3D3D3D), Offset(x, gy), Offset(x + rw, gy), 1.dp.toPx())
                gy += grid
            }
        }
        Text("АКТИВНАЯ ОБЛАСТЬ", Modifier.align(Alignment.Center), color = Paper, fontSize = 10.sp, letterSpacing = 1.sp)
        Text("DEAD ZONE", Modifier.align(Alignment.TopCenter).padding(top = 1.dp), color = Muted, fontSize = 8.sp)
    }
}
