"""Module ``window`` — a real desktop window (``include window``).

A MutyX program that wants a GUI gets an operating-system window, not a
console: ``window.open`` creates it, the drawing calls paint into it and
``window.present`` shows the frame.  Managed mode uses Tk (``tkinter``); native
mode uses a Win32 window drawn with GDI.  Both expose the same calls, the same
pixel geometry and the same colours, and neither touches the terminal.

    window.open("MY TOOL", 640, 400)
    window.fill(0, 0, 640, 400, 0x1C1C1E)
    window.text(24, 24, "HELLO", 13, 600, 0xF2F2F7)
    window.present()

Colours are numbers ``0xRRGGBB``, sizes are pixels, weights are 400 (regular)
or 600 (semibold).  Text is measured with the same font in both modes (Segoe UI
through GDI), so a layout computed from ``window.text_width`` is identical
whether the program runs managed or native.

Frames are drawn at the display's device resolution in both modes: the
process declares DPI awareness and every coordinate is multiplied by the
display scale, so a 150% display shows the same layout in more pixels
rather than a stretched 100% window, which is what looks blocky.

Events
------
``window.event`` returns one event name or ``""``: ``"click"``, ``"backspace"``,
``"enter"``, ``"escape"``, ``"tab"``, ``"space"``, ``"left"``/``"right"``/
``"up"``/``"down"``, ``"delete"``, a letter or a digit.  ``window.mouse_x`` and
``window.mouse_y`` are the pointer position, ``window.closed`` is true once the
window manager asked to close the window. Mouse-wheel events are reported as
``"wheelup"`` or ``"wheeldown"``.

Headless
--------
With ``MUTYX_WINDOW_RECORD=1`` — or any ``MUTYX_WINDOW_KEYS`` script — no
window is created and every drawing call prints one line instead::

    FRAME 1 760x560
    fill 32 32 696 496 #1A1A1E
    text 56 96 11 600 #8E8E93 NAME

``MUTYX_WINDOW_KEYS="a,b,enter"`` feeds those events, one per ``window.event``
call, and ``MUTYX_WINDOW_MOUSE="x,y;x,y"`` steps the scripted pointer the
same way.  That is how the tests drive a GUI with no screen.  Native builds also
accept ``MUTYX_WINDOW_SNAPSHOT=frame.bmp``, which writes the frame to a bitmap.
"""

from __future__ import annotations

import os
import sys

from compiler.diagnostics import MTX_ARGUMENT_ERROR, MTX_RUNTIME_IO_ERROR
from .registry import StdlibError, builtin, on_shutdown

#: The window has a hard size limit: the back buffer is width * height * 4
#: bytes, and nothing here should be able to ask for gigabytes by accident.
MAX_SIZE = 4096

_STATE: dict = {
    "width": 0,
    "height": 0,
    "visible": False,
    "recording": False,
    "closed": False,
    "frame": 0,
    "header": False,
    "ops": [],
    "mouse": (0, 0),
    "mouse_script": [],
    "mouse_script_index": 0,
    "events": [],
    "script": [],
    "script_index": 0,
    "root": None,
    "canvas": None,
    "font_cache": {},
    "scale": 1.0,
    "frameless": False,
    "opacity": 100,
    "corner_radius": 0,
    "corner_colour": 0x101014,
    "drag": None,
    "pointer_root": None,
}


# ---------------------------------------------------------------------------
# colours and text
# ---------------------------------------------------------------------------


def _hex(colour: int) -> str:
    """``0xRRGGBB`` as ``#RRGGBB``; the runtime stores colours the same way."""
    value = int(colour) & 0xFFFFFF
    return f"#{((value >> 16) & 255):02X}{((value >> 8) & 255):02X}{value & 255:02X}"


def _font_family() -> str:
    """The UI font this system actually has.

    Segoe UI is the Windows design font; FreeBSD and Linux ship DejaVu Sans
    and macOS has Helvetica Neue, so Tk measures and draws with the family we
    name instead of substituting something of its own choosing.
    """
    if os.name == "nt" or sys.platform.startswith("win"):
        return "Segoe UI"
    if sys.platform == "darwin":
        return "Helvetica Neue"
    return "DejaVu Sans"


_DPI_DECLARED = False


def _declare_dpi_aware() -> None:
    """Draw at device resolution, the way the native runtime does.

    A DPI-unaware process is bitmap-stretched by Windows on a scaled
    display, which is what turns a 320-pixel window into a blocky one at
    150%.  Some Tk builds raise their own awareness; asking explicitly is
    the only way to be sure, and it is harmless where the call is missing.
    """
    global _DPI_DECLARED
    if _DPI_DECLARED:
        return
    _DPI_DECLARED = True
    if os.name != "nt":
        return
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32")
        try:
            user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            user32.SetProcessDpiAwarenessContext.restype = ctypes.c_int
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return  # PER_MONITOR_AWARE_V2
        except Exception:
            pass
        try:
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        except Exception:
            user32.SetProcessDPIAware()
    except Exception:  # pragma: no cover - a system without any of them
        pass


def _display_scale(root) -> float:
    """Device pixels per layout pixel, from Tk's own DPI report."""
    try:
        dpi = float(root.tk.call("tk", "scaling")) * 72.0
    except Exception:  # pragma: no cover - no display
        return 1.0
    if dpi < 48.0:
        return 1.0
    return dpi / 96.0


class _Gdi:
    """Font metrics from GDI, so managed and native measure identically.

    Tk's own ``font.measure`` rounds differently from the GDI call the native
    runtime uses, and a layout that is centred by measurement would then drift
    by a pixel between the two modes.  Both modes therefore ask GDI.
    """

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes
        self.gdi32 = ctypes.WinDLL("gdi32")

        self.gdi32.CreateCompatibleDC.restype = wintypes.HDC
        self.gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        self.gdi32.CreateFontA.restype = wintypes.HANDLE
        self.gdi32.CreateFontA.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_char_p,
        ]
        self.gdi32.SelectObject.restype = wintypes.HANDLE
        self.gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
        self.gdi32.GetTextExtentPoint32A.argtypes = [
            wintypes.HDC,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.POINTER(wintypes.SIZE),
        ]
        self.dc = self.gdi32.CreateCompatibleDC(None)
        self.fonts: dict[tuple[int, int], object] = {}

    def font(self, size: int, weight: int):
        key = (int(size), int(weight))
        font = self.fonts.get(key)
        if font is None:
            font = self.gdi32.CreateFontA(
                -int(size),
                0,
                0,
                0,
                int(weight),
                0,
                0,
                0,
                1,  # DEFAULT_CHARSET
                0,
                0,
                5,  # CLEARTYPE_QUALITY
                0,
                b"Segoe UI",
            )
            self.fonts[key] = font
        return font

    def measure(self, text: str, size: int, weight: int) -> tuple[int, int]:
        from ctypes import wintypes

        payload = text.encode("utf-8")
        previous = self.gdi32.SelectObject(self.dc, self.font(size, weight))
        extent = wintypes.SIZE()
        self.gdi32.GetTextExtentPoint32A(
            self.dc, payload, len(payload), self.ctypes.byref(extent)
        )
        self.gdi32.SelectObject(self.dc, previous)
        return int(extent.cx), int(extent.cy)


_GDI: _Gdi | None = None
_GDI_FAILED = False


def _gdi() -> _Gdi | None:
    global _GDI, _GDI_FAILED
    if _GDI is not None or _GDI_FAILED:
        return _GDI
    if os.name != "nt":
        _GDI_FAILED = True
        return None
    try:
        _GDI = _Gdi()
    except Exception:
        _GDI_FAILED = True
        _GDI = None
    return _GDI


def measure(text: str, size: int, weight: int) -> tuple[int, int]:
    """Width and height of *text* in pixels, the same numbers in both modes."""
    text = str(text)
    size = int(size)
    weight = int(weight)
    if not text:
        return 0, 0
    gdi = _gdi()
    if gdi is not None:
        try:
            return gdi.measure(text, size, weight)
        except Exception:
            pass
    # Off Windows there is no GDI: Tk's metrics are the host's answer.
    root = _STATE["root"]
    if root is not None:
        try:
            import tkinter.font as tkfont

            key = (size, weight)
            font = _STATE["font_cache"].get(key)
            if font is None:
                font = tkfont.Font(
                    root=root,
                    family=_font_family(),
                    size=-size,
                    weight="bold" if weight >= 600 else "normal",
                )
                _STATE["font_cache"][key] = font
            return int(font.measure(text)), int(font.metrics("linespace"))
        except Exception:
            pass
    # Last resort: a deterministic estimate, documented in docs/window.md.
    return (len(text) * size * 6 + 9) // 10, (size * 4 + 2) // 3


# ---------------------------------------------------------------------------
# recording (headless) and drawing
# ---------------------------------------------------------------------------


def _emit(vm, line: str) -> None:
    state = _STATE
    if not state["header"]:
        vm.write(f"FRAME {state['frame'] + 1} {state['width']}x{state['height']}\n")
        state["header"] = True
    vm.write(line + "\n")


def _record(vm, line: str) -> bool:
    """True when the call was recorded instead of drawn."""
    if _STATE["recording"]:
        _emit(vm, line)
        return True
    return False


def _push(kind: str, *values) -> None:
    canvas = _STATE["canvas"]
    if canvas is None:
        return
    _STATE["ops"].append((kind, values))


def _draw_round(canvas, x, y, w, h, r, colour: str) -> None:
    if r <= 0 or w < 2 * r or h < 2 * r:
        canvas.create_rectangle(x, y, x + w, y + h, fill=colour, outline="")
        return
    canvas.create_rectangle(x + r, y, x + w - r, y + h, fill=colour, outline="")
    canvas.create_rectangle(x, y + r, x + w, y + h - r, fill=colour, outline="")
    for left, top in (
        (x, y),
        (x + w - 2 * r, y),
        (x, y + h - 2 * r),
        (x + w - 2 * r, y + h - 2 * r),
    ):
        canvas.create_arc(
            left,
            top,
            left + 2 * r,
            top + 2 * r,
            start=90,
            extent=90,
            fill=colour,
            outline="",
            style="pieslice",
        )


def _draw_ring(canvas, x, y, w, h, r, colour: str) -> None:
    canvas.create_line(x + r, y, x + w - r, y, fill=colour)
    canvas.create_line(x + r, y + h, x + w - r, y + h, fill=colour)
    canvas.create_line(x, y + r, x, y + h - r, fill=colour)
    canvas.create_line(x + w, y + r, x + w, y + h - r, fill=colour)
    for left, top in (
        (x, y),
        (x + w - 2 * r, y),
        (x, y + h - 2 * r),
        (x + w - 2 * r, y + h - 2 * r),
    ):
        canvas.create_arc(
            left,
            top,
            left + 2 * r,
            top + 2 * r,
            start=90,
            extent=90,
            style="arc",
            outline=colour,
        )


def _render(canvas) -> None:
    canvas.delete("all")
    scale = float(_STATE["scale"]) or 1.0

    def at(value) -> int:
        # Layout pixels in, device pixels out: the same `dpi / 96` the
        # native runtime applies, so both modes fill the same screen area.
        return int(round(float(value) * scale))

    for kind, values in _STATE["ops"]:
        if kind == "fill":
            x, y, w, h, colour = values
            canvas.create_rectangle(
                at(x), at(y), at(x + w), at(y + h), fill=_hex(colour), outline=""
            )
        elif kind == "round":
            x, y, w, h, r, colour = values
            _draw_round(
                canvas,
                at(x),
                at(y),
                at(x + w) - at(x),
                at(y + h) - at(y),
                at(r),
                _hex(colour),
            )
        elif kind == "ring":
            x, y, w, h, r, colour = values
            _draw_ring(
                canvas,
                at(x),
                at(y),
                at(x + w) - at(x),
                at(y + h) - at(y),
                at(r),
                _hex(colour),
            )
        elif kind == "line":
            x1, y1, x2, y2, colour = values
            canvas.create_line(at(x1), at(y1), at(x2), at(y2), fill=_hex(colour))
        elif kind == "text":
            x, y, value, size, weight, colour = values
            canvas.create_text(
                at(x),
                at(y),
                text=value,
                anchor="nw",
                fill=_hex(colour),
                font=(
                    _font_family(),
                    -max(1, at(size)),
                    "bold" if int(weight) >= 600 else "normal",
                ),
            )
    _STATE["ops"].clear()


# ---------------------------------------------------------------------------
# the Tk window
# ---------------------------------------------------------------------------

_KEYSYMS = {
    "BackSpace": "backspace",
    "Return": "enter",
    "KP_Enter": "enter",
    "Escape": "escape",
    "space": "space",
    "Left": "left",
    "Right": "right",
    "Up": "up",
    "Down": "down",
    "Tab": "tab",
    "Delete": "delete",
}


def _key_name(event) -> str:
    keysym = str(getattr(event, "keysym", ""))
    if keysym in _KEYSYMS:
        return _KEYSYMS[keysym]
    if keysym.startswith("KP_") and len(keysym) == 4 and keysym[3].isdigit():
        return keysym[3]
    if len(keysym) == 1 and keysym.isalnum():
        return keysym.lower()
    return ""


def _mouse_script() -> list[tuple[int, int]]:
    """``MUTYX_WINDOW_MOUSE="x,y;x,y"`` as a list of layout positions.

    One step is taken per ``window.event`` call, which is one frame, so
    a headless test moves the pointer, clicks, drags and releases
    exactly as a hand would.
    """
    raw = os.environ.get("MUTYX_WINDOW_MOUSE", "")
    steps: list[tuple[int, int]] = []
    for part in raw.split(";"):
        fields = [field.strip() for field in part.split(",")]
        if len(fields) != 2:
            continue
        try:
            steps.append((int(fields[0]), int(fields[1])))
        except ValueError:
            continue
    return steps


def _advance_mouse() -> None:
    script = _STATE["mouse_script"]
    index = _STATE["mouse_script_index"]
    if index < len(script):
        _STATE["mouse"] = script[index]
        _STATE["mouse_script_index"] = index + 1


def _queue(name: str) -> None:
    if not name:
        return
    events = _STATE["events"]
    if len(events) >= 64:
        del events[0]
    events.append(name)


def _round_window(root, width: int, height: int, radius: int, scale: float) -> None:
    """Clip the toplevel to a rounded rectangle, like the native runtime.

    A borderless card whose corners are simply not painted leaves a black
    nub there on a light desktop; a window region removes the corners from
    the window, so whatever is behind shows through.
    """
    if os.name != "nt" or radius <= 0:
        return
    try:
        import ctypes

        gdi32 = ctypes.WinDLL("gdi32")
        user32 = ctypes.WinDLL("user32")
        gdi32.CreateRoundRectRgn.restype = ctypes.c_void_p
        gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
        user32.SetWindowRgn.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        try:
            handle = int(root.wm_frame(), 16)
        except Exception:  # pragma: no cover - Tk without wm_frame
            handle = int(root.winfo_id())
        device = max(1, int(round(radius * scale)))
        region = gdi32.CreateRoundRectRgn(
            0,
            0,
            int(round(width * scale)) + 1,
            int(round(height * scale)) + 1,
            device * 2,
            device * 2,
        )
        if region:
            user32.SetWindowRgn(handle, region, 1)
    except Exception:  # pragma: no cover - no shcore/user32
        pass


def _open_window(title: str, width: int, height: int) -> None:
    try:
        import tkinter as tk
    except Exception as exc:  # pragma: no cover - Tk is a standard library
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR,
            f"window.open cannot create a window: tkinter is unavailable ({exc}).",
        ) from None

    state = _STATE
    _declare_dpi_aware()
    try:
        root = tk.Tk()
    except Exception as exc:  # pragma: no cover - no display
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR,
            f"window.open cannot create a window: {exc}.",
        ) from None

    root.title(title)
    root.resizable(False, False)
    if state["frameless"]:
        # No window-manager frame: the client area is the whole window.
        root.overrideredirect(True)
    background = state["corner_colour"] if state["frameless"] else 0x101014
    root.configure(background=_hex(background))
    if state["opacity"] < 100:
        # The whole toplevel composites through the desktop.  Tk has no
        # blur, and on X11 the alpha only shows under a compositing
        # window manager, so a refusal here leaves an opaque window.
        try:
            root.attributes("-alpha", state["opacity"] / 100)
        except Exception:  # pragma: no cover - no compositor
            pass
    scale = _display_scale(root)
    state["scale"] = scale
    canvas = tk.Canvas(
        root,
        width=int(round(width * scale)),
        height=int(round(height * scale)),
        background=_hex(background),
        highlightthickness=0,
        borderwidth=0,
    )
    canvas.pack()

    def on_key(event) -> str:
        _queue(_key_name(event))
        return "break"

    def to_layout(value) -> int:
        # Tk reports device pixels; picking and the apps use layout pixels.
        if scale == 1.0:
            return int(round(value))
        return int(round(value / scale))

    def on_motion(event) -> None:
        state["mouse"] = (to_layout(event.x), to_layout(event.y))
        state["pointer_root"] = (int(event.x_root), int(event.y_root))
        offset = state["drag"]
        if offset is not None:
            root.geometry(
                f"+{int(event.x_root) + offset[0]}"
                f"+{int(event.y_root) + offset[1]}"
            )

    def on_click(event) -> None:
        state["mouse"] = (to_layout(event.x), to_layout(event.y))
        state["pointer_root"] = (int(event.x_root), int(event.y_root))
        _queue("click")

    def on_release(event) -> None:
        state["mouse"] = (to_layout(event.x), to_layout(event.y))
        state["drag"] = None
        _queue("release")

    def on_wheel(event) -> str:
        delta = int(getattr(event, "delta", 0))
        if delta:
            _queue("wheelup" if delta > 0 else "wheeldown")
        return "break"

    def on_wheel_button(event) -> str:
        _queue("wheelup" if int(getattr(event, "num", 0)) == 4 else "wheeldown")
        return "break"

    def on_close() -> None:
        state["closed"] = True

    root.bind("<KeyPress>", on_key)
    root.bind("<Motion>", on_motion)
    root.bind("<Button-1>", on_click)
    root.bind("<ButtonRelease-1>", on_release)
    root.bind("<MouseWheel>", on_wheel)
    root.bind("<Button-4>", on_wheel_button)
    root.bind("<Button-5>", on_wheel_button)
    root.protocol("WM_DELETE_WINDOW", on_close)
    try:
        root.update_idletasks()
    except Exception:  # pragma: no cover - window already gone
        pass
    _round_window(
        root, width, height, int(state["corner_radius"]), scale
    )
    state["root"] = root
    state["canvas"] = canvas


def _close_window() -> None:
    state = _STATE
    root = state["root"]
    state["root"] = None
    state["canvas"] = None
    state["ops"].clear()
    state["font_cache"].clear()
    # Forgetting the size is what lets a later program in the same process open
    # its own window: one process can run many programs (the test suite does).
    state["width"] = 0
    state["height"] = 0
    state["mouse"] = (0, 0)
    state["mouse_script"] = []
    state["mouse_script_index"] = 0
    state["visible"] = False
    state["scale"] = 1.0
    state["frameless"] = False
    state["opacity"] = 100
    state["corner_radius"] = 0
    state["corner_colour"] = 0x101014
    state["drag"] = None
    state["pointer_root"] = None
    if root is not None:
        try:
            root.destroy()
        except Exception:  # pragma: no cover - already destroyed
            pass


@on_shutdown
def _shutdown() -> None:
    _close_window()


# ---------------------------------------------------------------------------
# builtins
# ---------------------------------------------------------------------------


@builtin("window", "open", ["Text", "Number", "Number"], "Void")
def _open(vm, args):
    title, width, height = args
    state = _STATE
    if state["width"]:
        return None  # one window per program; reopening keeps the first
    width = int(width)
    height = int(height)
    if width < 1 or height < 1 or width > MAX_SIZE or height > MAX_SIZE:
        raise StdlibError(
            MTX_ARGUMENT_ERROR,
            f"window.open needs a size between 1 and {MAX_SIZE} pixels.",
        )
    script = os.environ.get("MUTYX_WINDOW_KEYS", "")
    record = os.environ.get("MUTYX_WINDOW_RECORD", "")
    # A snapshot draws quietly instead of recording, the same rule as native.
    snapshot = os.environ.get("MUTYX_WINDOW_SNAPSHOT", "")
    state["recording"] = (bool(script) or record not in ("", "0")) and not snapshot
    state["script"] = [part.strip() for part in script.split(",")] if script else []
    state["script_index"] = 0
    state["mouse_script"] = _mouse_script()
    state["mouse_script_index"] = 0
    state["events"] = []
    state["ops"] = []
    state["closed"] = False
    state["frame"] = 0
    state["header"] = False
    state["mouse"] = (0, 0)
    state["width"] = width
    state["height"] = height
    # A snapshot is native-only; managed mode simply draws nothing.
    if not state["recording"] and not snapshot:
        _open_window(str(title), width, height)
    state["visible"] = state["root"] is not None
    return None


@builtin("window", "close", [], "Void")
def _close(vm, args):
    _close_window()
    _STATE["closed"] = True
    _STATE["visible"] = False
    return None


@builtin("window", "frameless", ["Number", "Number"], "Void")
def _frameless(vm, args):
    """No frame, corners of *radius* cut out, buffer painted *colour*.

    *radius* is a corner radius in layout pixels (0 keeps square corners)
    and *colour* is what the window shows behind everything the program
    draws, so an antialiased edge never blends against black.
    """
    state = _STATE
    if state["width"]:
        return None  # too late: the window already exists
    state["frameless"] = True
    state["corner_radius"] = max(0, int(args[0]))
    state["corner_colour"] = int(args[1]) & 0xFFFFFF
    return None


@builtin("window", "opacity", ["Number"], "Void")
def _opacity(vm, args):
    """Composite the whole window at *percent* (clamped to 10..100).

    Called before ``window.open``: a card drawn on a translucent
    window lets the desktop through it, which is the closest a toolkit
    without a backdrop blur gets to a frosted panel.
    """
    state = _STATE
    if state["width"]:
        return None  # too late: the window already exists
    percent = int(args[0])
    state["opacity"] = min(100, max(10, percent))
    return None


@builtin("window", "drag", [], "Void")
def _drag(vm, args):
    """Move a borderless window until the mouse button is released."""
    state = _STATE
    root = state["root"]
    pointer = state["pointer_root"]
    if root is None or pointer is None:
        return None
    state["drag"] = (
        int(root.winfo_rootx()) - pointer[0],
        int(root.winfo_rooty()) - pointer[1],
    )
    return None


@builtin("window", "fill", ["Number", "Number", "Number", "Number", "Number"], "Void")
def _fill(vm, args):
    x, y, width, height, colour = (int(value) for value in args)
    if width <= 0 or height <= 0:
        return None
    if _record(vm, f"fill {x} {y} {width} {height} {_hex(colour)}"):
        return None
    _push("fill", x, y, width, height, colour)
    return None


@builtin(
    "window",
    "round",
    ["Number", "Number", "Number", "Number", "Number", "Number"],
    "Void",
)
def _round(vm, args):
    x, y, width, height, radius, colour = (int(value) for value in args)
    if width <= 0 or height <= 0:
        return None
    if _record(vm, f"round {x} {y} {width} {height} {radius} {_hex(colour)}"):
        return None
    _push("round", x, y, width, height, radius, colour)
    return None


@builtin(
    "window",
    "ring",
    ["Number", "Number", "Number", "Number", "Number", "Number"],
    "Void",
)
def _ring(vm, args):
    x, y, width, height, radius, colour = (int(value) for value in args)
    if width <= 0 or height <= 0:
        return None
    if _record(vm, f"ring {x} {y} {width} {height} {radius} {_hex(colour)}"):
        return None
    _push("ring", x, y, width, height, radius, colour)
    return None


@builtin("window", "line", ["Number", "Number", "Number", "Number", "Number"], "Void")
def _line(vm, args):
    x1, y1, x2, y2, colour = (int(value) for value in args)
    if _record(vm, f"line {x1} {y1} {x2} {y2} {_hex(colour)}"):
        return None
    _push("line", x1, y1, x2, y2, colour)
    return None


@builtin(
    "window",
    "text",
    ["Number", "Number", "Text", "Number", "Number", "Number"],
    "Void",
)
def _text(vm, args):
    x, y, value, size, weight, colour = args
    x, y, size, weight, colour = int(x), int(y), int(size), int(weight), int(colour)
    value = str(value)
    if _record(vm, f"text {x} {y} {size} {weight} {_hex(colour)} {value}"):
        return None
    _push("text", x, y, value, size, weight, colour)
    return None


@builtin("window", "text_width", ["Text", "Number", "Number"], "Number")
def _text_width(vm, args):
    value, size, weight = args
    return measure(str(value), int(size), int(weight))[0]


@builtin("window", "text_height", ["Number", "Number"], "Number")
def _text_height(vm, args):
    size, weight = args
    return measure("Ag", int(size), int(weight))[1]


@builtin("window", "present", [], "Void")
def _present(vm, args):
    state = _STATE
    if not state["width"]:
        raise StdlibError(
            MTX_ARGUMENT_ERROR, "window.present called before window.open."
        )
    if state["recording"]:
        if not state["header"]:
            _emit(vm, "")
            state["ops"].clear()
        flush = getattr(vm, "flush_output", None)
        if flush is not None:
            flush()
    else:
        canvas = state["canvas"]
        if canvas is not None:
            _render(canvas)
            try:
                state["root"].update()
            except Exception:  # pragma: no cover - window closed mid-frame
                state["closed"] = True
        else:
            state["ops"].clear()
    state["frame"] = state["frame"] + 1
    state["header"] = False
    return None


@builtin("window", "event", [], "Text")
def _event(vm, args):
    state = _STATE
    _advance_mouse()
    script = state["script"]
    index = state["script_index"]
    if index < len(script):
        state["script_index"] = index + 1
        return script[index]
    events = state["events"]
    if events:
        return events.pop(0)
    return ""


@builtin("window", "mouse_x", [], "Number")
def _mouse_x(vm, args):
    return int(_STATE["mouse"][0])


@builtin("window", "mouse_y", [], "Number")
def _mouse_y(vm, args):
    return int(_STATE["mouse"][1])


@builtin("window", "closed", [], "Boolean")
def _closed(vm, args):
    return bool(_STATE["closed"])


@builtin("window", "visible", [], "Boolean")
def _visible(vm, args):
    """True when a real window exists, so an app can pick its frame budget."""
    return bool(_STATE["visible"])


#: Keep ``sys`` imported: the module documents that it never writes here, and
#: tests patch ``sys.stdout`` to prove the record path goes through the VM.
_ = sys
