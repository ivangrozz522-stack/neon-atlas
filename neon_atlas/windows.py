import ctypes
import io
import sys
import time
from ctypes import wintypes

from .session import AtlasError, Control, visible_text

if sys.platform != "win32":
    raise AtlasError("The desktop backend requires Windows.")

USER32 = ctypes.windll.user32
try:
    USER32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except AttributeError:
    USER32.SetProcessDPIAware()

from pywinauto import Desktop, mouse
from pywinauto.uia_defines import NoPatternInterfaceError
from comtypes import COMError
from PIL import Image, ImageGrab
from pywintypes import error as Win32Error
import win32gui
import win32process


USER32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
USER32.GetAncestor.restype = wintypes.HWND
USER32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
USER32.MessageBoxW.restype = ctypes.c_int
USER32.SetForegroundWindow.argtypes = [wintypes.HWND]
USER32.SetForegroundWindow.restype = wintypes.BOOL
DISPLAY_ERRORS = (COMError, Win32Error, OSError, RuntimeError)
MAX_CONTROLS = 100


def available_windows():
    windows = []

    def collect(handle, _):
        if win32gui.IsWindowVisible(handle) and not win32gui.IsIconic(handle):
            title = visible_text(win32gui.GetWindowText(handle)).strip()
            if title:
                windows.append((handle, title))
        return True

    win32gui.EnumWindows(collect, None)
    return windows


def confirm(title, description):
    flags = 0x00000004 | 0x00000020 | 0x00000100 | 0x00010000 | 0x00040000
    requested_at = time.monotonic()
    result = USER32.MessageBoxW(
        None, f"Window: {title}\n\n{description}\n\nAllow this action?", "Neon Atlas", flags,
    )
    return result == 6 and time.monotonic() - requested_at < 45


def contains(bounds, x, y):
    left, top, right, bottom = bounds
    return left <= x < right and top <= y < bottom


def client_bounds(handle):
    left, top, right, bottom = win32gui.GetClientRect(handle)
    origin = win32gui.ClientToScreen(handle, (left, top))
    corner = win32gui.ClientToScreen(handle, (right, bottom))
    return (*origin, *corner)


class WindowsDesktop:
    def __init__(self, handle):
        self.handle = handle
        if handle not in dict(available_windows()):
            raise AtlasError("Choose a visible top-level window from 'windows'.")
        self.process = win32process.GetWindowThreadProcessId(handle)
        self.desktop = Desktop(backend="uia")

    def window_state(self):
        if (
            not win32gui.IsWindow(self.handle) or not win32gui.IsWindowVisible(self.handle)
            or win32gui.IsIconic(self.handle)
            or win32process.GetWindowThreadProcessId(self.handle) != self.process
        ):
            raise AtlasError("The selected window was closed, hidden, or minimized.")
        return visible_text(win32gui.GetWindowText(self.handle)), win32gui.GetWindowRect(self.handle)

    def controls(self):
        root = self.desktop.window(handle=self.handle).wrapper_object()
        queue = [(root, 0)]
        inspected = 0
        for item, depth in queue:
            if inspected >= 350:
                return
            inspected += 1
            try:
                if depth < 8:
                    remaining = 350 - len(queue)
                    if remaining > 0:
                        queue.extend((child, depth + 1) for child in item.children()[:remaining])
                if depth == 0:
                    continue
                info = item.element_info
                element = info.element
                if element.CurrentIsPassword or element.CurrentIsOffscreen:
                    continue
                identity = tuple(element.GetRuntimeId())
                if not identity:
                    continue
                name = visible_text(info.name or "")
                role = visible_text(info.control_type or "Control")
                rect = item.rectangle()
                bounds = (rect.left, rect.top, rect.right, rect.bottom)
                enabled = bool(element.CurrentIsEnabled)
                clickable = enabled and role in {
                    "Button", "CheckBox", "ComboBox", "DataItem", "Edit", "Hyperlink",
                    "ListItem", "MenuItem", "RadioButton", "TabItem", "TreeItem",
                }
                editable = False
                value = None
                if enabled and role == "Edit":
                    try:
                        editable = not item.iface_value.CurrentIsReadOnly
                        value = visible_text(item.iface_value.CurrentValue or "")
                    except NoPatternInterfaceError:
                        pass
                if name or clickable or editable:
                    yield Control(identity, name, role, bounds, clickable, editable, value), item
            except DISPLAY_ERRORS:
                # Apps can replace controls while UI Automation is walking the tree.
                continue

    def observe(self):
        try:
            title, bounds = self.window_state()
            controls = []
            for control, _ in self.controls():
                controls.append(control)
                if len(controls) >= MAX_CONTROLS:
                    break
            if (title, bounds) != self.window_state():
                raise AtlasError("The selected window changed during observation.")
            return title, bounds, controls
        except DISPLAY_ERRORS as error:
            raise AtlasError("Windows could not read the selected window.") from error

    def screenshot(self, bounds):
        try:
            area = client_bounds(self.handle)
            left, top, right, bottom = area
            expected = (right - left, bottom - top)
            if min(expected) <= 0 or expected[0] * expected[1] > 4_000_000:
                raise AtlasError("Resize the window before taking an image.")
            with ImageGrab.grab(window=self.handle) as image:
                if (image.size != expected or self.window_state()[1] != bounds
                        or client_bounds(self.handle) != area):
                    raise AtlasError("The window moved or its image does not match its bounds.")
                stream = io.BytesIO()
                image.save(stream, format="PNG")
                return stream.getvalue(), *expected
        except DISPLAY_ERRORS as error:
            raise AtlasError("Windows could not capture this window.") from error

    def act(self, title, bounds, control, action, description, previous_png, cancelled):
        def verify_not_cancelled():
            if cancelled is not None and cancelled.is_set():
                raise AtlasError("The client cancelled the action.")

        try:
            verify_not_cancelled()
            if self.window_state() != (title, bounds):
                raise AtlasError("The window changed. Take a new snapshot.")
            if not confirm(title, description):
                raise AtlasError("The user declined the action or the confirmation expired.")
            verify_not_cancelled()
            if self.window_state() != (title, bounds):
                raise AtlasError("The window changed while awaiting confirmation.")
            if win32gui.GetForegroundWindow() != self.handle:
                USER32.SetForegroundWindow(self.handle)
            if win32gui.GetForegroundWindow() != self.handle:
                raise AtlasError("Bring the selected window to the foreground and try again.")

            area = client_bounds(self.handle)
            if control is not None:
                matches = [(current, item) for current, item in self.controls()
                           if current.identity == control.identity]
                if len(matches) != 1 or matches[0][0] != control:
                    raise AtlasError("The control changed. Take a new snapshot.")
                _, item = matches[0]
                if action.kind == "set_text":
                    verify_not_cancelled()
                    item.iface_value.SetValue(action.text)
                    return
                left, top, right, bottom = control.bounds
                x, y = (left + right) // 2, (top + bottom) // 2
            else:
                local_x, local_y = action.point
                current_png, width, height = self.screenshot(bounds)
                tile = (
                    max(0, local_x - 8), max(0, local_y - 8),
                    min(width, local_x + 9), min(height, local_y + 9),
                )
                with (
                    Image.open(io.BytesIO(previous_png)) as previous,
                    Image.open(io.BytesIO(current_png)) as current,
                ):
                    if previous.size != current.size or previous.crop(tile).tobytes() != current.crop(tile).tobytes():
                        raise AtlasError("The pixels around the point changed. Take a new snapshot.")
                x, y = area[0] + local_x, area[1] + local_y

            hit = win32gui.WindowFromPoint((x, y))
            if (
                win32gui.GetForegroundWindow() != self.handle
                or self.window_state() != (title, bounds)
                or client_bounds(self.handle) != area
                or not contains(area, x, y)
                or USER32.GetAncestor(hit, 2) != self.handle
            ):
                raise AtlasError("The point is outside the visible client area of the selected window.")
            verify_not_cancelled()
            mouse.click(coords=(x, y))
        except (NoPatternInterfaceError, *DISPLAY_ERRORS) as error:
            raise AtlasError("Windows could not complete the action.") from error
