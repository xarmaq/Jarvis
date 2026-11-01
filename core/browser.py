"""Helium (Chromium) driven through the DevTools protocol instead of screenshots.

Helium is started with --remote-debugging-port (its shortcuts carry the flag; hands.open_url adds it), so
Jarvis can read the page text and press elements by their DOM labels: exact, instant, independent of
layout, language-agnostic for icon buttons that have an aria-label ("Play", "Like").

Element choice reuses resolve.find (stems, RU->EN synonyms, transliteration), fed with DOM candidates;
clicks are real mouse events at the element's centre (Input.dispatchMouseEvent), which web apps such as
Spotify accept where a synthetic element.click() is ignored.
"""
import itertools
import json
import logging
import threading
import urllib.request
from dataclasses import dataclass

from websockets.sync.client import connect

import resolve

log = logging.getLogger("jarvis")
PORT = 9222
FLAG = f"--remote-debugging-port={PORT}"

# visible, pressable things: what a person would call a button, link, tab, field, item
CANDIDATES_JS = r"""
(() => {
  const sel = 'a,button,input,textarea,select,summary,[role=button],[role=link],[role=tab],[role=menuitem],' +
              '[role=option],[role=checkbox],[role=switch],[role=row],[role=gridcell],[role=listitem],' +
              '[contenteditable=true],[aria-label],[data-testid],[onclick]';
  const out = [], seen = new Set();
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4 || r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth) continue;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || +st.opacity === 0) continue;
    let text = (el.getAttribute('aria-label') || el.innerText || el.value || el.title ||
                el.getAttribute('placeholder') || el.getAttribute('alt') || el.dataset.testid || '').trim();
    text = text.replace(/\s+/g, ' ').slice(0, 120);
    if (!text || seen.has(el)) continue;
    seen.add(el);
    const tag = el.tagName.toLowerCase(), role = el.getAttribute('role') || '';
    out.push({i: out.length, text, tag, role, rect: [r.left, r.top, r.right, r.bottom],
              editable: !!(tag === 'input' || tag === 'textarea' || el.isContentEditable)});
    window.__jarvis = window.__jarvis || []; window.__jarvis[out.length - 1] = el;
  }
  return out;
})()
"""
TEXT_JS = r"""
(() => {
  const main = document.querySelector('main,[role=main],article') || document.body;
  return {title: document.title, url: location.href,
          text: (main.innerText || '').replace(/\n{3,}/g, '\n\n').slice(0, 6000)};
})()
"""
KIND = {"a": "Link", "button": "Button", "input": "Edit", "textarea": "Edit", "select": "ComboBox", "link": "Link", "tab": "TabItem", "menuitem": "MenuItem", "option": "ListItem",
        "checkbox": "CheckBox", "switch": "CheckBox", "row": "ListItem", "gridcell": "ListItem", "listitem": "ListItem"}


@dataclass
class DomEl:
    i: int
    name: str
    kind: str
    rect: tuple

    @property
    def center(self):
        l, t, r, b = self.rect
        return (l + r) / 2, (t + b) / 2


class BrowserUnavailable(RuntimeError):
    pass


def available() -> bool:
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=0.5)
        return True
    except OSError:
        return False


def _active_page() -> dict:
    try:
        pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=1))
    except OSError as e:
        raise BrowserUnavailable("Helium is not running with remote debugging") from e
    pages = [p for p in pages if p.get("type") == "page" and not p.get("url", "").startswith("devtools://")]
    if not pages:
        raise BrowserUnavailable("no open tab")
    return pages[0]                       # the list is ordered by last activation


class Page:
    """One CDP session to the tab the user is looking at."""

    def __init__(self):
        self.info = _active_page()
        self.ws = connect(self.info["webSocketDebuggerUrl"], max_size=50_000_000, open_timeout=2)
        self.ids = itertools.count(1)

    def __enter__(self):
        # a tab opened a moment ago (open_url, web_search) may still be loading: give it up to 3 s
        for _ in range(30):
            if self.eval("document.readyState") in ("interactive", "complete"):
                break
            threading.Event().wait(0.1)
        return self

    def __exit__(self, *exc):
        self.ws.close()

    def send(self, method: str, wait: bool = True, **params):
        """CDP call. wait=False fires and forgets: the reply to an input event that starts a navigation
        only arrives once the navigation has committed (measured 10 s on a link click)."""
        mid = next(self.ids)
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        if not wait:
            return {}
        while True:
            msg = json.loads(self.ws.recv(timeout=10))
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"].get("message"))
                return msg.get("result", {})

    def eval(self, expression: str):
        r = self.send("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")

    def candidates(self) -> list[DomEl]:
        out = []
        for c in self.eval(CANDIDATES_JS) or []:
            kind = KIND.get(c["role"], KIND.get(c["tag"], "Other")) if c["role"] else KIND.get(c["tag"], "Other")
            if c["editable"]:
                kind = "Edit"
            out.append(DomEl(c["i"], c["text"], kind, tuple(c["rect"])))
        return out

    def mouse_click(self, x: float, y: float):
        for kind in ("mouseMoved", "mousePressed"):
            self.send("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        self.send("Input.dispatchMouseEvent", wait=False, type="mouseReleased", x=x, y=y, button="left", clickCount=1)

    def screenshot(self, width=440) -> tuple[str, float, tuple[float, float]]:
        """JPEG of the viewport (base64), its aspect ratio and its CSS size."""
        m = self.send("Page.getLayoutMetrics")["cssVisualViewport"]
        scale = width / m["clientWidth"]
        shot = self.send("Page.captureScreenshot", format="jpeg", quality=55,
                         clip={"x": m["pageX"], "y": m["pageY"], "width": m["clientWidth"],
                               "height": m["clientHeight"], "scale": scale})
        return shot["data"], m["clientWidth"] / m["clientHeight"], (m["clientWidth"], m["clientHeight"])


def _show(page: Page, on_vision, mode: str, target: DomEl | None, boxes: list[DomEl]) -> dict | None:
    """Send the island a frame of the viewport with element boxes; returns it so a follow-up frame can reuse
    the screenshot (each capture costs ~100-300 ms)."""
    try:
        img, aspect, (w, h) = page.screenshot()
    except Exception:
        return None

    def norm(e):
        l, t, r, b = e.rect
        return [round(l / w, 4), round(t / h, 4), round((r - l) / w, 4), round((b - t) / h, 4)]

    frame = {"t": "vision", "mode": mode, "img": img, "aspect": round(aspect, 4), "boxes": [norm(e) for e in boxes],
             "target": norm(target) if target else None, "label": target.name[:60] if target else page.info["title"][:60],
             "app": "Helium"}
    on_vision(frame)
    return frame


def read(on_vision=lambda m: None) -> str:
    with Page() as p:
        info = p.eval(TEXT_JS)
        _show(p, on_vision, "read", None, [])
    return f"Page: {info['title']} ({info['url']})\n{info['text']}"


def click(target: str, on_vision=lambda m: None, prefer=None) -> str:
    with Page() as p:
        els = p.candidates()
        el = resolve.find(els, target, prefer=prefer)
        if not el:
            _show(p, on_vision, "scan", None, els[:60])
            return f"No element like '{target}' on {p.info['title']!r}."
        r = p.eval(f"(() => {{ const e = window.__jarvis[{el.i}]; e.scrollIntoView({{block:'nearest', inline:'nearest'}});"
                   f" const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }})()")
        el.rect = tuple(r)
        frame = _show(p, on_vision, "lock", el, [el])
        p.mouse_click(*el.center)
        if frame:
            on_vision({**frame, "mode": "click"})
        return f"Clicked '{el.name[:100]}' [{el.kind}] on {p.info['title']!r}."


def type_into(target: str, text: str, submit: bool, on_vision=lambda m: None) -> str:
    with Page() as p:
        els = [e for e in p.candidates() if e.kind == "Edit"]
        el = resolve.find(els, target, prefer={"Edit"}) or (els[0] if len(els) == 1 else None)
        if not el:
            return f"No field like '{target}' on {p.info['title']!r}."
        _show(p, on_vision, "lock", el, [el])
        p.mouse_click(*el.center)
        p.eval(f"(() => {{ const e = window.__jarvis[{el.i}]; if ('value' in e) {{ e.select && e.select(); }} }})()")
        p.send("Input.insertText", text=text)
        if submit:
            for kind in ("keyDown", "keyUp"):
                p.send("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13)
        return f"Entered text into '{el.name[:80]}' on {p.info['title']!r}."


def elements(filter: str = "") -> str:
    with Page() as p:
        els = [e for e in p.candidates() if not filter or filter.lower() in e.name.lower()][:80]
        return f"Page: {p.info['title']}\n" + "\n".join(f"{e.i}. [{e.kind}] {e.name[:80]}" for e in els)


def screenshot_b64(width=1280) -> str:
    with Page() as p:
        return p.screenshot(width=width)[0]
