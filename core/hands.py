"""Everything Jarvis can do on the PC. Each public function is an LLM tool (docstring = schema).

Functions marked @dangerous wait for a spoken "yes" when config.CONFIRM_DANGEROUS is on.
All tools run on one COM-initialised worker thread (see brain.py).
"""
import base64
import ctypes
import dataclasses
import difflib
import functools
import json
import logging
import re
import os
import subprocess
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus

import keyboard
import ollama
import psutil
import pyperclip
import uiautomation as auto

from config import APP_ALIASES, BROWSER, LLM_MODEL, MODEL_OPTIONS
import browser
import resolve
from resolve import translit

log = logging.getLogger("jarvis")
on_timer = None         # set by main: on_timer(minutes, label) shows a live countdown and announces it
CARD: dict | None = None  # visual result of the last tool, shown on the island (read by brain)
ICON_DIR = Path(__file__).resolve().parent.parent / "cache" / "icons"


def card(kind: str, **data):
    global CARD
    CARD = {"kind": kind, **data}


def _app_icon(target: str) -> str | None:
    """PNG data-URL of an app's icon (cached), extracted from the exe a shortcut points to."""
    if not target or target.startswith("shell:"):
        return None
    exe = _lnk_target(target) if target.endswith(".lnk") else target
    if not exe:
        return None
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    png = ICON_DIR / (Path(exe).stem + ".png")
    if not png.exists():
        ps = ("Add-Type -AssemblyName System.Drawing; "
              f"[System.Drawing.Icon]::ExtractAssociatedIcon('{exe}').ToBitmap().Save('{png}')")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=10,
                       creationflags=0x08000000)
    return "data:image/png;base64," + base64.b64encode(png.read_bytes()).decode() if png.exists() else None
auto.SetGlobalSearchTimeout(2)


def dangerous(fn):
    fn.dangerous = True
    return fn


# ---------- apps ----------

def _start_menu_apps() -> dict[str, str]:
    apps = {}
    for root in (Path(os.environ["ProgramData"]) / "Microsoft/Windows/Start Menu/Programs",
                 Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"):
        for lnk in root.rglob("*.lnk"):
            apps[lnk.stem.lower()] = str(lnk)
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-StartApps | ConvertTo-Json -Compress"],
                             capture_output=True, text=True, timeout=15, creationflags=0x08000000).stdout
        for a in json.loads(out or "[]"):
            apps.setdefault(a["Name"].lower(), "shell:AppsFolder\\" + a["AppID"])
    except Exception:
        pass
    return apps


_APPS: dict[str, str] = {}
threading.Thread(target=lambda: _APPS.update(_start_menu_apps()), daemon=True).start()


def find_app(name: str) -> str | None:
    """Start-menu target for a spoken app name: aliases, exact, substring, fuzzy, then the same on a
    Latin transliteration ("хелиум" -> "helium", "спотифай" -> "spotifay" ~ "spotify")."""
    return _find_app(name) or _find_app(translit(name))


def _find_app(name: str) -> str | None:
    name = name.lower().strip()
    name = APP_ALIASES.get(name, name).lower()
    if not name:
        return None
    if name in _APPS:
        return _APPS[name]
    subs = [k for k in _APPS if name in k]
    if subs:
        return _APPS[min(subs, key=len)]
    close = difflib.get_close_matches(name, _APPS.keys(), n=1, cutoff=0.6)
    return _APPS[close[0]] if close else None


@functools.lru_cache(maxsize=128)
def _lnk_target(lnk: str) -> str:
    """Path of the .exe a Start-menu shortcut points to."""
    ps = f"(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}').TargetPath"
    return subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                          creationflags=0x08000000).stdout.strip()


def _browser_exe() -> str | None:
    lnk = _find_app(BROWSER)
    return _lnk_target(lnk) if lnk and lnk.endswith(".lnk") else None


def open_app(name: str) -> str:
    """Open (launch) an application by name, e.g. "browser", "telegram", "Spotify", "calculator".

    Args:
        name: Application name in English as shown in the Start menu.
    """
    target = find_app(name)
    if target and target.startswith("shell:"):
        subprocess.Popen(["explorer.exe", target])
    elif target:
        os.startfile(target)
    else:
        try:
            os.startfile(name)
        except OSError:
            return f"App '{name}' not found."
    shown = Path(target).stem if target and target.endswith(".lnk") else name
    card("app", name=shown, icon=_app_icon(target))
    return f"Opened {shown}."


@dangerous
def close_app(name: str) -> str:
    """Quit an application completely by name, e.g. "chrome", "telegram". To minimise use window_control.

    Args:
        name: Application or process name.
    """
    lnk = find_app(name)
    exe = Path(_lnk_target(lnk)).name if lnk and lnk.endswith(".lnk") else ""
    name = (exe or name).lower().replace(" ", "").removesuffix(".exe")
    hits = {p.info["name"] for p in psutil.process_iter(["name"])
            if p.info["name"] and name in p.info["name"].lower().replace(" ", "")}
    if not hits:
        return f"No running app matches '{name}'."
    for exe in hits:
        subprocess.run(["taskkill", "/IM", exe], capture_output=True, creationflags=0x08000000)
    return f"Closed {', '.join(hits)}."


def list_windows() -> str:
    """List titles of open windows."""
    titles = [w.Name for w in auto.GetRootControl().GetChildren() if w.ControlTypeName == "WindowControl" and w.Name]
    return "\n".join(titles[:40]) or "No windows."


def focus_window(title: str) -> str:
    """Bring a window to the front by (part of) its title.

    Args:
        title: Part of the window title.
    """
    for w in auto.GetRootControl().GetChildren():
        if w.Name and title.lower() in w.Name.lower():
            w.SetActive()
            w.SetFocus()
            return f"Focused '{w.Name}'."
    return f"No window titled like '{title}'."


def window_control(title: str, action: str) -> str:
    """Minimise, maximise or restore a window by (part of) its title. Use title "" for the active window.

    Args:
        title: Part of the window title, or "" for the active window.
        action: One of "minimize", "maximize", "restore".
    """
    user32 = ctypes.windll.user32
    if title:
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def visit(hwnd, _):
            n = user32.GetWindowTextLengthW(hwnd)
            if n and user32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if title.lower() in buf.value.lower():
                    found.append(hwnd)
            return True

        user32.EnumWindows(visit, 0)
        if not found:
            return f"No window titled like '{title}'."
        hwnds = found
    else:
        hwnds = [user32.GetForegroundWindow()]
    for h in hwnds:
        user32.ShowWindow(h, {"minimize": 6, "maximize": 3, "restore": 9}[action])
    return f"{action} done for {len(hwnds)} window(s)."


# ---------- sound, media, screen ----------

def _volume():
    from pycaw.pycaw import AudioUtilities
    return AudioUtilities.GetSpeakers().EndpointVolume


def set_volume(percent: int) -> str:
    """Set the system volume.

    Args:
        percent: Volume 0-100.
    """
    v = _volume()
    v.SetMute(0, None)
    percent = max(0, min(100, percent))
    v.SetMasterVolumeLevelScalar(percent / 100, None)
    card("level", what="volume", value=percent)
    return f"Volume {percent}%."


def change_volume(delta: int) -> str:
    """Make the system louder (positive) or quieter (negative).

    Args:
        delta: Change in percentage points, e.g. 10 or -20.
    """
    v = _volume()
    now = round(v.GetMasterVolumeLevelScalar() * 100)
    return set_volume(now + delta)


def mute(on: bool) -> str:
    """Mute or unmute the system sound.

    Args:
        on: True to mute, False to unmute.
    """
    v = _volume()
    v.SetMute(1 if on else 0, None)
    card("level", what="volume", value=0 if on else round(v.GetMasterVolumeLevelScalar() * 100), muted=on)
    return "Muted." if on else "Unmuted."


def media(action: str) -> str:
    """Control music/video playback.

    Args:
        action: One of "play_pause", "next", "previous".
    """
    key = {"play_pause": "play/pause media", "next": "next track", "previous": "previous track"}[action]
    keyboard.send(key)
    card("media", action=action)
    return f"Media {action}."


def set_brightness(percent: int) -> str:
    """Set screen brightness.

    Args:
        percent: Brightness 0-100.
    """
    import screen_brightness_control as sbc
    percent = max(0, min(100, percent))
    sbc.set_brightness(percent)
    card("level", what="brightness", value=percent)
    return f"Brightness {percent}%."


# ---------- web (always the user's browser) ----------

def _open_in_browser(url: str):
    exe = _browser_exe()
    if exe:
        subprocess.Popen([exe, browser.FLAG, url])     # the flag matters only when this starts Helium
    else:
        webbrowser.open(url)


def open_url(url: str) -> str:
    """Open a web page in the default browser.

    Args:
        url: Full URL, e.g. https://youtube.com
    """
    _open_in_browser(url if "://" in url else "https://" + url)
    card("web", url=url)
    return f"Opened {url} in {BROWSER}."


def web_search(query: str, site: str = "google") -> str:
    """Search the web and open results in the browser.

    Args:
        query: What to search for.
        site: "google", "youtube" or "maps".
    """
    base = {"youtube": "https://www.youtube.com/results?search_query=",
            "maps": "https://www.google.com/maps/search/"}.get(site, "https://www.google.com/search?q=")
    _open_in_browser(base + quote_plus(query))
    card("search", query=query, site=site)
    return f"Searching {site} for {query} in {BROWSER}."


# ---------- focusing the right window ----------

eyes = None          # eyes.Eyes, set by main
_ocr = None
_SHOWN: list = []    # elements from the last ui_elements listing, addressed by id


def _app_windows() -> list[tuple[int, str, str]]:
    """Visible top-level windows as (hwnd, title, exe)."""
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def visit(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            try:
                found.append((hwnd, buf.value, psutil.Process(pid.value).name()))
            except psutil.Error:
                pass
        return True

    user32.EnumWindows(visit, 0)
    return found


def _activate(hwnd: int):
    """Bring a window to the front. Windows refuses SetForegroundWindow from background processes unless
    the caller just received input, so a no-op Alt tap is sent first (the documented workaround)."""
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)
    eyes.target_hwnd = hwnd
    time.sleep(0.12)


def _focus_app(name: str) -> int:
    """Window of the named app, launched if needed, brought to the front."""
    lnk = find_app(name)
    exe = Path(_lnk_target(lnk)).name.lower() if lnk and lnk.endswith(".lnk") else ""
    want = name.lower()

    def pick():
        for hwnd, title, proc in _app_windows():
            if (exe and proc.lower() == exe) or want in title.lower() or want in proc.lower():
                return hwnd
        return 0

    hwnd = pick()
    if not hwnd:
        open_app(name)
        deadline = time.time() + 8
        while not hwnd and time.time() < deadline:
            time.sleep(0.25)
            hwnd = pick()
    if not hwnd:
        raise RuntimeError(f"{name} has no window")
    _activate(hwnd)
    return hwnd


def _focus(app: str):
    """Act in `app` if given, otherwise in the last real app window the user was in (never in Jarvis)."""
    if app:
        _focus_app(app)
    elif eyes.target_hwnd and ctypes.windll.user32.GetForegroundWindow() != eyes.target_hwnd:
        _activate(eyes.target_hwnd)


# ---------- keyboard / clipboard ----------

def type_text(text: str, app: str = "") -> str:
    """Type text as if on the keyboard into whatever has focus in the app. Prefer type_into, which first
    finds the right field.

    Args:
        text: Text to type.
        app: App to type into, e.g. "telegram". Empty = the app window the user is in.
    """
    _focus(app)
    keyboard.write(text, delay=0.003)
    eyes.invalidate()
    return f"Typed into {_window_name()}."


def press_keys(keys: str, app: str = "") -> str:
    """Press a key or shortcut, e.g. "enter", "ctrl+t", "alt+tab", "win+d", "ctrl+shift+esc".

    Args:
        keys: Key combination.
        app: App to send it to. Empty = the app window the user is in.
    """
    if not keys.startswith("win"):
        _focus(app)
    keyboard.send(keys)
    eyes.invalidate()
    return f"Pressed {keys} in {_window_name()}."


def get_clipboard() -> str:
    """Read the clipboard text."""
    return pyperclip.paste()[:2000] or "Clipboard is empty."


def set_clipboard(text: str) -> str:
    """Copy text to the clipboard.

    Args:
        text: Text to copy.
    """
    pyperclip.copy(text)
    return "Copied."


def _window_name() -> str:
    s = eyes.snapshot
    return f"{s.title or s.exe} ({s.exe})" if s else "the active window"


# ---------- seeing and touching app UIs (see eyes.py, resolve.py) ----------

BROWSER_NAMES = {"browser", "браузер", "helium", "хелиум", "chrome", "web", "интернет"}


def _in_browser(app: str) -> bool:
    """The request is about the web page in Helium (named, or Helium is the window in front)."""
    if app:
        return app.lower() in BROWSER_NAMES
    s = eyes.snapshot
    return bool(s) and s.exe.lower() == "chrome.exe" and s.hwnd == eyes.target_hwnd


def _dom(fn, *args):
    """Run a DOM (DevTools) action; None when Helium has no debugging port, so the caller falls back."""
    if not browser.available():
        log.info("Helium without remote debugging: falling back to UI Automation")
        return None
    return fn(*args, on_vision=eyes.on_vision)


def _snap_after_focus(app: str):
    """Snapshot of the app window: the cached one when it is current (every action invalidates it)."""
    _focus(app)
    return eyes.fresh()


def _press(snap, el) -> str:
    eyes.call(eyes.show, snap, "lock", el, [el])
    how = eyes.call(eyes.click, el)
    eyes.invalidate()
    eyes.call(eyes.show, snap, "click", el, [el])
    return how


def _wait_for(find, clip, timeout=1.5, every=0.08):
    """Poll a region of the window until find(elements) returns something (search results, a sent message)."""
    deadline = time.time() + timeout
    while True:
        hit = find(eyes.peek(clip))
        if hit or time.time() > deadline:
            return hit
        time.sleep(every)


def _visual_click(snap, target: str, double=False) -> tuple[int, int] | None:
    """Pixel fallback: ask the GUI grounding model where `target` is on a screenshot of the window."""
    import grounding
    from eyes import El, grab, mouse_click
    l, t, r, b = snap.rect
    eyes.call(eyes.show, snap, "scan", None, [])
    pt = grounding.locate(grab(snap.rect, max_w=1600), target)   # 1600px: best accuracy/latency trade-off measured
    if not pt:
        return None
    x, y = l + int(pt[0] * (r - l)), t + int(pt[1] * (b - t))
    el = El(-1, target, "Target", (x - 18, y - 18, x + 18, y + 18))
    eyes.call(eyes.show, snap, "lock", el, [el])
    _activate(snap.hwnd)
    mouse_click(x, y, double)
    eyes.call(eyes.show, snap, "click", el, [el])
    return x, y


def click(target: str, app: str = "", double: bool = False) -> str:
    """Click anything visible - a button, link, chat, contact, tab, menu item, field - described in words,
    in any language ("поле поиска", "чат с Лешей", "кнопку отправить"). Looks in the app's UI tree first and,
    if it is not there, finds it visually on the screen. Always try this before saying something is missing.

    Args:
        target: What to click, in words.
        app: App to click in, e.g. "telegram", "browser". Empty = the app window the user is in.
        double: Double-click.
    """
    if _in_browser(app):
        _focus(app)
        r = _dom(browser.click, target)
        if r and not r.startswith("No element"):
            return r
    snap = _snap_after_focus(app)
    el = resolve.find(snap.elements, target)
    if el:
        _press(snap, el)
        return f"Clicked '{el.name[:100]}' [{el.kind}] in {snap.exe}."
    pt = _visual_click(snap, target, double)
    return f"Clicked '{target}' visually at {pt} in {snap.exe}." if pt else f"'{target}' is not visible in {snap.exe}."


def type_into(target: str, text: str, submit: bool = False, app: str = "") -> str:
    """Type text into a field described in words ("поле поиска", "адресная строка", "поле сообщения").
    Finds the field (UI tree, then visually), focuses it, replaces its text.

    Args:
        target: Which field, in words.
        text: Text to enter.
        submit: Press Enter afterwards.
        app: App, e.g. "browser". Empty = the app window the user is in.
    """
    if _in_browser(app):
        _focus(app)
        r = _dom(browser.type_into, target, text, submit)
        if r and not r.startswith("No field"):
            return r
    snap = _snap_after_focus(app)
    el = resolve.find(snap.elements, target, prefer={"Edit", "ComboBox", "Document"})
    if el:
        _press(snap, el)
    elif not _visual_click(snap, target):
        return f"No field like '{target}' in {snap.exe}."
    keyboard.send("ctrl+a")
    keyboard.write(text, delay=0.003)
    if submit:
        keyboard.send("enter")
    eyes.invalidate()
    return f"Entered text into '{el.name if el else target}' in {snap.exe}."


def ui_elements(filter: str = "", app: str = "") -> str:
    """List the clickable elements (buttons, links, fields, list items, tabs) of an app window, with ids.
    For exploring an unfamiliar window; to press something you know, use click.

    Args:
        filter: Optional text to keep only elements whose name contains it.
        app: App to inspect. Empty = the app window the user is in.
    """
    if _in_browser(app) and browser.available():
        return browser.elements(filter)
    snap = _snap_after_focus(app) if app else eyes.fresh()
    items = snap.interactive(filter)[:80]
    _SHOWN[:] = items
    eyes.call(eyes.show, snap, "scan", None, items)
    lines = [f"{i}. [{e.kind}] {e.name[:80]}" for i, e in enumerate(items)]
    return f"Window: {snap.title} ({snap.exe})\n" + ("\n".join(lines) or "Nothing listed; use click with a description.")


def ui_click(id: int) -> str:
    """Click an element by id from the last ui_elements list.

    Args:
        id: Element id from ui_elements.
    """
    el = _SHOWN[id]
    _press(eyes.snapshot, el)
    return f"Clicked {el.name[:120]}."


def read_screen(app: str = "") -> str:
    """Read the visible text of an app window: messages, page text, dialogs, errors. Instant (UI tree,
    then on-device OCR). Use it to answer "what does it say", and to check the result of an action.

    Args:
        app: App to read. Empty = the app window the user is in.
    """
    global _ocr
    if _in_browser(app) and (r := _dom(browser.read)):
        return r
    snap = _snap_after_focus(app) if app else eyes.fresh()
    eyes.call(eyes.show, snap, "read", None, [e for e in snap.elements if e.name][:60])
    texts = snap.texts()
    if sum(map(len, texts)) < 200:              # canvas apps / images: fall back to OCR
        from eyes import OCR
        _ocr = _ocr or OCR()
        texts = [t for t, _ in _ocr.read(snap.rect)]
    body = "\n".join(texts)
    return f"Window: {snap.title} ({snap.exe})\n{body[-4000:]}" if body else "No readable text."


def look_at_screen(question: str, app: str = "") -> str:
    """Look at an app window with vision to answer a question about pictures, layout or colours.
    Slower than read_screen; use only when the answer is not text.

    Args:
        question: What to find out.
        app: App to look at. Empty = the app window the user is in.
    """
    from eyes import grab
    snap = _snap_after_focus(app) if app else eyes.fresh()
    eyes.call(eyes.show, snap, "read", None, [])
    r = ollama.chat(model=LLM_MODEL, think=False, keep_alive=-1,
                    options={**MODEL_OPTIONS[LLM_MODEL], "temperature": 0, "num_predict": 120},
                    messages=[{"role": "user", "content": question + "\nAnswer briefly.",
                               "images": [grab(snap.rect, max_w=960)]}])
    return r.message.content.strip()


# ---------- messengers ----------

_ITEMS = ("ListItem", "DataItem", "TreeItem")


def _pane_split(snap) -> int:
    """x where the chat list ends and the conversation begins (Telegram-style two-pane layout)."""
    msgs = next((e for e in snap.elements if e.kind == "List" and e.name.lower() in ("messages", "сообщения")), None)
    return msgs.rect[0] if msgs else (snap.rect[0] + snap.rect[2]) // 2


def _chat_items(snap):
    split = _pane_split(snap)
    return [e for e in snap.elements if e.kind in _ITEMS and e.name and e.rect[0] < split]


def _message_items(snap):
    """Messages of the open conversation that are actually on screen, top to bottom."""
    split, top, bottom = _pane_split(snap), snap.rect[1], snap.rect[3]
    # real messages carry "Sender<newline>Text<newline>status"; one-word items are field labels (Time, Sender...)
    items = [e for e in snap.elements if e.kind in _ITEMS and "\n" in e.name and e.rect[0] >= split
             and e.rect[3] > top and e.rect[1] < bottom]
    return sorted(items, key=lambda e: e.rect[1])


def _match_chat(snap, contact: str, items=None):
    """Chat whose title (text before the first comma) matches the contact, case-insensitive and
    tolerant to Russian case endings ("Леше" -> "Леша")."""
    best, best_s = None, 0.0
    for variant in resolve.query_variants(contact)[0]:
        for e in items if items is not None else _chat_items(snap):
            s = resolve.score(re.split(r"[,\n]", e.name)[0], variant)
            if s > best_s:
                best, best_s = e, s
    return best if best_s >= 0.6 else None


def open_chat(contact: str, app: str = "telegram") -> str:
    """Open the chat with a person or group in a messenger (searches for it if it is not in the list).

    Args:
        contact: Person or chat name as said, e.g. "папа", "Леша", "Андрей".
        app: Messenger, default "telegram".
    """
    snap = _snap_after_focus(app)
    chat = _match_chat(snap, contact)
    if not chat:
        search = resolve.find(snap.elements, "строка поиска", prefer={"Edit"})
        if not search:
            return f"No search field in {snap.exe}."
        _press(snap, search)
        keyboard.send("ctrl+a")
        keyboard.write(contact, delay=0.002)
        l, t, r, b = snap.rect
        split = _pane_split(snap)
        # results appear asynchronously: watch only the chat list, not the whole window
        chat = _wait_for(lambda els: _match_chat(snap, contact, [e for e in els if e.kind in _ITEMS and e.name]),
                         (l, t, split, b))
    if not chat:
        return f"No chat matching '{contact}' in {snap.exe}."
    _press(snap, chat)
    return f"Opened chat '{re.split(r'[,\n]', chat.name)[0]}'."


def send_message(contact: str, text: str, app: str = "telegram") -> str:
    """Send a message to a person in a messenger: opens their chat, types, sends, and checks it was sent.
    One call does everything; do not use click/type for this.

    Args:
        contact: Person or chat name as said, e.g. "папа", "Леша".
        text: Message text exactly as it should be sent.
        app: Messenger, default "telegram".
    """
    opened = open_chat(contact, app)
    if not opened.startswith("Opened"):
        return opened
    name = opened.split("'")[1]
    snap = eyes.snapshot
    # the composer is the same widget in every chat: the element read a moment ago is still valid
    box = resolve.find(snap.elements, "поле сообщения", prefer={"Edit"}) if snap else None
    if not box:
        snap = eyes.call(eyes._refresh)
        box = resolve.find(snap.elements, "поле сообщения", prefer={"Edit"})
    if not box:
        return f"Opened {name}, but found no message field."
    _press(snap, box)
    keyboard.write(text, delay=0.002)
    keyboard.send("enter")
    l, t, r, b = snap.rect
    needle = text[:30].lower()
    sent = _wait_for(lambda els: any(needle in e.name.lower() for e in els if "\n" in e.name),
                     (_pane_split(snap), (t + b) // 2, r, b), timeout=1.2)
    card("message", contact=name, text=text)
    return f"Sent to {name}: «{text}»" + ("" if sent else " (could not confirm it on screen)")


def read_chat(contact: str = "", app: str = "telegram") -> str:
    """Read the latest messages of a chat (the open one, or open `contact` first).

    Args:
        contact: Person or chat to read; empty = the chat that is open.
        app: Messenger, default "telegram".
    """
    title = ""
    if contact:
        opened = open_chat(contact, app)
        if not opened.startswith("Opened"):
            return opened
        title = opened.split("'")[1]
    snap = eyes.snapshot if title and eyes.snapshot else _snap_after_focus(app)
    if title:
        # just opened: only the conversation pane changed, so read only that region
        l, t, r, b = snap.rect
        snap = dataclasses.replace(snap, elements=eyes.peek((_pane_split(snap), t, r, b)))
    messages = _message_items(snap)
    eyes.call(eyes.show, snap, "read", None, messages[-40:])
    title = title or snap.title.strip("‎ ").split(" – ")[0]
    # a message item's name is "Sender\nText\n...status": keep it on one line per message
    lines = [" | ".join(p for p in e.name.split("\n") if p.strip()) for e in messages]
    return f"Chat: {title}\n" + "\n".join(lines[-20:]) if lines else f"Chat {title} has no readable messages."


# ---------- files / system ----------

def find_files(name: str) -> str:
    """Find files or folders by name in the user's folders (Desktop, Documents, Downloads, ...).

    Args:
        name: Part of the file name.
    """
    home = Path.home()
    roots = [home / d for d in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "OneDrive")]
    found, deadline = [], time.time() + 4
    for root in filter(Path.exists, roots):
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith((".", "node_modules", "$"))]
            for f in dirs + files:
                if name.lower() in f.lower():
                    found.append(os.path.join(dirpath, f))
            if len(found) >= 15 or time.time() > deadline:
                break
    return "\n".join(found[:15]) or "Nothing found."


def open_path(path: str) -> str:
    """Open a file or folder with its default program.

    Args:
        path: Full path.
    """
    os.startfile(path)
    return f"Opened {path}."


def system_status() -> str:
    """Current time, date, battery, CPU and memory usage."""
    b = psutil.sensors_battery()
    bat = f"battery {b.percent}%{' charging' if b.power_plugged else ''}" if b else "no battery"
    cpu, ram = psutil.cpu_percent(0.3), psutil.virtual_memory().percent
    card("status", battery=b.percent if b else None, charging=bool(b and b.power_plugged), cpu=cpu, ram=ram)
    return f"{datetime.now():%A %d %B %Y %H:%M}; {bat}; CPU {cpu}%; RAM {ram}%"


def set_timer(minutes: float, label: str = "") -> str:
    """Start a timer / reminder that Jarvis announces when it ends.

    Args:
        minutes: Duration in minutes (can be fractional).
        label: What the timer is for.
    """
    on_timer(minutes, label)
    card("timer", minutes=minutes, label=label)
    return f"Timer for {minutes} min set."


@dangerous
def run_powershell(command: str) -> str:
    """Run a PowerShell command and return its output. For anything no other tool covers.

    Args:
        command: PowerShell command.
    """
    r = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True,
                       timeout=60, creationflags=0x08000000)
    return ((r.stdout or "") + (r.stderr or ""))[:2000] or "Done, no output."


@dangerous
def power(action: str) -> str:
    """Shut down, restart, sleep or lock the computer.

    Args:
        action: One of "shutdown", "restart", "sleep", "lock".
    """
    cmd = {"shutdown": "shutdown /s /t 5", "restart": "shutdown /r /t 5",
           "sleep": "rundll32.exe powrprof.dll,SetSuspendState 0,1,0",
           "lock": "rundll32.exe user32.dll,LockWorkStation"}[action]
    subprocess.Popen(cmd, shell=True)
    return f"{action} started."


@dangerous
def delete_path(path: str) -> str:
    """Move a file or folder to the Recycle Bin.

    Args:
        path: Full path.
    """
    ps = ("Add-Type -AssemblyName Microsoft.VisualBasic; $p='" + path.replace("'", "''") + "'; "
          "if (Test-Path $p -PathType Container) {[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($p,'OnlyErrorDialogs','SendToRecycleBin')} "
          "else {[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($p,'OnlyErrorDialogs','SendToRecycleBin')}")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=0x08000000)
    return f"Moved {path} to the Recycle Bin."


TOOLS = [open_app, close_app, list_windows, focus_window, window_control, set_volume, change_volume, mute, media,
         set_brightness, open_url, web_search, click, type_into, read_screen, look_at_screen, send_message,
         open_chat, read_chat, ui_elements, ui_click, type_text, press_keys, get_clipboard, set_clipboard,
         find_files, open_path, system_status, set_timer, run_powershell, power, delete_path]
BY_NAME = {f.__name__: f for f in TOOLS}
