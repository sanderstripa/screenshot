"""Exercise the compiled native installer on an isolated Windows desktop."""
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess
import time
import winreg

from PIL import ImageGrab

u = c.WinDLL("user32", use_last_error=True)
u.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
u.FindWindowW.restype = w.HWND
u.FindWindowExW.argtypes = [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR]
u.FindWindowExW.restype = w.HWND
u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
u.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
u.SendMessageW.restype = w.LPARAM
u.GetDpiForWindow.argtypes = [w.HWND]
u.GetDpiForWindow.restype = w.UINT
u.ClientToScreen.argtypes = [w.HWND, c.POINTER(w.POINT)]
u.GetClientRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
u.SetForegroundWindow.argtypes = [w.HWND]
u.IsWindowVisible.argtypes = [w.HWND]
u.IsWindowVisible.restype = w.BOOL
u.ShowWindow.argtypes = [w.HWND, c.c_int]
u.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]
u.SetWindowPos.restype = w.BOOL
u.BringWindowToTop.argtypes = [w.HWND]
u.UpdateWindow.argtypes = [w.HWND]
u.SetProcessDpiAwarenessContext(c.c_void_p(-4))
dwm = c.WinDLL("dwmapi")
gdi = c.WinDLL("gdi32")
dwm.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, c.c_void_p, w.DWORD]
dwm.DwmGetWindowAttribute.restype = c.c_long
u.GetWindowRgn.argtypes = [w.HWND, w.HANDLE]
gdi.CreateRectRgn.argtypes = [c.c_int, c.c_int, c.c_int, c.c_int]
gdi.CreateRectRgn.restype = w.HANDLE
gdi.PtInRegion.argtypes = [w.HANDLE, c.c_int, c.c_int]
gdi.DeleteObject.argtypes = [w.HANDLE]

setup = Path("Screenshot-2.0.8-Release-x64.exe").resolve()
payload = Path("rust/setup/payload/Screenshot.exe")
target = Path(os.environ["RUNNER_TEMP"]) / "Screenshot Native Setup"
review = Path("installer-review")
review.mkdir(exist_ok=True)
preferences = r"Software\SanderStripa\Screenshot"
theme_key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
theme_value = "AppsUseLightTheme"
if os.environ.get("GITHUB_ACTIONS") != "true":
    raise RuntimeError("Installer lifecycle checks require an isolated GitHub Windows runner")

def shell_folder(name):
    return Path(subprocess.check_output(
        ["powershell", "-NoProfile", "-Command", f"[Environment]::GetFolderPath('{name}')"],
        text=True).strip())
desktop_link = shell_folder("Desktop") / "Screenshot.lnk"
menu_link = shell_folder("Programs") / "Screenshot" / "Screenshot.lnk"

def windows_theme(dark):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, theme_key, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, theme_value, 0, winreg.REG_DWORD, int(not dark))



def until(check, description, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.1)
    raise RuntimeError(description)


def window():
    def visible():
        hwnd = u.FindWindowW("ScreenshotNativeSetup", None)
        return hwnd if hwnd and u.IsWindowVisible(hwnd) else None
    return until(visible, "Native setup did not open")


def click(hwnd, x, y):
    scale = u.GetDpiForWindow(hwnd) / 96
    pt = round(x * scale) | (round(y * scale) << 16)
    u.PostMessageW(hwnd, 0x201, 1, pt)
    u.PostMessageW(hwnd, 0x202, 0, pt)
    time.sleep(0.35)


def key(hwnd, vk, up=False):
    u.PostMessageW(hwnd, 0x101 if up else 0x100, vk, 0)
    time.sleep(0.2)


def expose(hwnd):
    # The hosted runner's console may hold the foreground lock. Set the test
    # window topmost without modifying the production installer's z-order.
    u.ShowWindow(hwnd, 9)  # SW_RESTORE
    assert u.SetWindowPos(hwnd, w.HWND(-1), 0, 0, 0, 0, 0x0043)  # SHOWWINDOW | NOMOVE | NOSIZE
    u.BringWindowToTop(hwnd)
    u.SetForegroundWindow(hwnd)
    u.UpdateWindow(hwnd)

def shot(hwnd, name, background, marker=None):
    origin, bounds = w.POINT(), w.RECT()
    expose(hwnd)
    scale = u.GetDpiForWindow(hwnd) / 96
    assert u.GetClientRect(hwnd, c.byref(bounds))
    assert (bounds.right, bounds.bottom) == (round(840 * scale), round(540 * scale))
    # Windows 11 uses DWM corners; older Windows uses an actual rounded region.
    corner = c.c_int()
    result = dwm.DwmGetWindowAttribute(hwnd, 33, c.byref(corner), c.sizeof(corner))
    if result < 0 or corner.value != 2:
        region = gdi.CreateRectRgn(0, 0, 0, 0)
        try:
            assert region and u.GetWindowRgn(hwnd, region) != 0, "Rounded native region missing"
            assert not gdi.PtInRegion(region, 0, 0), "Window corner is square"
            assert gdi.PtInRegion(region, bounds.right // 2, 0), "Window top edge is clipped"
        finally:
            if region:
                gdi.DeleteObject(region)
    end = time.monotonic() + 30
    while True:
        assert u.ClientToScreen(hwnd, c.byref(origin))
        image = ImageGrab.grab(bbox=(origin.x, origin.y, origin.x + bounds.right, origin.y + bounds.bottom)).convert("RGB")
        observed = image.getpixel((round(12 * scale), round(120 * scale)))
        ready = observed == background
        if marker is not None:
            x, y, expected = marker
            ready = ready and image.getpixel((round(x * scale), round(y * scale))) == expected
        if ready or time.monotonic() >= end:
            image.save(review / f"{name}.png")
            assert ready, f"Installer capture {name} did not show expected theme/stage; background {observed} vs {background}, marker {marker}"
            return image
        time.sleep(0.25)
        expose(hwnd)


def setting(name):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, preferences) as key:
        return winreg.QueryValueEx(key, name)[0]


def install(clean):
    dark = clean
    windows_theme(dark)
    bg = (8, 9, 11) if dark else (253, 250, 250)
    theme = "dark" if dark else "light"
    with open(review / "install-log.txt", "ab", buffering=0) as log, subprocess.Popen([str(setup)], stderr=log) as process:
        hwnd = None
        try:
            hwnd = window()
            shot(hwnd, f"{theme}-language-ru", bg)
            edit = u.FindWindowExW(hwnd, None, "Edit", None)
            assert edit and not u.IsWindowVisible(edit), "Path must not be visible on the language step"

            # Real custom popup, Escape, click-outside, keyboard navigation and mouse selection.
            click(hwnd, 150, 290)
            shot(hwnd, f"{theme}-language-open-ru", bg)
            key(hwnd, 27)
            assert process.poll() is None, "Escape closed the installer instead of the list"
            click(hwnd, 150, 290)
            click(hwnd, 375, 260)
            assert process.poll() is None
            click(hwnd, 150, 290)
            if clean:
                click(hwnd, 150, 372)  # English row
            else:
                key(hwnd, 40)         # Arrow Down
                key(hwnd, 13)         # Enter
            en = shot(hwnd, f"{theme}-language-en", bg)
            click(hwnd, 150, 290)
            shot(hwnd, f"{theme}-language-open-en", bg)
            key(hwnd, 27)
            click(hwnd, 150, 351)
            until(lambda: u.IsWindowVisible(edit), "Settings did not open")
            shot(hwnd, f"{theme}-settings-en", bg)
            click(hwnd, 98, 433)      # Back
            until(lambda: not u.IsWindowVisible(edit), "Back did not return to language")
            returned = shot(hwnd, f"{theme}-language-back", bg)
            scale = u.GetDpiForWindow(hwnd) / 96
            crop = tuple(round(v * scale) for v in (55, 273, 230, 307))
            assert en.crop(crop).tobytes() == returned.crop(crop).tobytes(), "Language selection was lost on Back"

            # Inspect both language variants in both Windows themes.
            click(hwnd, 150, 290)
            key(hwnd, 36)             # Home -> Russian
            key(hwnd, 13)
            shot(hwnd, f"{theme}-language-return-ru", bg)
            click(hwnd, 150, 351)
            until(lambda: u.IsWindowVisible(edit), "Russian settings did not open")
            shot(hwnd, f"{theme}-settings-ru", bg)
            if clean:
                click(hwnd, 98, 433)
                click(hwnd, 150, 290)
                click(hwnd, 150, 372)
                click(hwnd, 150, 351)
                until(lambda: u.IsWindowVisible(edit), "English settings did not reopen")
                # Validate actual installation errors without discarding settings.
                invalid = c.create_unicode_buffer("relative-path")
                assert u.SendMessageW(edit, 0x000C, 0, c.addressof(invalid))
                click(hwnd, 665, 433)
                until(lambda: u.IsWindowVisible(edit), "Installation error did not return to settings")
                shot(hwnd, "invalid-path-error", bg)
                assert not (target / "Screenshot.exe").exists()
            else:
                # The settings switches must actually control the created shortcuts.
                click(hwnd, 64, 230)
                click(hwnd, 64, 268)

            text = c.create_unicode_buffer(str(target))
            assert u.SendMessageW(edit, 0x000C, 0, c.addressof(text))
            if clean:
                click(hwnd, 90, 398)  # Retry installation, not Browse
            else:
                click(hwnd, 665, 433)
            until(lambda: (target / "Uninstall.exe").exists(), "No installed uninstaller")
            until(lambda: (target / "Screenshot.exe").read_bytes() == payload.read_bytes(), "Installed payload differs")
            until(lambda: not u.IsWindowVisible(edit), "Setup did not leave settings")
            button = (227, 228, 223) if dark else (6, 113, 255)
            shot(hwnd, f"{theme}-hotkey", bg, marker=(65, 310, button))
            assert desktop_link.exists() == clean and menu_link.exists() == clean, "Shortcut choices were not applied"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Screenshot") as k:
                assert winreg.QueryValueEx(k, "DisplayVersion")[0] == "2.0.8"
                assert Path(winreg.QueryValueEx(k, "InstallLocation")[0]) == target
            if clean:
                (target / "user-owned-sentinel.txt").write_text("preserve")
            else:
                assert (target / "user-owned-sentinel.txt").read_text() == "preserve"
            click(hwnd, 150, 230)
            key(hwnd, 44, up=True)
            click(hwnd, 150, 311)
            shot(hwnd, f"{theme}-print-screen-confirmation", bg)
            click(hwnd, 85, 268)
            click(hwnd, 150, 230)
            key(hwnd, 134)
            click(hwnd, 150, 311)
            until(lambda: setting("HotkeyVK") == 134, "F23 was not saved")
            finish = shot(hwnd, f"{theme}-finish", bg, marker=(403, 163, (46, 175, 104)))
            assert finish.getpixel((round(403 * scale), round(163 * scale))) == (46, 175, 104), "Success check is missing"
            if not clean:
                # Reinstallation must preserve original language/theme and allow closing without launch.
                # F23 succeeded, so the launch toggle is on the standard completion position.
                click(hwnd, 345, 330)
            click(hwnd, 420, 388)
            if clean:
                until(lambda: u.FindWindowW("ScreenshotSettings", None), "App was not launched")
            assert process.wait(timeout=10) == 0
            if not clean:
                assert not u.FindWindowW("ScreenshotSettings", None), "App was launched despite disabled toggle"
            assert setting("ThemeMode") == 2
            assert setting("LanguageEN") == 1
        except Exception:
            print((review / "install-log.txt").read_text(errors="replace"), flush=True)
            if hwnd and process.poll() is None:
                try:
                    shot(hwnd, "install-failure", bg)
                except Exception:
                    pass
            raise
        finally:
            if process.poll() is None:
                process.kill()


with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, theme_key, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as k:
    try:
        old_theme = winreg.QueryValueEx(k, theme_value)
    except FileNotFoundError:
        old_theme = None
try:
    install(True)
    install(False)
    uninstaller = target / "Uninstall.exe"
    with subprocess.Popen([str(uninstaller), "--uninstall"]) as process:
        try:
            hwnd = window()
            click(hwnd, 140, 345)
            until(lambda: not (target / "Screenshot.exe").exists(), "Application was not removed")
            time.sleep(1)
            shot(hwnd, "removed", (253, 250, 250))
            click(hwnd, 420, 341)
            assert process.wait(timeout=10) == 0
            until(lambda: not uninstaller.exists(), "Uninstaller did not clean up after exit")
        finally:
            if process.poll() is None:
                process.kill()

    assert (target / "user-owned-sentinel.txt").read_text() == "preserve"
    assert not desktop_link.exists() and not menu_link.exists()
finally:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, theme_key, 0, winreg.KEY_SET_VALUE) as k:
        if old_theme is None:
            winreg.DeleteValue(k, theme_value)
        else:
            winreg.SetValueEx(k, theme_value, 0, old_theme[1], old_theme[0])

assert not list(setup.parent.glob(setup.name + ".WebView2"))
assert not list(target.glob("*.WebView2"))
print("PASS native language popup, automatic Windows themes, settings/back, path-error retry, install, update, user data and preferences, shortcuts, Print Screen consent, F23, launch toggle and uninstall")
