# -*- coding: utf-8 -*-
"""FastShot v3 — კადრი მაშინვე, ჩასმა მიმდინარე ტაბში."""

import ctypes
import ctypes.wintypes as wt
import faulthandler
import http.client
import io
import json
import os
import sys
import time
import threading
import subprocess
from time import perf_counter

import mss
import keyboard
import winsound
from PIL import Image, ImageDraw
import pystray
from websocket import create_connection

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

APPDIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "FastShot")
os.makedirs(APPDIR, exist_ok=True)
CFG_PATH = os.path.join(APPDIR, "config.json")
LOG_PATH = os.path.join(APPDIR, "fastshot.log")

DEFAULTS = {
    "scan_codes": [51, 52],          # 51 = მძიმე, 52 = წერტილი (ფიზიკური კლავიშები)
    "suppress_keys": True,           # კლავიშები არ იბეჭდება გვერდზე
    "strip_punct": True,             # ველში დარჩენილი „,.“ იშლება
    "monitor": 1,
    "region": [],
    "paste_delay_ms": 70,
    "enter_delay_ms": 400,
    "submit": True,
    "first_tab": True,               # ყოველთვის Chrome-ის პირველი ტაბი
    "target_titles": ["chrome", "edge", "brave"],
    "cdp_port": 9222,
    "chrome_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "chrome_profile": os.path.join(os.environ.get("LOCALAPPDATA", ""), "ChromeFastShot"),
    "mode": "page_search",
    "beep": True,
}


def log(msg):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except Exception:
        pass


def fatal(msg):
    try:
        ctypes.windll.user32.MessageBoxW(None, str(msg)[:900], "FastShot — შეცდომა", 0x10)
    except Exception:
        pass


def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        save_cfg(cfg)
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, v)
    return cfg


def save_cfg(cfg):
    try:
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


CFG = load_cfg()
# ამ ვერსიაში სამიზნე ყოველთვის პირველი ვებ-ტაბია.
CFG["first_tab"] = True
CFG["mode"] = "page_search"
RUNNING = True
SHOT_LOCK = threading.Lock()

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.OpenClipboard.argtypes = [wt.HWND]
user32.OpenClipboard.restype = wt.BOOL
user32.EmptyClipboard.restype = wt.BOOL
user32.CloseClipboard.restype = wt.BOOL
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE
user32.IsIconic.argtypes = [wt.HWND]
user32.IsIconic.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.BringWindowToTop.restype = wt.BOOL
user32.GetForegroundWindow.restype = wt.HWND
kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wt.HGLOBAL
kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
kernel32.GlobalUnlock.restype = wt.BOOL

GMEM_MOVEABLE = 0x0002
CF_DIB = 8
SW_RESTORE = 9


def copy_image_to_clipboard(img):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "BMP")
    data = buf.getvalue()[14:]
    buf.close()
    for _ in range(40):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.001)
    else:
        raise RuntimeError("კლიპბორდი დაკავებულია")
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        p = kernel32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(CF_DIB, h):
            raise RuntimeError("SetClipboardData ვერ შესრულდა")
    finally:
        user32.CloseClipboard()


def capture():
    with mss.mss() as sct:
        r = CFG.get("region") or []
        idx = int(CFG.get("monitor", 1))
        if len(r) == 4:
            box = {"left": r[0], "top": r[1], "width": r[2], "height": r[3]}
        else:
            if idx >= len(sct.monitors):
                idx = 1 if len(sct.monitors) > 1 else 0
            box = sct.monitors[idx]
        shot = sct.grab(box)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def window_title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if not n:
        return ""
    b = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, b, n + 1)
    return b.value


def find_window():
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            t = window_title(hwnd).lower()
            if t and any(k in t for k in CFG["target_titles"]):
                if not user32.IsIconic(hwnd):
                    found.insert(0, hwnd)
                else:
                    found.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    return found[0] if found else None


def set_foreground(hwnd):
    """ფოკუსის გადატანა გარანტირებულად, გახსნით თუ ჩაკეცილია."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.05)
    if user32.GetForegroundWindow() == hwnd:
        return True
    fg = user32.GetForegroundWindow()
    a = user32.GetWindowThreadProcessId(fg, None)
    b = kernel32.GetCurrentThreadId()
    user32.AttachThreadInput(b, a, True)
    try:
        for _ in range(25):
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            if user32.GetForegroundWindow() == hwnd:
                return True
            time.sleep(0.012)
        return False
    finally:
        user32.AttachThreadInput(b, a, False)


def launch_chrome():
    exe = CFG["chrome_path"]
    if not os.path.exists(exe):
        log("chrome.exe ვერ მოიძებნა")
        return False
    log("Chrome-ს ვუშვებ დებაგ-პორტით")
    subprocess.Popen([exe, f'--remote-debugging-port={CFG["cdp_port"]}',
                      f'--user-data-dir={CFG["chrome_profile"]}',
                      "--restore-last-session", "--no-first-run",
                      "--no-default-browser-check"])
    time.sleep(2.0)
    return True


def bring_chrome_forward():
    hwnd = find_window()
    if not hwnd:
        if not launch_chrome():
            return None
        hwnd = find_window()
        if not hwnd:
            return None
    if not set_foreground(hwnd):
        log("ფოკუსი ვერ გადავიტანე — მაინც ვცდი")
    return hwnd


def cdp_pages():
    conn = http.client.HTTPConnection("127.0.0.1", int(CFG["cdp_port"]), timeout=4.0)
    try:
        conn.request("GET", "/json/list")
        data = json.loads(conn.getresponse().read())
    finally:
        conn.close()
    return [t for t in data if t.get("type") == "page"
            and not t.get("url", "").startswith(("chrome://", "devtools://"))]


class CDP:
    def __init__(self, url):
        self.ws = create_connection(url, timeout=5.0, suppress_origin=True)
        self.i = 0

    def call(self, method, params=None):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": method, "params": params or {}}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.i:
                return m.get("result", {})

    def eval(self, expr):
        r = self.call("Runtime.evaluate",
                      {"expression": expr, "returnByValue": True, "awaitPromise": True})
        return r.get("result", {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


JS_FOCUS = r"""
(() => {
  const strip = %STRIP%;
  const selector = [
    'input[type="search"]', 'input[role="searchbox"]', '[role="searchbox"]',
    'input[name="q"]', 'input[name="s"]', 'input[name="search"]',
    'input[name="query"]', 'input[name="keyword"]',
    'input[placeholder*="search" i]', 'input[aria-label*="search" i]',
    'input[placeholder*="ძებნ"]', 'input[aria-label*="ძებნ"]',
    'form[role="search"] input:not([type="hidden"])',
    'form[action*="search" i] input:not([type="hidden"])',
    '[contenteditable="true"][role="searchbox"]'
  ].join(',');
  const visible = el => {
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    return r.width >= 40 && r.height >= 10 && r.bottom > 0 && r.top < innerHeight &&
      st.display !== 'none' && st.visibility !== 'hidden' && st.opacity !== '0' &&
      !el.disabled && !el.readOnly;
  };
  const score = el => {
    if (!visible(el)) return -1;
    const form = el.closest('form');
    const s = [el.type, el.name, el.id, el.placeholder,
      el.getAttribute('aria-label'), el.getAttribute('role'),
      form?.getAttribute('role'), form?.getAttribute('action')].join(' ').toLowerCase();
    let v = 0;
    if (el.type === 'search') v += 100;
    if (['q','s','search','query','keyword'].includes(el.name)) v += 90;
    if (s.includes('search') || s.includes('ძებნ')) v += 70;
    if (el.getAttribute('role') === 'searchbox') v += 80;
    if (form?.getAttribute('role') === 'search') v += 60;
    if (form?.getAttribute('action')?.toLowerCase().includes('search')) v += 50;
    const r = el.getBoundingClientRect();
    v += Math.min(r.width, 600) / 30;
    if (r.top < innerHeight * 0.4) v += 10;
    return v;
  };
  let best = null, bestScore = 0;
  for (const el of document.querySelectorAll(selector)) {
    const v = score(el);
    if (v > bestScore) { best = el; bestScore = v; }
  }
  if (!best) return '';
  best.scrollIntoView({block: 'center'});
  best.focus({preventScroll: true});
  if (strip && typeof best.value === 'string' && best.value) {
    const cleaned = best.value.replace(/[.,]{1,2}\\s*$/, '');
    if (cleaned !== best.value) {
      best.value = cleaned;
      best.dispatchEvent(new Event('input', {bubbles: true}));
    }
  }
  if (best.setSelectionRange && typeof best.value === 'string') {
    try { best.setSelectionRange(best.value.length, best.value.length); } catch (e) {}
  }
  return (best.name || best.id || best.placeholder ||
    best.getAttribute('aria-label') || best.tagName).slice(0, 70);
})()
"""


def focus_search_field():
    """მხოლოდ Chrome-ის პირველი ვებ-ტაბის საძიებო ველი."""
    js = JS_FOCUS.replace("%STRIP%", "true" if CFG.get("strip_punct") else "false")
    pages = cdp_pages()
    if not pages:
        raise RuntimeError("Chrome-ში ვებ-ტაბი ვერ მოიძებნა")
    target = pages[0]
    log(f"პირველი ტაბი: {target.get('title', '')[:100]} | {target.get('url', '')[:160]}")
    c = None
    try:
        c = CDP(target["webSocketDebuggerUrl"])
        c.call("Page.enable")
        c.call("Runtime.enable")
        c.call("Page.bringToFront")
        time.sleep(0.15)
        desc = c.eval(js)
        if not desc:
            raise RuntimeError("პირველ ტაბში საძიებო ველი ვერ მოიძებნა")
        log(f"პირველი ტაბის საძიებო ველი: {desc!r}")
        return True
    finally:
        if c is not None:
            c.close()



LAT = []


def do_shot(manual=False):
    if not SHOT_LOCK.acquire(blocking=False):
        log("კადრი უკვე მიდის — გამოტოვება")
        return
    try:
        _shot(manual)
    finally:
        SHOT_LOCK.release()


def _shot(manual=False):
    if not RUNNING and not manual:
        return
    log("--- კადრი ---")
    t0 = perf_counter()

    # 1) კადრი მაშინვე — ფოკუსის შეცვლამდე
    try:
        img = capture()
    except Exception as e:
        log(f"capture FAIL: {e}")
        fatal(f"კადრი ვერ გაკეთდა:\n{e}")
        return
    t1 = perf_counter()
    try:
        copy_image_to_clipboard(img)
    except Exception as e:
        log(f"clipboard FAIL: {e}")
        fatal(f"კლიპბორდში ჩასმა ვერ მოხდა:\n{e}")
        return
    t2 = perf_counter()
    log(f"კადრი {1000*(t1-t0):.0f}მს, კლიპბორდი {1000*(t2-t0):.0f}მს")

    if CFG.get("beep"):
        threading.Thread(target=winsound.Beep, args=(1500, 25), daemon=True).start()

    # 2) Chrome წინა პლანზე (ტაბს არ ვცვლით, თუ first_tab ჩართული არაა)
    hwnd = bring_chrome_forward()
    if not hwnd:
        fatal("Chrome ვერ მოიძებნა. შეამოწმე config.json-ში chrome_path.")
        return
    time.sleep(CFG["paste_delay_ms"] / 1000.0)

    # 3) ყოველთვის პირველი Chrome ტაბის ვებსაიტის საძიებო ველი.
    # Ctrl+L fallback გამორთულია — მისამართის ზოლი სამიზნე არ არის.
    try:
        keyboard.send("ctrl+1")
        time.sleep(0.18)
        focus_search_field()
    except Exception as e:
        log(f"პირველი ტაბის საძიებო ველში გადასვლა ვერ მოხერხდა: {e}")
        fatal(f"სქრინშოტი აღებულია, მაგრამ პირველ ტაბში საძიებო ველი ვერ მოიძებნა.\\n\\n{e}")
        return

    # 4) სურათის ჩასმა და ძებნის გაშვება.
    keyboard.send("ctrl+v")
    log("სურათის ჩასმის ბრძანება გაგზავნილია")
    if CFG.get("submit"):
        time.sleep(CFG["enter_delay_ms"] / 1000.0)
        keyboard.send("enter")

    LAT.append(((t1 - t0) * 1000, (t2 - t0) * 1000, (perf_counter() - t0) * 1000))
    del LAT[:-20]
    log(f"დასრულდა {1000*(perf_counter()-t0):.0f}მს")


# ---------------- ჰოთკიზი ----------------
_handles = []


def install_hotkey():
    global _handles
    for h in _handles:
        try:
            keyboard.unhook(h)
        except Exception:
            pass
    _handles = []

    codes = [int(c) for c in CFG["scan_codes"]]
    state, fired = set(), [False]
    suppress = bool(CFG.get("suppress_keys"))

    def press(e):
        try:
            code = e.scan_code
        except Exception:
            return
        if code not in codes:
            return
        state.add(code)
        if not fired[0] and set(codes) <= state:
            fired[0] = True
            log(f"ჰოთკიზი დაიჭირა: {sorted(state)}")
            threading.Thread(target=do_shot, daemon=True).start()

    def release(e):
        try:
            code = e.scan_code
        except Exception:
            return
        if code in codes:
            state.discard(code)
            if not state:
                fired[0] = False

    for c in codes:
        _handles.append(keyboard.on_press_key(c, press, suppress=suppress))
        _handles.append(keyboard.on_release_key(c, release, suppress=suppress))
    log(f"ჰოთკიზი დაყენებულია: სკან-კოდები {codes}, suppress={suppress}")


def watchdog():
    while True:
        time.sleep(15)
        try:
            lst = getattr(keyboard, "_listener", None)
            alive = bool(lst and getattr(lst, "listening", False))
        except Exception:
            alive = False
        if not alive:
            log("hook მკვდარია → ხელახლა")
            try:
                install_hotkey()
            except Exception as e:
                log(f"reinstall FAIL: {e}")


def icon_img(on=True):
    img = Image.new("RGB", (64, 64), "#111" if on else "#555")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((10, 20, 54, 48), 6, fill="#f2f2f2")
    d.ellipse((24, 26, 40, 42), fill="#111")
    d.rectangle((26, 14, 38, 22), fill="#f2f2f2")
    return img


def full_uninstall_and_quit(icon, item):
    subprocess.Popen('schtasks /delete /tn FastShot /f', shell=True)
    subprocess.Popen('reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run" '
                     '/v ChromeFastShot /f', shell=True)
    icon.stop()
    time.sleep(0.4)
    os._exit(0)


def main():
    mutex = kernel32.CreateMutexW(None, False, "FastShotSingleInstance")
    if ctypes.get_last_error() == 183:
        log("უკვე გაშვებულია — გავდივარ")
        return

    faulthandler.enable(open(LOG_PATH, "a"))
    log(f"=== გაშვება, admin={bool(ctypes.windll.shell32.IsUserAnAdmin())} ===")

    try:
        install_hotkey()
    except Exception as e:
        log(f"hotkey FAIL: {e}")
        fatal(f"ღილაკების დაჭერა ვერ ჩაირთო:\n{e}\n\nსცადე ადმინისტრატორად გაშვება.")

    threading.Thread(target=watchdog, daemon=True).start()

    def toggle(icon, item):
        global RUNNING
        RUNNING = not RUNNING
        icon.icon = icon_img(RUNNING)
        icon.update_menu()

    def test(icon, item):
        threading.Thread(target=do_shot, args=(True,), daemon=True).start()

    def bench(icon, item):
        if not LAT:
            return icon.notify("ჯერ არ გაშვებულა", "FastShot")
        a, b, c = LAT[-1]
        icon.notify(f"კადრი {a:.0f}მს · კლიპბორდი {b:.0f}მს · სულ {c:.0f}მს", "FastShot")

    def test_cdp(icon, item):
        try:
            icon.notify(f"პორტი ღიაა, ტაბები: {len(cdp_pages())}", "FastShot")
        except Exception as e:
            icon.notify(f"პორტი დახურულია: {e}", "FastShot")

    def switch_mode(icon, item):
        CFG["mode"] = "omnibox" if CFG["mode"] == "page_search" else "page_search"
        save_cfg(CFG)
        icon.update_menu()

    def switch_tab_mode(icon, item):
        CFG["first_tab"] = not CFG.get("first_tab")
        save_cfg(CFG)
        icon.update_menu()

    def reinstall(icon, item):
        try:
            install_hotkey()
            icon.notify("ჰოთკიზი გადატვირთულია", "FastShot")
        except Exception as e:
            icon.notify(f"ვერ: {e}", "FastShot")

    def quit_(icon, item):
        icon.stop()
        os._exit(0)

    menu = pystray.Menu(
        pystray.MenuItem(lambda i: "⏸ შეჩერება" if RUNNING else "▶ გაშვება",
                         toggle, default=True),
        pystray.MenuItem("ტესტი (კადრი + ჩასმა)", test),
        pystray.MenuItem("ლოგი", lambda i, it: os.startfile(LOG_PATH)),
        pystray.MenuItem("სიჩქარის გაზომვა", bench),
        pystray.MenuItem("პორტის შემოწმება", test_cdp),
        pystray.MenuItem("ტაბი: პირველი", switch_tab_mode,
                         checked=lambda i: CFG.get("first_tab")),
        pystray.MenuItem("ჰოთკიზის გადატვირთვა", reinstall),
        pystray.MenuItem("რეჟიმი: მისამართის ზოლი", switch_mode,
                         checked=lambda i: CFG["mode"] == "omnibox"),
        pystray.MenuItem("კონფიგი", lambda i, it: os.startfile(CFG_PATH)),
        pystray.MenuItem("გასვლა (3 წუთში ბრუნდება)", quit_),
        pystray.MenuItem("სრულად გამორთვა", full_uninstall_and_quit),
    )

    pystray.Icon("FastShot", icon_img(), "FastShot (მძიმე+წერტილი)", menu).run()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        log("FATAL:\n" + traceback.format_exc())
        fatal(f"პროგრამა ჩავარდა:\n{e}")