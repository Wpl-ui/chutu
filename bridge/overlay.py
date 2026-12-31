"""Short-lived, click-through markers for real CAD operations. No cursor movement."""

import ctypes
from dataclasses import dataclass
from math import exp
from threading import Event, Lock, Thread
import time

import win32api as api
import win32con as wc
import win32gui as gui

from . import geometry as g

COLORS = {"Wire": (201, 57, 68), "Part": (29, 101, 207), "Dim": (0, 126, 91),
          "Label": (188, 83, 0), "Read": (126, 57, 181)}
KEY = api.RGB(1, 2, 3)
WIDTH, HEIGHT = 84, 36
PER_MONITOR_V2 = ctypes.c_void_p(-4)


def physical_pixels():
    """CAD reports SCREENSIZE in physical pixels, so this thread must not use scaled coordinates."""
    switch = ctypes.WinDLL("user32").SetThreadDpiAwarenessContext
    switch.argtypes = [ctypes.c_void_p]
    switch.restype = ctypes.c_void_p
    if not switch(PER_MONITOR_V2):
        raise OSError("Per-monitor coordinates are unavailable.")


@dataclass(frozen=True)
class View:
    frame: int
    canvas: int
    width: int
    height: int
    center_x: float
    center_y: float
    span: float

    def pixel(self, pos):
        zoom = self.height / self.span
        x = round(self.width / 2 + (pos[0] - self.center_x) * zoom)
        y = round(self.height / 2 - (pos[1] - self.center_y) * zoom)
        if 0 <= x < self.width and 0 <= y < self.height:
            return x, y
        return None

    def visible(self):
        return (gui.IsWindow(self.canvas) and gui.IsWindowVisible(self.canvas)
                and not gui.IsIconic(self.frame)
                and gui.GetClientRect(self.canvas)[2:] == (self.width, self.height))

    def exposed(self, x, y, w, h):
        """The agent usually has focus. Draw only where CAD itself is on top, never over other windows."""
        return all(gui.GetAncestor(gui.WindowFromPoint(p), wc.GA_ROOT) == self.frame
                   for p in ((x, y), (x + w - 1, y), (x, y + h - 1), (x + w - 1, y + h - 1)))


def view_of(app, doc):
    read = doc.GetVariable
    if (not doc.ActiveLayout.ModelType or abs(read("VIEWTWIST")) > 1e-8
            or tuple(read("VIEWDIR")) != (0, 0, 1) or read("PERSPECTIVE")):
        return None
    width, height = read("SCREENSIZE")[:2]
    x, y = read("VIEWCTR")[:2]
    span = read("VIEWSIZE")
    if span <= 0 or width < WIDTH or height < HEIGHT:
        return None
    return View(app.HWND, doc.HWND, int(width), int(height), x, y, span)


def paint(hwnd, role):
    dc, ps = gui.BeginPaint(hwnd)
    clear = gui.CreateSolidBrush(KEY)
    color = gui.CreateSolidBrush(api.RGB(*COLORS[role]))
    try:
        gui.FillRect(dc, (0, 0, WIDTH, HEIGHT), clear)
        old = gui.SelectObject(dc, color)
        border = gui.SelectObject(dc, gui.GetStockObject(wc.WHITE_PEN))
        gui.Polygon(dc, [(0, 0), (20, 10), (11, 13), (7, 21)])
        gui.RoundRect(dc, 12, 13, WIDTH-1, HEIGHT-1, 9, 9)
        gui.SetBkMode(dc, wc.TRANSPARENT)
        gui.SetTextColor(dc, api.RGB(255, 255, 255))
        gui.DrawText(dc, role, -1, (13, 13, WIDTH-1, HEIGHT-1),
                     wc.DT_SINGLELINE | wc.DT_CENTER | wc.DT_VCENTER)
        gui.SelectObject(dc, border)
        gui.SelectObject(dc, old)
    finally:
        gui.DeleteObject(color)
        gui.DeleteObject(clear)
        gui.EndPaint(hwnd, ps)


class Overlay:
    def __init__(self):
        self.enabled = True
        self.lock = Lock()
        self.exit = Event()
        self.thread = None
        self.view = None
        self.targets = {}
        self.warning = None
        self.frames = 0

    def status(self):
        return dict(enabled=self.enabled, frames=self.frames, warning=self.warning)

    def clear(self):
        with self.lock:
            self.targets.clear()
            self.view = None

    def toggle(self, enabled):
        self.enabled = enabled
        self.clear()
        return self.status()

    def begin(self, app, doc):
        if not self.enabled:
            return
        try:
            view = view_of(app, doc)
            self.warning = None if view else "Use a top view in model space for tracking."
        except Exception as exc:
            self.warning = "Viewport unavailable: " + type(exc).__name__
            view = None
        with self.lock:
            if self.view != view:
                self.targets.clear()
            self.view = view

    def post(self, label, point):
        if not self.enabled or not self.view or point is None:
            return
        pos = self.view.pixel(point)
        if pos is None:
            return
        with self.lock:
            self.targets[label] = (*pos, time.monotonic())
        if self.thread is None or not self.thread.is_alive():
            self.thread = Thread(target=self.run, daemon=True, name="Chutu indicators")
            self.thread.start()

    def created(self, item):
        if isinstance(item, g.Text):
            self.post("Label", item.at)
        elif isinstance(item, (g.Circle, g.Arc)):
            self.post("Part", item.center)
        elif isinstance(item, (g.Dimension, g.Diameter)):
            self.post("Dim", getattr(item, "at", item.end))
        else:
            self.post("Wire", item.end if isinstance(item, g.Line) else item.points[-1])

    def entity(self, info, review):
        point = info.get("at") or info.get("center") or info.get("end") or info.get("coordinates")
        role = "Dim" if "measurement" in info else "Label" if "text" in info else "Part"
        self.post("Read" if review else role, point)

    def close(self):
        self.exit.set()
        if self.thread:
            self.thread.join(timeout=1)

    def run(self):
        windows = {}
        positions = {}
        atom = None
        cls = gui.WNDCLASS()
        cls.hInstance = api.GetModuleHandle(None)
        cls.lpszClassName = "ChutuIndicators" + str(id(self))

        def event(hwnd, msg, wparam, lparam):
            if msg == wc.WM_PAINT:
                paint(hwnd, gui.GetWindowText(hwnd))
                return 0
            if msg == wc.WM_NCHITTEST:
                return wc.HTTRANSPARENT
            return gui.DefWindowProc(hwnd, msg, wparam, lparam)

        cls.lpfnWndProc = event
        style = (wc.WS_EX_NOACTIVATE | wc.WS_EX_TOPMOST | wc.WS_EX_LAYERED |
                 wc.WS_EX_TRANSPARENT | wc.WS_EX_TOOLWINDOW)
        try:
            physical_pixels()
            atom = gui.RegisterClass(cls)
            last = time.monotonic()
            while not self.exit.wait(0.018 if positions else 0.045):
                gui.PumpWaitingMessages()
                now = time.monotonic()
                fraction, last = 1 - exp(-22 * (now - last)), now
                with self.lock:
                    view = self.view
                    targets = {r: t for r, t in self.targets.items() if now - t[2] < 1.25}
                if not targets or not view or not view.visible():
                    targets = {}
                for role in list(positions):
                    if role not in targets:
                        gui.ShowWindow(windows[role], wc.SW_HIDE)
                        del positions[role]
                for role, (tx, ty, _) in targets.items():
                    if role not in windows:
                        win = gui.CreateWindowEx(style, atom, role, wc.WS_POPUP, 0, 0,
                                                 WIDTH, HEIGHT, 0, 0, cls.hInstance, None)
                        windows[role] = win
                        gui.SetLayeredWindowAttributes(win, KEY, 255, wc.LWA_COLORKEY)
                    px, py = positions.get(role, (tx, ty))
                    px, py = px + fraction * (tx - px), py + fraction * (ty - py)
                    positions[role] = px, py
                    x, y = gui.ClientToScreen(view.canvas, (round(px), round(py)))
                    w, h = min(WIDTH, view.width - round(px)), min(HEIGHT, view.height - round(py))
                    if not view.exposed(x, y, w, h):
                        gui.ShowWindow(windows[role], wc.SW_HIDE)
                        continue
                    gui.SetWindowPos(windows[role], wc.HWND_TOPMOST, x, y, w, h,
                                     wc.SWP_NOACTIVATE | wc.SWP_SHOWWINDOW)
                    gui.UpdateWindow(windows[role])
                    self.frames += 1
        except Exception as exc:
            self.warning = "Indicators stopped: " + type(exc).__name__
        finally:
            for hwnd in windows.values():
                if gui.IsWindow(hwnd):
                    gui.DestroyWindow(hwnd)
            if atom:
                gui.UnregisterClass(atom, cls.hInstance)
