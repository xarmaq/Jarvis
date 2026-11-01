"""Perception without screenshots-to-LLM.

`Eyes` is an actor: one thread owns the UI Automation COM client and every UIA call goes through it
(COM objects must stay on the thread that created them). It keeps a snapshot of the foreground window
fresh in the background, so by the time the LLM asks "what can I click?" the answer is already cached.

Reading strategy, cheapest first:
  1. UIA tree, fetched with cache requests and a breadth-first walk that prunes subtrees outside the
     window (Qt apps such as AyuGram expose 30k+ "visible" nodes; a full FindAll takes 7 s, this ~0.3 s).
  2. Windows OCR (Windows.Media.Ocr, ~80 ms) when UIA has little text: canvas apps, games, images.
  3. Pixel grounding with a GUI model lives in grounding.py, used only when 1-2 can't find a target.
"""
import asyncio
import base64
import ctypes
import io
import logging
import queue
import threading
import time
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, field

import mss
import psutil
from PIL import Image

log = logging.getLogger("jarvis")
user32 = ctypes.windll.user32

WALK_BUDGET_S = 0.45
MAX_ELEMENTS = 400
STALE_S = 1.5
IGNORED_EXES = {"island.exe", "jarvis.exe"}   # our own overlay never counts as "the app the user means"

# UIA control type ids -> short names
TYPES = {50000: "Button", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Link", 50006: "Image",
         50007: "ListItem", 50008: "List", 50011: "MenuItem", 50013: "Radio", 50015: "Slider", 50018: "Tab",
         50019: "TabItem", 50020: "Text", 50024: "TreeItem", 50025: "Custom", 50026: "Group", 50029: "DataItem",
         50030: "Document", 50031: "SplitButton", 50032: "Window", 50033: "Pane", 50037: "TitleBar"}
INTERACTIVE = {"Button", "CheckBox", "ComboBox", "Edit", "Link", "ListItem", "MenuItem", "Radio", "Slider",
               "TabItem", "TreeItem", "DataItem", "SplitButton"}
TEXTUAL = {"Text", "ListItem", "DataItem", "Link", "Document", "Edit", "TreeItem", "Custom", "Group"}
INVOKE_FIRST = {"Button", "Link", "MenuItem", "SplitButton", "CheckBox", "Radio"}


@dataclass
class El:
    id: int
    name: str
    kind: str
    rect: tuple[int, int, int, int]     # screen pixels: left, top, right, bottom
    com: object = field(repr=False, default=None)

    @property
    def center(self):
        l, t, r, b = self.rect
        return (l + r) // 2, (t + b) // 2


@dataclass
class Snapshot:
    hwnd: int
    title: str
    exe: str
    rect: tuple[int, int, int, int]
    elements: list[El]
    taken: float
    ms: float

    def interactive(self, filter: str = "") -> list[El]:
        f = filter.lower()
        return [e for e in self.elements if e.kind in INTERACTIVE and (e.name or e.kind == "Edit")
                and (not f or f in e.name.lower())]

    def texts(self) -> list[str]:
        """Visible text in reading order (top-to-bottom, left-to-right), de-duplicated."""
        seen, out = set(), []
        for e in sorted(self.elements, key=lambda e: (e.rect[1] // 12, e.rect[0])):
            name = e.name.strip()
            if e.kind in TEXTUAL and name and name not in seen and len(name) > 1:
                seen.add(name)
                out.append(name)
        return out


class Eyes:
    def __init__(self, on_vision=None, on_snapshot=None):
        self.on_vision = on_vision or (lambda msg: None)   # island visualisation feed
        self.on_snapshot = on_snapshot or (lambda snap: None)  # e.g. learning contact names
        self.snapshot: Snapshot | None = None
        self._jobs: queue.Queue = queue.Queue()
        self._own_pid = psutil.Process().pid
        self.target_hwnd = 0           # last real app window in the foreground
        threading.Thread(target=self._run, name="eyes", daemon=True).start()

    # ---------- public API (any thread) ----------

    def call(self, fn, *args, timeout=15):
        """Run fn(*args) on the eyes thread and wait for the result."""
        fut: Future = Future()
        self._jobs.put((fn, args, fut))
        return fut.result(timeout)

    def prefetch(self):
        """Refresh the snapshot in the background (e.g. the moment the wake word is heard)."""
        self._jobs.put((self._refresh, (), None))

    def fresh(self) -> Snapshot:
        """Snapshot of the current foreground window, re-read only if stale or the window changed."""
        return self.call(self._fresh)

    def invalidate(self):
        """Something was clicked or typed: the cached snapshot no longer shows the screen."""
        if self.snapshot:
            self.snapshot.taken = 0.0

    def peek(self, clip: tuple[int, int, int, int]) -> list[El]:
        """Elements of the current window inside `clip` only (e.g. just the chat list). Not cached: cheap
        polling while waiting for something to appear (search results, a sent message)."""
        return self.call(self._peek, clip)

    # ---------- eyes thread ----------

    def _run(self):
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        self.U = U
        self.uia = comtypes.client.CreateObject(U.CUIAutomation8, interface=U.IUIAutomation)
        self.req = self.uia.CreateCacheRequest()
        for p in (U.UIA_NamePropertyId, U.UIA_ControlTypePropertyId, U.UIA_BoundingRectanglePropertyId):
            self.req.AddProperty(p)
        self.req.TreeScope = U.TreeScope_Element | U.TreeScope_Children
        self.req.TreeFilter = self.uia.ControlViewCondition
        last_fg = None
        while True:
            try:
                fn, args, fut = self._jobs.get(timeout=0.25)
            except queue.Empty:
                fg = user32.GetForegroundWindow()       # window switched: warm the cache before anyone asks
                if fg != last_fg and self._is_app_window(fg):
                    last_fg = self.target_hwnd = fg
                    s = self.snapshot
                    if not (s and s.hwnd == fg and time.time() - s.taken < 0.5):   # a tool just read it
                        self._safe(self._refresh)
                continue
            if fut is None:
                self._safe(fn, *args)
                continue
            try:
                fut.set_result(fn(*args))
            except Exception as e:
                fut.set_exception(e)

    def _safe(self, fn, *args):
        try:
            fn(*args)
        except Exception:
            log.debug("eyes job failed", exc_info=True)

    def _is_app_window(self, hwnd) -> bool:
        if not hwnd or not user32.IsWindowVisible(hwnd):
            return False
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == self._own_pid:
            return False
        try:
            return psutil.Process(pid.value).name().lower() not in IGNORED_EXES
        except psutil.Error:
            return False

    def _current(self) -> int:
        fg = user32.GetForegroundWindow()
        if self._is_app_window(fg):
            self.target_hwnd = fg
        return self.target_hwnd or fg

    def _fresh(self) -> Snapshot:
        s = self.snapshot
        if s and s.hwnd == self._current() and time.time() - s.taken < STALE_S:
            return s
        return self._refresh()

    def _walk(self, hwnd: int, clip=None):
        """Breadth-first walk of the window's UI tree, one cache request per node, pruning every subtree whose
        box lies outside the window (or `clip`). Returns (root, window rect, elements)."""
        t0 = time.perf_counter()
        root = self.uia.ElementFromHandle(hwnd).BuildUpdatedCache(self.req)
        r = root.CachedBoundingRectangle
        win = (r.left, r.top, r.right, r.bottom)
        c = clip or win
        area = (max(win[0], c[0]), max(win[1], c[1]), min(win[2], c[2]), min(win[3], c[3]))
        elements: list[El] = []
        q = deque([root])
        while q and len(elements) < MAX_ELEMENTS and time.perf_counter() - t0 < WALK_BUDGET_S:
            kids = q.popleft().GetCachedChildren()
            if not kids:
                continue
            for i in range(kids.Length):
                k = kids.GetElement(i)
                b = k.CachedBoundingRectangle
                # prune: zero-size or entirely outside the area -> its subtree is not on screen there either
                if b.right <= b.left or b.bottom <= b.top or b.right <= area[0] or b.left >= area[2] \
                        or b.bottom <= area[1] or b.top >= area[3]:
                    continue
                kind = TYPES.get(k.CachedControlType, "Other")
                elements.append(El(len(elements), (k.CachedName or "").strip(), kind,
                                   (b.left, b.top, b.right, b.bottom), k))
                q.append(k.BuildUpdatedCache(self.req))
        return root, win, elements

    def _peek(self, clip):
        t0 = time.perf_counter()
        _, _, elements = self._walk(self._current(), clip)
        log.debug("eyes: peek %d els in %.0f ms", len(elements), (time.perf_counter() - t0) * 1000)
        return elements

    def _refresh(self, hwnd: int = 0) -> Snapshot:
        t0 = time.perf_counter()
        hwnd = hwnd or self._current()
        root, win, elements = self._walk(hwnd)
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            exe = psutil.Process(pid.value).name()
        except psutil.Error:
            exe = "?"
        ms = (time.perf_counter() - t0) * 1000
        self.snapshot = Snapshot(hwnd, root.CachedName or "", exe, win, elements, time.time(), ms)
        log.info("eyes: %s %d els in %.0f ms", exe, len(elements), ms)
        self._safe(self.on_snapshot, self.snapshot)
        return self.snapshot

    # ---------- actions (run on the eyes thread via call) ----------

    def click(self, el: El):
        user32.SetForegroundWindow(self.snapshot.hwnd)
        if el.kind in INVOKE_FIRST:
            try:
                pat = el.com.GetCurrentPattern(self.U.UIA_InvokePatternId)
                if pat:
                    pat.QueryInterface(self.U.IUIAutomationInvokePattern).Invoke()
                    return "invoked"
            except Exception:
                pass
        mouse_click(*el.center)
        return "clicked"

    def set_text(self, el: El, text: str) -> bool:
        try:
            pat = el.com.GetCurrentPattern(self.U.UIA_ValuePatternId)
            if pat:
                pat.QueryInterface(self.U.IUIAutomationValuePattern).SetValue(text)
                return True
        except Exception:
            pass
        return False

    # ---------- visualisation for the island ----------

    def show(self, snap: Snapshot, mode: str, target: El | None = None, boxes: list[El] | None = None):
        """Push a thumbnail of the window plus element boxes (normalised 0-1) to the island."""
        try:
            img = grab(snap.rect, max_w=440)
        except Exception:
            return
        l, t, r, b = snap.rect
        w, h = max(r - l, 1), max(b - t, 1)

        def norm(e: El):
            el, et, er, eb = e.rect
            return [round((el - l) / w, 4), round((et - t) / h, 4), round((er - el) / w, 4), round((eb - et) / h, 4)]

        shown = boxes if boxes is not None else snap.interactive()[:60]
        self.on_vision({"t": "vision", "mode": mode, "img": img, "aspect": round(w / h, 4),
                        "boxes": [norm(e) for e in shown], "target": norm(target) if target else None,
                        "label": target.name[:60] if target else snap.title[:60], "app": snap.exe})


# ---------- helpers ----------

def mouse_click(x: int, y: int, double: bool = False):
    user32.SetCursorPos(x, y)
    for _ in range(2 if double else 1):
        user32.mouse_event(0x0002, 0, 0, 0, 0)   # left down
        user32.mouse_event(0x0004, 0, 0, 0, 0)   # left up


def grab(rect, max_w=1280, fmt="JPEG") -> str:
    l, t, r, b = rect
    with mss.MSS() as s:
        raw = s.grab({"left": l, "top": t, "width": max(r - l, 1), "height": max(b - t, 1)})
    img = Image.frombytes("RGB", raw.size, raw.rgb)
    img.thumbnail((max_w, max_w))
    buf = io.BytesIO()
    img.save(buf, fmt, quality=72)
    return base64.b64encode(buf.getvalue()).decode()


class OCR:
    """Windows' built-in OCR, run with both the Russian and English engines; per line keeps the better read."""

    def __init__(self):
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine
        self.engines = [OcrEngine.try_create_from_language(Language(t)) for t in ("ru", "en-US")]

    def read(self, rect) -> list[tuple[str, tuple[int, int, int, int]]]:
        return asyncio.run(self._read(rect))

    async def _read(self, rect):
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import Buffer
        l, t, r, b = rect
        with mss.MSS() as s:
            shot = s.grab({"left": l, "top": t, "width": max(r - l, 1), "height": max(b - t, 1)})
        data = bytes(shot.bgra)
        buf = Buffer(len(data))
        buf.length = len(data)
        memoryview(buf).cast("B")[:] = data
        bmp = SoftwareBitmap.create_copy_from_buffer(buf, BitmapPixelFormat.BGRA8, *shot.size)
        ru, en = [await e.recognize_async(bmp) for e in self.engines]
        en_lines = [(ln.text, _line_box(ln)) for ln in en.lines]
        lines = []
        for ln in ru.lines:
            text, box = ln.text, _line_box(ln)
            cyr = sum("а" <= c.lower() <= "я" or c in "ёЁ" for c in text)
            if cyr < len(text) * 0.2 and en_lines:      # mostly Latin: the English engine reads it better
                best = max(en_lines, key=lambda e: _overlap(box, e[1]))
                if _overlap(box, best[1]) > 0.5:
                    text = best[0]
            lines.append((text, (l + box[0], t + box[1], l + box[2], t + box[3])))
        return lines


def _line_box(line) -> tuple[float, float, float, float]:
    rs = [w.bounding_rect for w in line.words]
    return (min(r.x for r in rs), min(r.y for r in rs), max(r.x + r.width for r in rs), max(r.y + r.height for r in rs))


def _overlap(a, b) -> float:
    """Intersection over the smaller box's area."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / max(smaller, 1e-6)
