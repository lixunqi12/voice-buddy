"""Smoke-test cursor capture + crosshair marker on the screenshot."""
import ctypes
import ctypes.wintypes
import io
import os
from PIL import Image, ImageDraw
import mss

MAX_SCREEN_DIM = 1280


def get_cursor_pos():
    if os.name != "nt":
        return None
    pt = ctypes.wintypes.POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return (int(pt.x), int(pt.y))
    return None


def capture():
    with mss.MSS() as sct:
        mon = sct.monitors[1]
        raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.rgb)
    cursor_abs = get_cursor_pos()
    cur_img = None
    if cursor_abs:
        cx = cursor_abs[0] - mon["left"]
        cy = cursor_abs[1] - mon["top"]
        if 0 <= cx < img.width and 0 <= cy < img.height:
            cur_img = (cx, cy)
            d = ImageDraw.Draw(img)
            r = 14
            d.ellipse((cx-r, cy-r, cx+r, cy+r), outline="red", width=3)
            d.line((cx-r-10, cy, cx+r+10, cy), fill="red", width=2)
            d.line((cx, cy-r-10, cx, cy+r+10), fill="red", width=2)
    if max(img.size) > MAX_SCREEN_DIM:
        s = MAX_SCREEN_DIM / max(img.size)
        img = img.resize((int(img.width*s), int(img.height*s)), Image.LANCZOS)
    return img, cursor_abs, cur_img


img, abs_pos, on_img = capture()
print(f"cursor abs: {abs_pos}")
print(f"cursor on image (pre-scale): {on_img}")
print(f"image size after scale: {img.size}")
out = "cursor_test.png"
img.save(out)
print(f"saved {out} — open and check the red crosshair is on your cursor")
