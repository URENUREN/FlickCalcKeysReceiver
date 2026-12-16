# -*- coding: utf-8 -*-
import mimetypes

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/json", ".json")

import os
import sys
import json
import socket
import threading
import logging
import ctypes
import winreg
import tkinter as tk
import webbrowser
from werkzeug.serving import make_server
from flask import Flask, request, send_from_directory, Response, jsonify
import pyautogui
import pyperclip
import qrcode
from PIL import Image, ImageTk, ImageDraw
import pystray
from pystray import MenuItem as item
import urllib.request
import ctypes

# --- ① 二重起動防止（Windowsのミューテックスによる確実な排他） ---
MUTEX_NAME = "FlickCalcKeysReceiver_SingleInstance_Mutex"
_MUTEX_HANDLE = None

def prevent_double_instance():
    global _MUTEX_HANDLE
    if os.name == "nt":
        try:
            # Windowsのシステム全体でユニークな名前のミューテックスを作成
            _MUTEX_HANDLE = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
            # ERROR_ALREADY_EXISTS (183) の場合、すでに別のインスタンスが起動している
            if ctypes.windll.kernel32.GetLastError() == 183:
                sys.exit(0)
        except Exception:
            pass

prevent_double_instance()


def set_app_user_model_id():
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "FlickCalcKeysReceiver.App.1"
            )
        except Exception:
            pass


set_app_user_model_id()


def detach_and_hide_console():
    if os.name == "nt":
        try:
            hwnd = ctypes.windll.kernel32.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 0)
            ctypes.windll.kernel32.FreeConsole()
        except Exception:
            pass


detach_and_hide_console()

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

DEFAULT_PORT = 42555
APP_NAME = "FlickCalcKeysReceiver"
ICON_FILENAME = "FlickCalcKeysReceiver.ico"
ANDROID_APP_URL = "https://play.google.com/store/apps/details?id=com.urenuren.flick_calc_keys"
CURRENT_VERSION = "v1.0.0"
GITHUB_REPO = "URENUREN/FlickCalcKeysReceiver"  
pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.0

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_KEYUP = 0x0002

# Windows仮想キーコード
VK_CAPITAL = 0x14
VK_KANJI = 0x19
VK_ESCAPE = 0x1B
VK_CONVERT = 0x1C
VK_NONCONVERT = 0x1D
VK_F7 = 0x76
VK_NUMLOCK = 0x90
VK_DBE_ALPHANUMERIC = 0xF0
VK_DBE_KATAKANA = 0xF1
VK_DBE_HIRAGANA = 0xF2


def get_base_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def resolve_icon_path():
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, ICON_FILENAME))
    candidates.append(os.path.join(get_base_dir(), ICON_FILENAME))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def resolve_web_dir():
    candidates = [os.path.join(get_base_dir(), "web")]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "web"))
    for path in candidates:
        if os.path.isdir(path) and os.path.isfile(os.path.join(path, "index.html")):
            return path
    for path in candidates:
        if os.path.isdir(path):
            return path
    return None


STATE_FILE = os.path.join(get_base_dir(), "receiver_state.json")

default_state = {
    "receiver_enabled": True,
    "hide_on_startup": False,
    "last_closed_to_tray": False,
    "port": DEFAULT_PORT,
    "qr_visible": True,
    "window_geometry": "340x515",  # デフォルトの理想サイズ
}


def _sanitize_port(val, fallback: int = DEFAULT_PORT) -> int:
    try:
        p = int(val)
        if 1024 <= p <= 65535:
            return p
    except Exception:
        pass
    return fallback


def load_state() -> dict:
    data = dict(default_state)
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    data["receiver_enabled"] = bool(loaded.get("receiver_enabled", True))
                    data["hide_on_startup"] = bool(loaded.get("hide_on_startup", False))
                    data["last_closed_to_tray"] = bool(loaded.get("last_closed_to_tray", False))
                    data["port"] = _sanitize_port(loaded.get("port", DEFAULT_PORT), DEFAULT_PORT)
                    data["qr_visible"] = bool(loaded.get("qr_visible", True))
                    data["window_geometry"] = loaded.get("window_geometry", "340x515")
    except Exception:
        pass
    return data


state_lock = threading.Lock()
clipboard_lock = threading.Lock()
server_lock = threading.Lock()

initial_state = load_state()
receiver_enabled = initial_state["receiver_enabled"]
hide_on_startup = initial_state["hide_on_startup"]
last_closed_to_tray = initial_state["last_closed_to_tray"]
current_port = initial_state["port"]
qr_visible = initial_state["qr_visible"]


def save_state():
    try:
        with state_lock:
            # root が存在していれば現在のサイズと位置（例: "340x515+200+150"）を取得
            geom = root.geometry() if root else initial_state.get("window_geometry", "340x515")
            payload = {
                "receiver_enabled": receiver_enabled,
                "hide_on_startup": hide_on_startup,
                "last_closed_to_tray": last_closed_to_tray,
                "port": current_port,
                "qr_visible": qr_visible,
                "window_geometry": geom,
            }
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def is_receiver_enabled() -> bool:
    with state_lock:
        return receiver_enabled


def set_receiver_enabled(enabled: bool, persist: bool = True):
    global receiver_enabled
    with state_lock:
        receiver_enabled = bool(enabled)
    if persist:
        save_state()
    refresh_ui()
    if tray_icon:
        try:
            tray_icon.update_menu()
        except Exception:
            pass


def set_hide_on_startup(value: bool, persist: bool = True):
    global hide_on_startup
    with state_lock:
        hide_on_startup = bool(value)
    if persist:
        save_state()


def set_last_closed_to_tray(value: bool, persist: bool = True):
    global last_closed_to_tray
    with state_lock:
        last_closed_to_tray = bool(value)
    if persist:
        save_state()


def get_current_port() -> int:
    with state_lock:
        return current_port


def set_current_port(new_port: int, persist: bool = True):
    global current_port
    with state_lock:
        current_port = _sanitize_port(new_port, DEFAULT_PORT)
    if persist:
        save_state()


def is_qr_visible() -> bool:
    with state_lock:
        return qr_visible


def set_qr_visible(value: bool, persist: bool = True):
    global qr_visible
    with state_lock:
        qr_visible = bool(value)
    if persist:
        save_state()


def fast_mouse_move(dx, dy):
    ix, iy = int(dx), int(dy)
    if ix != 0 or iy != 0:
        ctypes.windll.user32.mouse_event(MOUSEEVENTF_MOVE, ix, iy, 0, 0)


def fast_mouse_wheel(wheel):
    iw = int(wheel * 120)
    if iw != 0:
        ctypes.windll.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, iw, 0)


def tap_vk(vk_code: int):
    if os.name == "nt":
        try:
            ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)
        except Exception:
            pass


def get_local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    finally:
        s.close()
    try:
        _, _, ip_list = socket.gethostbyname_ex(socket.gethostname())
        for ip in ip_list:
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except Exception:
        pass
    return "127.0.0.1"


app = Flask(__name__)
log = logging.getLogger("werkzeug")
log.setLevel(logging.ERROR)
log.disabled = True
app.logger.disabled = True


@app.after_request
def add_response_headers(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response


cmds = {
    "LCLICK": lambda: pyautogui.click(),
    "RCLICK": lambda: pyautogui.rightClick(),
    "MCLICK": lambda: pyautogui.middleClick(),
    "LDOWN": lambda: pyautogui.mouseDown(button="left"),
    "LUP": lambda: pyautogui.mouseUp(button="left"),
    "RDOWN": lambda: pyautogui.mouseDown(button="right"),
    "RUP": lambda: pyautogui.mouseUp(button="right"),
    "BACKSPACE": lambda: pyautogui.press("backspace"),
    "DELETE": lambda: pyautogui.press("delete"),
    "ENTER": lambda: pyautogui.press("enter"),
    "SPACE": lambda: pyautogui.press("space"),
    "TAB": lambda: pyautogui.press("tab"),
    "UNDO": lambda: pyautogui.hotkey("ctrl", "z"),
    "REDO": lambda: pyautogui.hotkey("ctrl", "y"),
    "COPY": lambda: pyautogui.hotkey("ctrl", "c"),
    "PASTE": lambda: pyautogui.hotkey("ctrl", "v"),
    "LEFT": lambda: pyautogui.press("left"),
    "RIGHT": lambda: pyautogui.press("right"),
    "UP": lambda: pyautogui.press("up"),
    "DOWN": lambda: pyautogui.press("down"),
    "ZOOMIN": lambda: pyautogui.hotkey("ctrl", "+"),
    "ZOOMOUT": lambda: pyautogui.hotkey("ctrl", "-"),
    "TOGGLE_IME": lambda: tap_vk(VK_KANJI),
    "SET_JA": lambda: tap_vk(VK_DBE_HIRAGANA),
    "IME_HIRA": lambda: tap_vk(VK_DBE_HIRAGANA),
    "IME_KATAKANA": lambda: tap_vk(VK_DBE_KATAKANA),
    "IME_HENKAN": lambda: tap_vk(VK_CONVERT),
    "SET_EN": lambda: tap_vk(VK_DBE_ALPHANUMERIC),
    "IME_EISU": lambda: tap_vk(VK_DBE_ALPHANUMERIC),
    "IME_MUHENKAN": lambda: tap_vk(VK_NONCONVERT),
    "F7": lambda: tap_vk(VK_F7),
    "NUMLOCK": lambda: tap_vk(VK_NUMLOCK),
    "CAPSLOCK": lambda: tap_vk(VK_CAPITAL),
    "ESC": lambda: tap_vk(VK_ESCAPE),
    "SHIFT_ENTER": lambda: pyautogui.hotkey("shift", "enter"),
    "CTRL_DOWN": lambda: pyautogui.keyDown("ctrl"),
    "CTRL_UP": lambda: pyautogui.keyUp("ctrl"),
    "ALT_DOWN": lambda: pyautogui.keyDown("alt"),
    "ALT_UP": lambda: pyautogui.keyUp("alt"),
    "SHIFT_DOWN": lambda: pyautogui.keyDown("shift"),
    "SHIFT_UP": lambda: pyautogui.keyUp("shift"),
}


@app.route("/ping")
def ping():
    return jsonify({
        "status": "ok",
        "enabled": is_receiver_enabled(),
        "port": get_current_port(),
    })


@app.route("/toggle_status")
def toggle_status():
    status = request.args.get("status", "on")
    set_receiver_enabled(status == "on", persist=True)
    return "OK"


@app.route("/")
def serve_web():
    web_dir = resolve_web_dir()
    if not web_dir or not os.path.isfile(os.path.join(web_dir, "index.html")):
        return Response(
            "<html><body style='font-family:sans-serif;padding:24px;'>"
            "<h2>web フォルダが見つかりません</h2>"
            "<p>Flutter Web のビルド結果（build/web の中身）を web フォルダに配置してください。</p>"
            "</body></html>",
            status=404,
            mimetype="text/html",
        )
    return send_from_directory(web_dir, "index.html", max_age=0)


@app.route("/<path:path>")
def serve_static(path):
    web_dir = resolve_web_dir()
    if not web_dir:
        return Response("Web directory not found", status=404)
    target = os.path.join(web_dir, path)
    if os.path.isfile(target):
        return send_from_directory(web_dir, path, max_age=0)
    if "." not in os.path.basename(path) and os.path.isfile(os.path.join(web_dir, "index.html")):
        return send_from_directory(web_dir, "index.html", max_age=0)
    return Response("Not Found", status=404)


@app.route("/type")
def type_text():
    if not is_receiver_enabled():
        return "PAUSED"

    text = request.args.get("text", "")
    if not text:
        return "OK"

    if text.startswith("MOUSE:"):
        try:
            parts = text.split(":")[1].split(",")
            dx = float(parts[1])
            dy = float(parts[2])
            wheel = float(parts[3]) if len(parts) >= 4 else 0.0
            if dx != 0.0 or dy != 0.0:
                fast_mouse_move(dx, dy)
            if wheel != 0.0:
                fast_mouse_wheel(wheel)
        except Exception:
            pass
        return "OK"

    if text in cmds:
        cmds[text]()
    else:
        if any(ord(c) > 127 for c in text):
            with clipboard_lock:
                pyperclip.copy(text)
                pyautogui.hotkey("ctrl", "v")
        else:
            pyautogui.write(text)

    return "OK"


_http_server = None
_server_thread = None


def _start_http_server(port: int) -> bool:
    global _http_server, _server_thread
    try:
        srv = make_server("0.0.0.0", port, app, threaded=True)
    except OSError:
        return False

    with server_lock:
        _http_server = srv

    def _run():
        try:
            srv.serve_forever()
        except Exception:
            pass

    t = threading.Thread(target=_run, daemon=True)
    _server_thread = t
    t.start()
    return True


def restart_http_server(new_port: int, old_port: int) -> bool:
    global _http_server
    with server_lock:
        old_srv = _http_server
        _http_server = None
    if old_srv is not None:
        try:
            old_srv.shutdown()
            old_srv.server_close()
        except Exception:
            pass

    if _start_http_server(new_port):
        return True

    _start_http_server(old_port)
    return False


def is_autostart_enabled():
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_READ,
        )
        winreg.QueryValueEx(key, APP_NAME)
        winreg.CloseKey(key)
        return True
    except Exception:
        return False


def _build_launch_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pythonw = sys.executable.replace("python.exe", "pythonw.exe")
    return f'"{pythonw}" "{os.path.abspath(__file__)}"'


def set_autostart(enable):
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        )
        if enable:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, _build_launch_command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except Exception:
                pass
        winreg.CloseKey(key)
    except Exception:
        pass


def build_qr_photo(data_str: str, box_size: int = 4) -> ImageTk.PhotoImage:
    qr = qrcode.QRCode(box_size=box_size, border=1)
    qr.add_data(data_str)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white")
    return ImageTk.PhotoImage(qr_img)


latest_release_url = f"https://github.com/{GITHUB_REPO}/releases/latest"
update_available_text = ""


def check_for_updates():
    global update_available_text
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    try:
        req = urllib.request.Request(
            api_url,
            headers={"User-Agent": "FlickCalcKeysReceiver-UpdateCheck"}
        )
        with urllib.request.urlopen(req, timeout=5) as response:
            if response.status == 200:
                data = json.loads(response.read().decode("utf-8"))
                remote_tag = data.get("tag_name", "").strip()
                if remote_tag and remote_tag != CURRENT_VERSION:
                    update_available_text = f"🔔 新バージョン {remote_tag} があります！"
                    if root and update_lbl:
                        def _show():
                            update_lbl.config(text=update_available_text, cursor="hand2")
                        root.after(0, _show)
    except Exception:
        pass


root = None
tray_icon = None
status_lbl = None
toggle_btn = None
ip_val_lbl = None
eye_btn = None
port_val_lbl = None
port_entry = None
port_msg_lbl = None
qr_label = None
qr_toggle_btn = None
update_lbl = None

main_frame = None
settings_frame = None

_current_qr_photo = None
_window_icon_photos = []
ip_visible = False
qr_mode = "wifi"  # "wifi" または "android"


def apply_window_icon(win: tk.Tk):
    global _window_icon_photos
    icon_path = resolve_icon_path()
    if icon_path:
        try:
            win.iconbitmap(default=icon_path)
        except Exception:
            pass
        try:
            base_img = Image.open(icon_path).convert("RGBA")
            sizes = [256, 128, 64, 48, 32, 24, 16]
            photos = []
            for sz in sizes:
                resized = base_img.resize((sz, sz), Image.Resampling.LANCZOS)
                photos.append(ImageTk.PhotoImage(resized, master=win))
            _window_icon_photos = photos
            win.iconphoto(True, *photos)
        except Exception:
            pass
    elif getattr(sys, "frozen", False):
        try:
            win.iconbitmap(default=sys.executable)
        except Exception:
            pass


def refresh_ui():
    if not root:
        return
    enabled = is_receiver_enabled()
    port = get_current_port()
    show_qr = is_qr_visible()
    local_ip = get_local_ip()

    def _update():
        global _current_qr_photo
        if status_lbl:
            status_lbl.config(
                text="受信中（待機中）" if enabled else "受信停止中",
                fg="#00FF88" if enabled else "#FF8A80",
            )
        if toggle_btn:
            toggle_btn.config(
                text="機能: ON" if enabled else "機能: OFF",
                bg="#1E4D3B" if enabled else "#4A2828",
            )
        if ip_val_lbl:
            ip_val_lbl.config(
                text=f"IP: {local_ip}" if ip_visible else "IP: 非表示 (●●●●)"
            )
        if eye_btn:
            eye_btn.config(text="非表示" if ip_visible else "👁")
        if port_val_lbl:
            port_val_lbl.config(text=f"ポート: {port}")

        if qr_label:
            if show_qr:
                if qr_mode == "android":
                    _current_qr_photo = build_qr_photo(ANDROID_APP_URL, box_size=4)
                else:
                    _current_qr_photo = build_qr_photo(f"http://{local_ip}:{port}", box_size=4)
                qr_label.config(
                    image=_current_qr_photo,
                    text="",
                    width=0,
                    height=0,
                )
                qr_label.image = _current_qr_photo
            else:
                qr_label.config(
                    image="",
                    text="QRコード非表示",
                    fg="#888888",
                    font=("Meiryo", 9),
                    width=18,
                    height=3,
                )
                qr_label.image = None

        if qr_toggle_btn:
            qr_toggle_btn.config(text="QRを隠す" if show_qr else "QRを表示")

    try:
        root.after(0, _update)
    except Exception:
        pass


def toggle_receiver_state():
    set_receiver_enabled(not is_receiver_enabled(), persist=True)


def toggle_qr_visibility():
    set_qr_visible(not is_qr_visible(), persist=True)
    refresh_ui()


def apply_port_change():
    if not port_entry:
        return
    raw = port_entry.get().strip()
    try:
        p = int(raw)
        if not (1024 <= p <= 65535):
            raise ValueError()
    except ValueError:
        if port_msg_lbl:
            port_msg_lbl.config(text="1024〜65535の番号を入力", fg="#FF8A80")
        return

    old_port = get_current_port()
    if p == old_port:
        refresh_ui()
        if port_msg_lbl:
            port_msg_lbl.config(text=f"ポート {p} で待機中", fg="#00FF88")
        return

    if restart_http_server(p, old_port):
        set_current_port(p, persist=True)
        refresh_ui()
        if port_msg_lbl:
            port_msg_lbl.config(text=f"ポート {p} で待機中", fg="#00FF88")
    else:
        refresh_ui()
        if port_msg_lbl:
            port_msg_lbl.config(text=f"ポート {p} は使用中です（{old_port}を維持）", fg="#FF8A80")


def hide_to_tray():
    set_last_closed_to_tray(True, persist=True)
    if root:
        root.after(0, root.withdraw)


def show_window():
    set_last_closed_to_tray(False, persist=True)
    refresh_ui()
    if root:
        try:
            root.after(0, root.deiconify)
            root.after(0, root.lift)
        except Exception:
            pass


def exit_app():
    set_last_closed_to_tray(False, persist=True)
    save_state()
    global tray_icon, root, _http_server
    with server_lock:
        srv = _http_server
        _http_server = None
    if srv is not None:
        try:
            srv.shutdown()
        except Exception:
            pass
    if tray_icon:
        try:
            tray_icon.stop()
        except Exception:
            pass
    if root:
        try:
            root.destroy()
        except Exception:
            pass
    os._exit(0)


# --- 画面切り替え（メイン ⇄ 設定 ⇄ Android版QR） ---
def show_main_screen():
    global qr_mode
    qr_mode = "wifi"
    if settings_frame:
        settings_frame.pack_forget()
    if main_frame:
        main_frame.pack(fill=tk.BOTH, expand=True)
    refresh_ui()


def show_settings_screen():
    if main_frame:
        main_frame.pack_forget()
    if settings_frame:
        settings_frame.pack(fill=tk.BOTH, expand=True)


def switch_to_android_qr():
    global qr_mode
    qr_mode = "android"
    set_qr_visible(True, persist=False)
    refresh_ui()
    if status_lbl:
        status_lbl.config(text="Android版 Google Play", fg="#00E5FF")
    if qr_toggle_btn:
        qr_toggle_btn.config(
            text="閉じる",
            command=switch_to_wifi_qr,
            bg="#3A2828",
            fg="#FF8A80",
        )
    if qr_close_x_btn:
        qr_close_x_btn.pack(side=tk.RIGHT, padx=(0, 12))


def switch_to_wifi_qr():
    global qr_mode
    qr_mode = "wifi"
    refresh_ui()
    if qr_toggle_btn:
        qr_toggle_btn.config(
            text="QRを隠す" if is_qr_visible() else "QRを表示",
            command=toggle_qr_visibility,
            bg="#2E3238",
            fg="#FFFFFF",
        )
    if qr_close_x_btn:
        qr_close_x_btn.pack_forget()


btn_qr_switch = None
store_link_lbl = None


def create_gui():
    global root, status_lbl, toggle_btn, ip_val_lbl, eye_btn
    global port_val_lbl, port_entry, port_msg_lbl, qr_label, qr_toggle_btn, ip_visible
    global update_lbl, main_frame, settings_frame, btn_qr_switch, qr_close_x_btn

    root = tk.Tk()
    root.title("ふりかけ PCレシーバー")
    apply_window_icon(root)

    # ★ 前回のサイズと位置（4Kモニター上の座標含む）を復元！
    saved_geom = initial_state.get("window_geometry", "340x515")
    try:
        root.geometry(saved_geom)
    except Exception:
        root.geometry("340x515")
    root.minsize(310, 480)
    root.configure(bg="#1E1E1E")
    root.resizable(True, True)

    root.protocol("WM_DELETE_WINDOW", exit_app)

    # ==============================================================
    # 【画面1：メインフレーム】
    # ==============================================================
    main_frame = tk.Frame(root, bg="#1E1E1E")
    main_frame.pack(fill=tk.BOTH, expand=True)

    # ヘッダー（タイトル ＋ ⚙️ 設定）
    header_frame = tk.Frame(main_frame, bg="#1E1E1E")
    header_frame.pack(fill=tk.X, padx=14, pady=(8, 2))

    title_lbl = tk.Label(
        header_frame,
        text="ふりかけ PCレシーバー",
        font=("Meiryo", 12, "bold"),
        fg="#00E5FF",
        bg="#1E1E1E",
    )
    title_lbl.pack(side=tk.LEFT)

    btn_settings = tk.Button(
        header_frame,
        text="⚙️ 設定",
        command=show_settings_screen,
        bg="#2B2B2B",
        fg="#CCCCCC",
        activebackground="#3A3A3A",
        activeforeground="#FFFFFF",
        relief=tk.FLAT,
        font=("Meiryo", 8),
        padx=8,
        pady=2,
    )
    btn_settings.pack(side=tk.RIGHT)

    # Android QR表示ボタン
    btn_qr_switch = tk.Button(
        main_frame,
        text="📱 Android版アプリ用QRを表示",
        command=switch_to_android_qr,
        bg="#262A30",
        fg="#00E5FF",
        activebackground="#343A42",
        activeforeground="#00E5FF",
        relief=tk.FLAT,
        font=("Meiryo", 8),
        padx=10,
        pady=2,
    )
    btn_qr_switch.pack(pady=(2, 2))

    # GitHub更新通知ラベル
    update_lbl = tk.Label(
        main_frame,
        text="",
        font=("Meiryo", 8, "bold underline"),
        fg="#FFB74D",
        bg="#1E1E1E",
    )
    update_lbl.pack(pady=(0, 0))
    update_lbl.bind("<Button-1>", lambda _e: webbrowser.open(latest_release_url))

    # 受信状態 ＋ 右側の赤い「✕ 閉じる」ボタン行
    status_row = tk.Frame(main_frame, bg="#1E1E1E")
    status_row.pack(fill=tk.X, pady=(1, 2))

    status_lbl = tk.Label(
        status_row,
        text="",
        font=("Meiryo", 9, "bold"),
        fg="#00FF88",
        bg="#1E1E1E",
    )
    status_lbl.pack(side=tk.LEFT, expand=True, padx=(20, 0))

    # ★ Android用QR表示時だけ出現する赤い「✕」ボタン
    qr_close_x_btn = tk.Button(
        status_row,
        text="✕",
        command=switch_to_wifi_qr,
        bg="#3A2020",
        fg="#FF5252",
        activebackground="#502828",
        activeforeground="#FFFFFF",
        relief=tk.FLAT,
        font=("Meiryo", 8, "bold"),
        width=3,
        pady=1,
    )
    # （普段は pack せず、switch_to_android_qr で出現）

    # QRコード枠
    qr_label = tk.Label(main_frame, bg="#262626")
    qr_label.pack(pady=(0, 2))

    qr_toggle_btn = tk.Button(
        main_frame,
        text="",
        command=toggle_qr_visibility,
        bg="#2E3238",
        fg="#FFFFFF",
        activebackground="#404650",
        activeforeground="#FFFFFF",
        relief=tk.FLAT,
        font=("Meiryo", 8),
        padx=10,
        pady=1,
    )
    qr_toggle_btn.pack(pady=(0, 2))

    # IPアドレス行
    ip_row = tk.Frame(main_frame, bg="#1E1E1E")
    ip_row.pack(pady=(0, 1))

    ip_val_lbl = tk.Label(
        ip_row,
        text="",
        font=("Meiryo", 9, "bold"),
        fg="#CCCCCC",
        bg="#1E1E1E",
    )
    ip_val_lbl.pack(side=tk.LEFT, padx=(0, 6))

    def toggle_ip_visibility():
        global ip_visible
        ip_visible = not ip_visible
        refresh_ui()

    eye_btn = tk.Button(
        ip_row,
        text="👁",
        command=toggle_ip_visibility,
        bg="#2E3238",
        fg="#FFFFFF",
        activebackground="#404650",
        activeforeground="#FFFFFF",
        relief=tk.FLAT,
        font=("Meiryo", 8),
        padx=6,
        pady=1,
    )
    eye_btn.pack(side=tk.LEFT)

    # ポート番号行
    port_row = tk.Frame(main_frame, bg="#1E1E1E")
    port_row.pack(pady=(1, 1))

    port_val_lbl = tk.Label(
        port_row,
        text="",
        font=("Meiryo", 8),
        fg="#9AA0A6",
        bg="#1E1E1E",
    )
    port_val_lbl.pack(side=tk.LEFT, padx=(0, 4))

    port_entry = tk.Entry(
        port_row,
        width=6,
        font=("Meiryo", 8),
        bg="#2B2B2B",
        fg="#FFFFFF",
        insertbackground="#FFFFFF",
        relief=tk.FLAT,
    )
    port_entry.insert(0, str(get_current_port()))
    port_entry.bind("<Return>", lambda _e: apply_port_change())
    port_entry.pack(side=tk.LEFT, padx=(0, 4))

    port_apply_btn = tk.Button(
        port_row,
        text="変更",
        command=apply_port_change,
        bg="#2E3238",
        fg="#FFFFFF",
        activebackground="#404650",
        activeforeground="#FFFFFF",
        relief=tk.FLAT,
        font=("Meiryo", 8),
        padx=6,
        pady=1,
    )
    port_apply_btn.pack(side=tk.LEFT)

    port_msg_lbl = tk.Label(
        main_frame,
        text="",
        font=("Meiryo", 7),
        fg="#9AA0A6",
        bg="#1E1E1E",
        height=1,
    )
    port_msg_lbl.pack(pady=(0, 2))

    # ★ ゆったり押しやすい下部横並びボタン（一番下に配置！）
    bottom_btn_row = tk.Frame(main_frame, bg="#1E1E1E")
    bottom_btn_row.pack(fill=tk.X, padx=16, pady=(4, 10))

    toggle_btn = tk.Button(
        bottom_btn_row,
        text="機能: ON",
        command=toggle_receiver_state,
        fg="#FFFFFF",
        activeforeground="#FFFFFF",
        relief=tk.FLAT,
        font=("Meiryo", 9, "bold"),
        pady=6,  # ゆったり押しやすい高さ
    )
    toggle_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

    btn_tray = tk.Button(
        bottom_btn_row,
        text="トレイに格納",
        command=hide_to_tray,
        bg="#2B4C59",
        fg="#FFFFFF",
        activebackground="#386374",
        activeforeground="#FFFFFF",
        relief=tk.FLAT,
        font=("Meiryo", 9, "bold"),
        pady=6,  # ゆったり押しやすい高さ
    )
    btn_tray.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(5, 0))

    # ==============================================================
    # 【画面2：設定＆ヘルプフレーム】（同じウィンドウ枠内でサッと切り替え）
    # ==============================================================
    settings_frame = tk.Frame(root, bg="#1E1E1E")

    # 設定ヘッダー（タイトル ＋ 戻るボタン）
    st_header = tk.Frame(settings_frame, bg="#1E1E1E")
    st_header.pack(fill=tk.X, padx=14, pady=(10, 8))

    tk.Label(
        st_header,
        text="⚙️ 設定・ヘルプ",
        font=("Meiryo", 12, "bold"),
        fg="#00E5FF",
        bg="#1E1E1E",
    ).pack(side=tk.LEFT)

    tk.Button(
        st_header,
        text="← 戻る",
        command=show_main_screen,
        bg="#2E3238",
        fg="#FFFFFF",
        activebackground="#404650",
        activeforeground="#FFFFFF",
        relief=tk.FLAT,
        font=("Meiryo", 8, "bold"),
        padx=10,
        pady=2,
    ).pack(side=tk.RIGHT)

    # 自動起動チェックボックス
    autostart_var = tk.BooleanVar(value=is_autostart_enabled())

    def on_autostart_change():
        set_autostart(autostart_var.get())

    chk_auto = tk.Checkbutton(
        settings_frame,
        text="Windows起動時に自動起動する",
        variable=autostart_var,
        command=on_autostart_change,
        bg="#1E1E1E",
        fg="#FFFFFF",
        selectcolor="#2E2E2E",
        activebackground="#1E1E1E",
        activeforeground="#FFFFFF",
        font=("Meiryo", 9),
        anchor="w",
    )
    chk_auto.pack(fill=tk.X, padx=16, pady=(4, 2))

    # トレイに直接隠すチェックボックス
    hide_startup_var = tk.BooleanVar(value=hide_on_startup)

    def on_hide_startup_change():
        set_hide_on_startup(hide_startup_var.get(), persist=True)

    chk_hide = tk.Checkbutton(
        settings_frame,
        text="起動時はトレイに直接隠す",
        variable=hide_startup_var,
        command=on_hide_startup_change,
        bg="#1E1E1E",
        fg="#CCCCCC",
        selectcolor="#2E2E2E",
        activebackground="#1E1E1E",
        activeforeground="#CCCCCC",
        font=("Meiryo", 9),
        anchor="w",
    )
    chk_hide.pack(fill=tk.X, padx=16, pady=(2, 10))

    # 区切り線
    tk.Frame(settings_frame, height=1, bg="#333333").pack(fill=tk.X, padx=14, pady=4)

    # 簡易ヘルプ・使い方表示
    tk.Label(
        settings_frame,
        text="【使い方・ヒント】",
        font=("Meiryo", 9, "bold"),
        fg="#00FF88",
        bg="#1E1E1E",
        anchor="w",
    ).pack(fill=tk.X, padx=16, pady=(6, 2))

    help_text = (
        "1. PCとスマホを同一のWi-Fiネットワークに接続します。\n"
        "2. スマホの標準カメラでメイン画面のQRコードを\n"
        "   読み取ると、ブラウザで操作画面が開きます。\n"
        "3. iPhoneはSafariの『ホーム画面に追加』を行うと\n"
        "   全画面表示で利用できます。\n"
        "4. 右上の『×』を押すとアプリは終了します。\n"
        "   常駐させる場合は『トレイに格納』を押してください。"
    )
    tk.Label(
        settings_frame,
        text=help_text,
        font=("Meiryo", 8),
        fg="#AAAAAA",
        bg="#1E1E1E",
        justify=tk.LEFT,
        anchor="w",
    ).pack(fill=tk.X, padx=16, pady=(0, 10))

    # GitHub Releases リンクボタン
    tk.Button(
        settings_frame,
        text="🌐 GitHub 配布ページを開く",
        command=lambda: webbrowser.open(latest_release_url),
        bg="#262A30",
        fg="#00E5FF",
        activebackground="#343A42",
        activeforeground="#00E5FF",
        relief=tk.FLAT,
        font=("Meiryo", 8),
        pady=3,
    ).pack(fill=tk.X, padx=16, pady=(4, 0))

    # Google Play ストアリンク（ヘルプ枠の下にスッキリ配置）
    tk.Button(
        settings_frame,
        text="📱 Google Play ストアページを開く",
        command=lambda: webbrowser.open(ANDROID_APP_URL),
        bg="#1C2E24",
        fg="#00FF88",
        activebackground="#263E31",
        activeforeground="#00FF88",
        relief=tk.FLAT,
        font=("Meiryo", 8),
        pady=3,
    ).pack(fill=tk.X, padx=16, pady=(2, 4))

    refresh_ui()

    if hide_on_startup:
        set_last_closed_to_tray(True, persist=True)
        root.withdraw()

    # 起動時に裏スレッドでGitHubの更新を自動チェック
    threading.Thread(target=check_for_updates, daemon=True).start()

    root.mainloop()


def run_tray():
    global tray_icon

    icon_path = resolve_icon_path()

    try:
        if not icon_path:
            raise FileNotFoundError(ICON_FILENAME)
        icon_img = Image.open(icon_path).convert("RGBA")
        icon_img = icon_img.resize((64, 64), Image.Resampling.LANCZOS)
    except Exception:
        icon_img = Image.new("RGBA", (64, 64), color=(30, 30, 30, 255))
        d = ImageDraw.Draw(icon_img)
        d.rounded_rectangle([8, 8, 56, 56], radius=14, fill=(0, 229, 255, 255))
        d.text((20, 16), "F", fill=(0, 0, 0, 255))

    def on_tray_toggle(icon, menu_item):
        set_receiver_enabled(not is_receiver_enabled(), persist=True)

    menu = pystray.Menu(
        item("受信機能を有効にする", on_tray_toggle, checked=lambda menu_item: is_receiver_enabled()),
        item("画面を表示", lambda icon, menu_item: show_window(), default=True),
        pystray.Menu.SEPARATOR,
        item("完全終了", lambda icon, menu_item: exit_app()),
    )

    tray_icon = pystray.Icon("furikake", icon_img, "ふりかけ", menu)
    tray_icon.run()


if __name__ == "__main__":
    _start_http_server(get_current_port())

    t2 = threading.Thread(target=run_tray, daemon=True)
    t2.start()

    create_gui()