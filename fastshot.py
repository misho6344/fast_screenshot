# -*- coding: utf-8 -*-
"""FastShot v3 — კადრი მაშინვე, ჩასმა მიმდინარე ტაბში."""

import ctypes
import ctypes.wintypes as wt
import faulthandler
import io
import json
import os
import time
import threading
import subprocess
from time import perf_counter

import mss
import keyboard
import winsound
from PIL import Image, ImageDraw
import pystray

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
# Keep diagnostics bounded; rotate once at startup, not on every log write.
try:
    if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 1_000_000:
        old_log = LOG_PATH + ".1"
        try:
            os.remove(old_log)
        except FileNotFoundError:
            pass
        os.replace(LOG_PATH, old_log)
except OSError:
    pass

DEFAULTS = {
    "scan_codes": [51, 52],          # 51 = მძიმე, 52 = წერტილი (ფიზიკური კლავიშები)
    "suppress_keys": True,           # კლავიშები არ იბეჭდება გვერდზე
    "strip_punct": True,             # ველში დარჩენილი „,.“ იშლება
    "monitor": 0,                 # 0 = ყველა მონიტორის სრული სამუშაო სივრცე
    "region": [],
    "paste_delay_ms": 70,
    "enter_delay_ms": 400,
    "submit": True,
    "first_tab": True,               # ყოველთვის Chrome-ის პირველი ტაბი
    "target_titles": ["chrome", "edge", "brave"],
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
CFG["target_titles"] = ["chrome"]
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
kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
kernel32.GlobalFree.restype = wt.HGLOBAL

GMEM_MOVEABLE = 0x0002
CF_DIB = 8
SW_RESTORE = 9


def copy_image_to_clipboard(img):
    # capture() უკვე RGB სურათს აბრუნებს, ამიტომ ზედმეტ convert()-ასლს არ ვქმნით.
    buf = io.BytesIO()
    try:
        img.save(buf, format="BMP")
        data = buf.getvalue()[14:]  # CF_DIB-ს BMP file header არ სჭირდება.
    finally:
        buf.close()

    for _ in range(40):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.001)
    else:
        raise RuntimeError("კლიპბორდი დაკავებულია")

    h = None
    try:
        if not user32.EmptyClipboard():
            raise RuntimeError("კლიპბორდის გასუფთავება ვერ შესრულდა")
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            raise ctypes.WinError(ctypes.get_last_error())
        p = kernel32.GlobalLock(h)
        if not p:
            raise ctypes.WinError(ctypes.get_last_error())
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(CF_DIB, h):
            raise ctypes.WinError(ctypes.get_last_error())
        h = None  # წარმატების შემდეგ მეხსიერებას Windows მართავს.
    finally:
        if h:
            kernel32.GlobalFree(h)
        user32.CloseClipboard()


def capture():
    with mss.MSS() as sct:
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


def bring_chrome_forward():
    """იპოვოს უკვე გაშვებული Chrome-ის მთავარი ფანჯარა; ახალ პროფილს/Chrome-ს არ ქმნის."""
    found = []
    process_names = {}  # ერთი PID-ის სახელი მხოლოდ ერთხელ წავიკითხოთ.
    import psutil

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and window_title(hwnd):
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in process_names:
                try:
                    process_names[pid.value] = psutil.Process(pid.value).name().lower()
                except (psutil.Error, OSError):
                    process_names[pid.value] = ""
            if process_names[pid.value] == "chrome.exe":
                # Chrome-ის ზედა დონის მთავარი ფანჯარა და არა popup/tool window
                cls = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, cls, 256)
                if cls.value == "Chrome_WidgetWin_1":
                    found.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    if not found:
        return None
    # უპირატესობა მიანიჭე უკვე აქტიურ Chrome-ს; სხვა შემთხვევაში პირველ მთავარ ფანჯარას.
    current = user32.GetForegroundWindow()
    hwnd = current if current in found else found[0]
    if not set_foreground(hwnd):
        log("Chrome-ზე ფოკუსის გადატანა ვერ დადასტურდა")
        return None
    return hwnd


def focus_search_field(hwnd):
    """Chrome-ის პირველ ტაბში საიტის ტექსტური ძიების/შეტყობინების ველის პოვნა UI Automation-ით."""
    try:
        from pywinauto import Desktop
    except Exception as e:
        raise RuntimeError("UI Automation ბიბლიოთეკა არ არის დაყენებული (pywinauto)") from e

    win = Desktop(backend="uia").window(handle=hwnd)
    try:
        win.wait("exists enabled visible", timeout=3)
    except Exception:
        pass

    candidates = []
    visible_fields = []
    # მხოლოდ აშკარად ტექსტურ საძიებო/შეტყობინების ველებს ვირჩევთ.
    positive_terms = (
        "search", "find", "query", "keyword", "prompt", "message",
        "ask", "type a message", "write a message", "enter text",
        "ძიებ", "ძებნ", "მოძებნ", "შეტყობინ", "მომწერ", "კითხვის",
        "მოთხოვნ", "ტექსტის შეყვან"
    )
    negative_terms = (
        "address", "omnibox", "location bar", "მისამართ",
        "password", "email", "username", "user name", "phone",
        "სახელი", "პაროლი", "ელფოსტ", "ელ.ფოსტ", "ტელეფონ"
    )

    for control in win.descendants():
        try:
            info = control.element_info
            ctype = info.control_type or ""
            if ctype not in ("Edit", "ComboBox"):
                continue
            name = (info.name or "").strip()
            aid = (info.automation_id or "").strip()
            cls = (info.class_name or "").strip()
            meta = " ".join((name, aid, cls)).lower()

            # მისამართის ზოლი და პირადი მონაცემების ველები არასდროს ავირჩიოთ.
            if any(term in meta for term in negative_terms):
                continue

            try:
                rect = info.rectangle
                width, height = rect.width(), rect.height()
                if width < 100 or height < 15:
                    continue
            except Exception:
                continue

            label = name or aid or cls or "(უსახელო)"
            visible_fields.append(f"{ctype}:{label[:100]}")

            matches = [term for term in positive_terms if term in meta]
            if matches:
                # უფრო კონკრეტულ, პირდაპირ დასახელებულ ველს უპირატესობა აქვს.
                score = 100 + max(len(term) for term in matches)
                if "gemini" in meta and any(
                    term in meta for term in ("prompt", "message", "ask")
                ):
                    score += 10
                candidates.append((score, control, label))
        except Exception:
            continue

    if not candidates:
        log("UIA ველები (საძიებო/შეტყობინების ველი ვერ მოიძებნა): " + repr(visible_fields[:40]))
        raise RuntimeError(
            "პირველ ტაბში საიტის საძიებო ან შეტყობინების ველი ვერ ამოვიცანი. "
            "ველს უნდა ჰქონდეს ამოცნობადი სახელი, მაგალითად Search, Ask, Prompt ან Message. "
            "გაურკვეველ ველში სურათს განზრახ არ ჩავსვამ."
        )

    candidates.sort(key=lambda item: item[0], reverse=True)
    score, target, description = candidates[0]
    try:
        target.click_input()
    except Exception:
        target.set_focus()
    time.sleep(0.15)
    log(f"საიტის ტექსტური ველი: {description!r}, score={score}")
    return True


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
    finally:
        # სურათის საკუთარი მეხსიერება აღარ გვჭირდება — Clipboard-ს უკვე თავისი ასლი აქვს.
        img.close()
    t2 = perf_counter()
    log(f"კადრი {1000*(t1-t0):.0f}მს, კლიპბორდი {1000*(t2-t0):.0f}მს")

    if CFG.get("beep"):
        threading.Thread(target=winsound.Beep, args=(1500, 25), daemon=True).start()

    # 2) Chrome წინა პლანზე (ტაბს არ ვცვლით, თუ first_tab ჩართული არაა)
    hwnd = bring_chrome_forward()
    if not hwnd:
        fatal("გახსნილი Google Chrome ვერ მოიძებნა. FastShot Chrome-ს ავტომატურად არ გახსნის.")
        return
    time.sleep(CFG["paste_delay_ms"] / 1000.0)

    # 3) გადავიდეთ უკვე გახსნილი Chrome-ის პირველ ტაბზე და ვიპოვოთ ვებ-საძიებო ველი UIA-ით.
    try:
        keyboard.send("ctrl+1")
        time.sleep(0.18)
        focus_search_field(hwnd)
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
        time.sleep(60)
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
        pystray.MenuItem("Chrome-ის პოვნის ტესტი", lambda i, it: i.notify("Chrome მოიძებნა" if find_window() else "Chrome ვერ მოიძებნა", "FastShot")),
        pystray.MenuItem("ჰოთკიზის გადატვირთვა", reinstall),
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