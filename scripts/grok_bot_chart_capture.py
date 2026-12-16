#!/usr/bin/python3
"""Capture the existing WSLg TradingView window without changing desktop focus."""

import argparse
import ctypes as c
import os
from pathlib import Path
import re
import subprocess
import time

from PIL import Image


class XImage(c.Structure):
    _fields_ = [("width", c.c_int), ("height", c.c_int), ("offset", c.c_int), ("format", c.c_int),
                ("data", c.c_void_p), ("byte_order", c.c_int), ("bitmap_unit", c.c_int),
                ("bit_order", c.c_int), ("bitmap_pad", c.c_int), ("depth", c.c_int),
                ("stride", c.c_int), ("bpp", c.c_int)]


class XButton(c.Structure):
    _fields_ = [("kind", c.c_int), ("serial", c.c_ulong), ("synthetic", c.c_int), ("display", c.c_void_p),
                ("window", c.c_ulong), ("root", c.c_ulong), ("subwindow", c.c_ulong), ("time", c.c_ulong),
                ("x", c.c_int), ("y", c.c_int), ("root_x", c.c_int), ("root_y", c.c_int),
                ("state", c.c_uint), ("button", c.c_uint), ("same_screen", c.c_int)]


class XEvent(c.Union):
    _fields_ = [("button", XButton), ("padding", c.c_long * 24)]


def chart_window(gold_only):
    windows = subprocess.check_output(["xwininfo", "-root", "-tree"], text=True)
    matches = []
    tickers = r"\bXAUUSD\b" if gold_only else r"\b(XAUUSD|DXY|US0?2Y|US10Y|US30Y|VIX|BAMLH0A0HYM2)\b"
    for line in windows.splitlines():
        if '("chromium" "Chromium")' not in line or not re.search(tickers, line):
            continue
        ident = re.search(r"0x[\da-fA-F]+", line).group()
        info = subprocess.check_output(["xwininfo", "-id", ident], text=True)
        if "Map State: IsViewable" in info:
            values = [int(re.search(name + r":\s+(-?\d+)", info).group(1))
                      for name in ("Width", "Height", "Absolute upper-left X", "Absolute upper-left Y")]
            matches.append((int(ident, 16), *values))
    if len(matches) != 1:
        raise RuntimeError(f"可定向读取的已打开图表窗口有 {len(matches)} 个")
    return matches[0]


def restore_point(screen, template):
    """Match the actual Chinese Restore Connection button before sending any click."""
    target = template.convert("RGB")
    w, h = target.size
    y0 = max(range(h), key=lambda y: len(target.crop((0, y, w, y+1)).getcolors(maxcolors=w)))
    token = target.crop((0, y0, w, y0+1)).tobytes()
    data = screen.tobytes()
    at = data.find(token)
    while at != -1:
        px = at // 3
        x, y = px % screen.width, px // screen.width - y0
        if (at % 3 == 0 and screen.height // 2 < y < screen.height - h and x + w // 2 < screen.width * .65
                and screen.crop((x, y, x+w, y+h)).tobytes() == target.tobytes()):
            return x + w // 2, y + h // 2
        at = data.find(token, at + 1)
    return None


def capture(output, template, *, gold_only=False):
    wid, width, height, dx, dy = chart_window(gold_only)
    x11 = c.CDLL("libX11.so.6")
    x11.XOpenDisplay.argtypes = [c.c_char_p]
    x11.XOpenDisplay.restype = c.c_void_p
    x11.XGetImage.argtypes = [c.c_void_p,c.c_ulong,c.c_int,c.c_int,c.c_uint,c.c_uint,c.c_ulong,c.c_int]
    x11.XGetImage.restype = c.POINTER(XImage)
    x11.XDestroyImage.argtypes = [c.POINTER(XImage)]
    x11.XDefaultRootWindow.argtypes = [c.c_void_p]
    x11.XDefaultRootWindow.restype = c.c_ulong
    x11.XSendEvent.argtypes = [c.c_void_p,c.c_ulong,c.c_int,c.c_long,c.POINTER(XEvent)]
    x11.XSync.argtypes = [c.c_void_p,c.c_int]
    x11.XCloseDisplay.argtypes = [c.c_void_p]
    display = x11.XOpenDisplay(None)
    if not display:
        raise RuntimeError("WSL 显示会话不可用")

    def read_pixels():
        ptr = x11.XGetImage(display, wid, 0, 0, width, height, c.c_ulong(-1).value, 2)
        if not ptr:
            raise RuntimeError("无法读取该窗口的后台像素")
        try:
            im = ptr.contents
            if im.bpp != 32 or im.byte_order != 0:
                raise RuntimeError("未识别的 WSL 窗口像素格式")
            return Image.frombytes("RGB", (width, height), c.string_at(im.data, im.stride * height),
                                   "raw", "BGRX", im.stride, 1)
        finally:
            x11.XDestroyImage(ptr)

    try:
        screen = read_pixels()
        point = restore_point(screen, template) if template is not None else None
        if point:
            x, y = point
            root = x11.XDefaultRootWindow(display)
            for kind, mask, state in ((4, 1 << 2, 0), (5, 1 << 3, 1 << 8)):
                event = XEvent()
                event.button = XButton(kind, 0, 1, display, wid, root, 0, 0, x, y, dx+x, dy+y, state, 1, 1)
                x11.XSendEvent(display, wid, 0, mask, c.byref(event))
            x11.XSync(display, 0)
            time.sleep(0.8)
            screen = read_pixels()
            if restore_point(screen, template):
                raise RuntimeError("已后台点击恢复连接，窗口仍显示连接提示")
        with output.open("xb") as handle:
            screen.save(handle, format="PNG")
        return bool(point)
    finally:
        x11.XCloseDisplay(display)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--restore-if-needed", action="store_true")
    parser.add_argument("--gold-only", action="store_true", help="仅在当前图为 XAUUSD 时取图")
    args = parser.parse_args()
    os.umask(0o077)
    if args.output.exists():
        parser.error("请为新的取图指定尚未使用的文件名")
    template = None
    if args.restore_if_needed:
        path = Path.home() / "local/finance-agent/config/grok-bot-routines/tradingview-restore-control.png"
        with Image.open(path) as source:
            template = source.convert("RGB")
    restored = capture(args.output, template, gold_only=args.gold_only)
    print(f"{args.output} · 后台取图" + (" · 已恢复连接" if restored else ""))


if __name__ == "__main__":
    main()
