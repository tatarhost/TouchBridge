import io
import threading
import unittest

from PIL import Image

from touchbridge_pc import (calculate_transform, is_input_permission_error,
    make_input_denied_message, map_preview_point, read_png_frame)



class XiaomiGuidanceTests(unittest.TestCase):
    def test_xiaomi_device_gets_xiaomi_menu_instructions(self):
        message = make_input_denied_message(
            "Производитель: Xiaomi\nМодель: M2101K7BNY\nAndroid: 13\nADB shell: uid=2000"
        )
        self.assertIn("USB debugging (Security settings)", message)
        self.assertIn("M2101K7BNY", message)
        self.assertNotIn("Infinix", message)
        self.assertNotIn("XOS", message)

    def test_unknown_vendor_gets_generic_guidance(self):
        message = make_input_denied_message("Производитель: OtherBrand\nAndroid: 13")
        self.assertIn("OtherBrand", message)
        self.assertNotIn("USB debugging (Security settings)", message)


class AdbPermissionTests(unittest.TestCase):
    def test_detects_inject_events_denial(self):
        message = "SecurityException: Injecting input events requires INJECT_EVENTS permission"
        self.assertTrue(is_input_permission_error(message))

    def test_does_not_misclassify_other_adb_errors(self):
        self.assertFalse(is_input_permission_error("device offline"))


class PreviewGeometryTests(unittest.TestCase):
    def test_dead_zone_leaves_unclickable_blank_strip(self):
        transform = calculate_transform(
            1000, 2000, 1000, 800,
            mode="Сжатие Dead Zone", dead_side="Снизу", dead_percent=20,
        )
        sx, sy, sw, sh, dx, dy, dw, dh = transform
        center = map_preview_point(transform, 1000, 2000, dx + dw / 2, dy + dh / 2)
        self.assertEqual(center, (500, 1000))
        blank_y = dy + dh + 30
        self.assertIsNone(map_preview_point(transform, 1000, 2000, dx + dw / 2, blank_y))

    def test_dead_zone_can_be_placed_on_left(self):
        transform = calculate_transform(
            1200, 2400, 1000, 800,
            mode="Сжатие Dead Zone", dead_side="Слева", dead_percent=25,
        )
        _, _, _, _, dx, dy, dw, dh = transform
        self.assertIsNone(map_preview_point(transform, 1200, 2400, 20, dy + dh / 2))
        center = map_preview_point(transform, 1200, 2400, dx + dw / 2, dy + dh / 2)
        self.assertEqual(center, (600, 1200))

    def test_crop_maps_center_to_cropped_center(self):
        transform = calculate_transform(
            1000, 2000, 1000, 800,
            mode="Обрезка краёв", crop=(10, 20, 10, 10),
        )
        _, _, _, _, dx, dy, dw, dh = transform
        center = map_preview_point(transform, 1000, 2000, dx + dw / 2, dy + dh / 2)
        self.assertEqual(center, (450, 1000))

    def test_clamp_drag_endpoint_inside_image(self):
        transform = calculate_transform(100, 200, 400, 400)
        point = map_preview_point(transform, 100, 200, -100, 200, clamp=True)
        self.assertIsNotNone(point)
        self.assertGreaterEqual(point[0], 0)
        self.assertLess(point[0], 100)


class PngStreamTests(unittest.TestCase):
    def test_reads_png_frame_after_shell_noise(self):
        image = Image.new("RGB", (37, 61), (40, 100, 180))
        data = io.BytesIO()
        image.save(data, format="PNG")
        expected = data.getvalue()
        stream = io.BytesIO(b"remote shell banner\r\n" + expected + expected)
        frame = read_png_frame(stream, threading.Event())
        self.assertEqual(frame, expected)
        second = read_png_frame(stream, threading.Event())
        self.assertEqual(second, expected)


if __name__ == "__main__":
    unittest.main()
