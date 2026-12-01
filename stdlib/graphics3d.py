"""System OpenGL 1.1 scene API for MutyX window programs.

The MutyX source owns scene construction and camera input. This module only
provides a thin fixed-function OpenGL driver over the already-open desktop
window, using the OpenGL implementation supplied by Windows.
"""

from __future__ import annotations

import ctypes
import os
import struct
from types import SimpleNamespace
from ctypes import wintypes

from .registry import StdlibError, builtin, on_shutdown
from . import window

_gl: dict = {}
_dc = None
_context = None
_display_list = 0
_font_base = 0
_building = False
_mode = 0
_render_width = 0
_render_height = 0

_GL_COLOR_BUFFER_BIT = 0x4000
_GL_DEPTH_BUFFER_BIT = 0x0100
_GL_DEPTH_TEST = 0x0B71
_GL_LEQUAL = 0x0203
_GL_CULL_FACE = 0x0B44
_GL_BACK = 0x0405
_GL_LIGHTING = 0x0B50
_GL_LIGHT0 = 0x4000
_GL_COLOR_MATERIAL = 0x0B57
_GL_FRONT_AND_BACK = 0x0408
_GL_EMISSION = 0x1600
_GL_AMBIENT_AND_DIFFUSE = 0x1602
_GL_NORMALIZE = 0x0BA1
_GL_PROJECTION = 0x1701
_GL_MODELVIEW = 0x1700
_GL_QUADS = 0x0007
_GL_COMPILE = 0x1300
_GL_SMOOTH = 0x1D01
_GL_LIGHT_MODEL_AMBIENT = 0x0B53
_GL_UNSIGNED_BYTE = 0x1401
_GL_FOG = 0x0B60
_GL_FOG_MODE = 0x0B65
_GL_FOG_DENSITY = 0x0B62
_GL_FOG_COLOR = 0x0B66
_GL_EXP2 = 0x0801


class _Pfd(ctypes.Structure):
    _fields_ = [
        ("nSize", wintypes.WORD), ("nVersion", wintypes.WORD),
        ("dwFlags", wintypes.DWORD), ("iPixelType", ctypes.c_ubyte),
        ("cColorBits", ctypes.c_ubyte), ("cRedBits", ctypes.c_ubyte),
        ("cRedShift", ctypes.c_ubyte), ("cGreenBits", ctypes.c_ubyte),
        ("cGreenShift", ctypes.c_ubyte), ("cBlueBits", ctypes.c_ubyte),
        ("cBlueShift", ctypes.c_ubyte), ("cAlphaBits", ctypes.c_ubyte),
        ("cAlphaShift", ctypes.c_ubyte), ("cAccumBits", ctypes.c_ubyte),
        ("cAccumRedBits", ctypes.c_ubyte), ("cAccumGreenBits", ctypes.c_ubyte),
        ("cAccumBlueBits", ctypes.c_ubyte), ("cAccumAlphaBits", ctypes.c_ubyte),
        ("cDepthBits", ctypes.c_ubyte), ("cStencilBits", ctypes.c_ubyte),
        ("cAuxBuffers", ctypes.c_ubyte), ("iLayerType", ctypes.c_ubyte),
        ("bReserved", ctypes.c_ubyte), ("dwLayerMask", wintypes.DWORD),
        ("dwVisibleMask", wintypes.DWORD), ("dwDamageMask", wintypes.DWORD),
    ]


def _require_windows():
    if os.name != "nt":
        raise StdlibError("MTX4006", "graphics3d requires the Windows OpenGL runtime.")


def _fn(name, restype, *argtypes):
    func = _gl["opengl32"][name]
    func.restype = restype
    func.argtypes = list(argtypes)
    _gl.setdefault("functions", {})[name] = func
    return func


def _open_context():
    global _dc, _context, _render_width, _render_height
    _require_windows()
    canvas = window._STATE.get("canvas")
    if canvas is None:
        if window._STATE.get("recording") or os.environ.get("MUTYX_WINDOW_SNAPSHOT"):
            return
        raise StdlibError("MTX4006", "call window.open before graphics3d.open.")
    canvas.update_idletasks()
    # Map the Tk canvas before acquiring its HDC. An unmapped HWND can report
    # a 1x1 backing surface, which makes an otherwise valid GL frame clip down
    # to a single pixel.
    canvas.winfo_toplevel().update()
    _render_width = max(1, int(canvas.winfo_width()))
    _render_height = max(1, int(canvas.winfo_height()))
    hwnd = int(canvas.winfo_id())
    _gl["user32"] = ctypes.WinDLL("user32", use_last_error=True)
    _gl["gdi32"] = ctypes.WinDLL("gdi32", use_last_error=True)
    _gl["opengl32"] = ctypes.WinDLL("opengl32", use_last_error=True)
    user32, gdi, gl = _gl["user32"], _gl["gdi32"], _gl["opengl32"]
    gdi.SwapBuffers.argtypes = [wintypes.HDC]
    gdi.SwapBuffers.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    _dc = user32.GetDC(hwnd)
    if not _dc:
        raise StdlibError("MTX4006", "OpenGL could not acquire the MutyX window.")
    gdi.ChoosePixelFormat.argtypes = [wintypes.HDC, ctypes.POINTER(_Pfd)]
    gdi.ChoosePixelFormat.restype = ctypes.c_int
    gdi.SetPixelFormat.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.POINTER(_Pfd)]
    gdi.SetPixelFormat.restype = wintypes.BOOL
    pfd = _Pfd()
    pfd.nSize = ctypes.sizeof(_Pfd)
    pfd.nVersion = 1
    pfd.dwFlags = 0x00000004 | 0x00000020 | 0x00000001  # DRAW_TO_WINDOW, OPENGL, DOUBLEBUFFER
    pfd.iPixelType = 0
    pfd.cColorBits = 32
    pfd.cDepthBits = 24
    pfd.iLayerType = 0
    fmt = gdi.ChoosePixelFormat(_dc, ctypes.byref(pfd))
    if not fmt or not gdi.SetPixelFormat(_dc, fmt, ctypes.byref(pfd)):
        raise StdlibError("MTX4006", "OpenGL could not configure the window pixel format.")
    gl.wglCreateContext.argtypes = [wintypes.HDC]
    gl.wglCreateContext.restype = ctypes.c_void_p
    gl.wglMakeCurrent.argtypes = [wintypes.HDC, ctypes.c_void_p]
    gl.wglMakeCurrent.restype = wintypes.BOOL
    _context = gl.wglCreateContext(_dc)
    if not _context or not gl.wglMakeCurrent(_dc, _context):
        raise StdlibError("MTX4006", "OpenGL could not create a rendering context.")
    _fn("glEnable", None, ctypes.c_uint)
    _fn("glDisable", None, ctypes.c_uint)
    _fn("glDepthFunc", None, ctypes.c_uint)
    _fn("glCullFace", None, ctypes.c_uint)
    _fn("glClearColor", None, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float)
    _fn("glClear", None, ctypes.c_uint)
    _fn("glViewport", None, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
    _fn("glMatrixMode", None, ctypes.c_uint)
    _fn("glLoadIdentity", None)
    _fn("glFrustum", None, *([ctypes.c_double] * 6))
    _fn("glTranslatef", None, ctypes.c_float, ctypes.c_float, ctypes.c_float)
    _fn("glRotatef", None, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float)
    _fn("glBegin", None, ctypes.c_uint)
    _fn("glEnd", None)
    _fn("glColor3ub", None, ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ubyte)
    _fn("glNormal3fv", None, ctypes.POINTER(ctypes.c_float))
    _fn("glVertex3fv", None, ctypes.POINTER(ctypes.c_float))
    _fn("glColorMaterial", None, ctypes.c_uint, ctypes.c_uint)
    _fn("glMaterialfv", None, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_float))
    _fn("glShadeModel", None, ctypes.c_uint)
    _fn("glLightfv", None, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_float))
    _fn("glLightModelfv", None, ctypes.c_uint, ctypes.POINTER(ctypes.c_float))
    _fn("glGenLists", ctypes.c_uint, ctypes.c_int)
    _fn("glNewList", None, ctypes.c_uint, ctypes.c_uint)
    _fn("glEndList", None)
    _fn("glCallList", None, ctypes.c_uint)
    _fn("glDeleteLists", None, ctypes.c_uint, ctypes.c_int)
    _fn("glFlush", None)
    _fn("glPushMatrix", None)
    _fn("glPopMatrix", None)
    _fn("glOrtho", None, *([ctypes.c_double] * 6))
    _fn("glVertex2f", None, ctypes.c_float, ctypes.c_float)
    _fn("glRasterPos2f", None, ctypes.c_float, ctypes.c_float)
    _fn("glListBase", None, ctypes.c_uint)
    _fn("glCallLists", None, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p)
    _fn("glReadPixels", None, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p)
    _fn("glPixelStorei", None, ctypes.c_uint, ctypes.c_int)
    _fn("glFogi", None, ctypes.c_uint, ctypes.c_int)
    _fn("glFogf", None, ctypes.c_uint, ctypes.c_float)
    _fn("glFogfv", None, ctypes.c_uint, ctypes.POINTER(ctypes.c_float))
    _gl["api"] = SimpleNamespace(**_gl["functions"])
    gl = _gl["api"]
    gl.glEnable(_GL_DEPTH_TEST)
    gl.glDepthFunc(_GL_LEQUAL)
    gl.glEnable(_GL_CULL_FACE)
    gl.glCullFace(_GL_BACK)
    gl.glEnable(_GL_LIGHTING)
    gl.glEnable(_GL_LIGHT0)
    gl.glEnable(_GL_COLOR_MATERIAL)
    gl.glColorMaterial(_GL_FRONT_AND_BACK, _GL_AMBIENT_AND_DIFFUSE)
    gl.glEnable(_GL_NORMALIZE)
    gl.glShadeModel(_GL_SMOOTH)
    ambient = (ctypes.c_float * 4)(0.42, 0.42, 0.44, 1.0)
    gl.glLightModelfv(_GL_LIGHT_MODEL_AMBIENT, ambient)
    _make_font()


def _make_font():
    global _font_base
    gdi, gl = _gl["gdi32"], _gl["api"]
    gdi.CreateFontA.restype = wintypes.HANDLE
    gdi.CreateFontA.argtypes = [ctypes.c_int] * 13 + [ctypes.c_char_p]
    gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
    gdi.SelectObject.restype = wintypes.HANDLE
    gdi.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi.DeleteObject.restype = wintypes.BOOL
    font = gdi.CreateFontA(-14, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, b"Segoe UI")
    previous = gdi.SelectObject(_dc, font) if font else None
    _font_base = gl.glGenLists(128)
    _gl["opengl32"].wglUseFontBitmapsA.argtypes = [wintypes.HDC, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    _gl["opengl32"].wglUseFontBitmapsA.restype = wintypes.BOOL
    if _font_base and font:
        _gl["opengl32"].wglUseFontBitmapsA(_dc, 0, 128, _font_base)
    if previous:
        gdi.SelectObject(_dc, previous)
    if font:
        gdi.DeleteObject(font)


def _hud_begin():
    gl = _gl["api"]
    width, height = window._STATE["width"], window._STATE["height"]
    gl.glDisable(_GL_LIGHTING)
    gl.glDisable(_GL_DEPTH_TEST)
    gl.glDisable(_GL_CULL_FACE)
    gl.glMatrixMode(_GL_PROJECTION)
    gl.glPushMatrix()
    gl.glLoadIdentity()
    gl.glOrtho(0, width, height, 0, -1, 1)
    gl.glMatrixMode(_GL_MODELVIEW)
    gl.glPushMatrix()
    gl.glLoadIdentity()


def _hud_end():
    gl = _gl["api"]
    gl.glPopMatrix()
    gl.glMatrixMode(_GL_PROJECTION)
    gl.glPopMatrix()
    gl.glMatrixMode(_GL_MODELVIEW)
    gl.glEnable(_GL_DEPTH_TEST)
    gl.glEnable(_GL_LIGHTING)
    gl.glEnable(_GL_CULL_FACE)


def _cube(x: float, y: float, z: float, size: float, colour: int) -> None:
    gl = _gl["api"]
    x, y, z, h = float(x), float(y), float(z), float(size) / 2.0
    r, g, b = (int(colour) >> 16) & 255, (int(colour) >> 8) & 255, int(colour) & 255
    emissive = not _building and _mode == 2 and r >= 180 and g >= 90 and b <= 155
    if emissive:
        gl.glMaterialfv(_GL_FRONT_AND_BACK, _GL_EMISSION,
                        (ctypes.c_float * 4)(1.35, 0.76, 0.18, 1.0))
    gl.glColor3ub(r, g, b)
    gl.glBegin(_GL_QUADS)
    # Counter-clockwise outward faces, so depth testing and back-face culling
    # see actual closed voxel geometry rather than painter-sorted 2D tiles.
    for normal, vertices in (
        ((0, 0, 1), ((-h,-h,h),(h,-h,h),(h,h,h),(-h,h,h))),
        ((0, 0,-1), ((h,-h,-h),(-h,-h,-h),(-h,h,-h),(h,h,-h))),
        ((1, 0, 0), ((h,-h,h),(h,-h,-h),(h,h,-h),(h,h,h))),
        ((-1,0, 0), ((-h,-h,-h),(-h,-h,h),(-h,h,h),(-h,h,-h))),
        ((0, 1, 0), ((-h,h,h),(h,h,h),(h,h,-h),(-h,h,-h))),
        ((0,-1, 0), ((-h,-h,-h),(h,-h,-h),(h,-h,h),(-h,-h,h))),
    ):
        normal_data = (ctypes.c_float * 3)(*normal)
        gl.glNormal3fv(normal_data)
        for vx, vy, vz in vertices:
            vertex_data = (ctypes.c_float * 3)(x + vx, y + vy, z + vz)
            gl.glVertex3fv(vertex_data)
    gl.glEnd()
    if emissive:
        gl.glMaterialfv(_GL_FRONT_AND_BACK, _GL_EMISSION,
                        (ctypes.c_float * 4)(0.0, 0.0, 0.0, 1.0))


@builtin("graphics3d", "open", [], "Void")
def open_graphics(vm, args):
    if not _context:
        _open_context()


@builtin("graphics3d", "begin_model", [], "Void")
def begin_model(vm, args):
    global _display_list, _building
    if not _context:
        _open_context()
    if not _context:
        return
    gl = _gl["opengl32"]
    if _display_list:
        gl.glDeleteLists(_display_list, 1)
    _display_list = gl.glGenLists(1)
    gl.glNewList(_display_list, _GL_COMPILE)
    _building = True


@builtin("graphics3d", "cube", ["Number", "Number", "Number", "Number", "Number"], "Void")
def cube(vm, args):
    if not _context:
        if not _open_context():
            return
    _cube(*args)


@builtin("graphics3d", "end_model", [], "Void")
def end_model(vm, args):
    global _building
    if _building:
        _gl["api"].glEndList()
        _building = False


@builtin("graphics3d", "begin_frame", ["Number"], "Void")
def begin_frame(vm, args):
    global _mode
    if not _context:
        _open_context()
    if not _context:
        return
    gl = _gl["api"]
    mode = int(args[0])
    _mode = max(0, min(2, mode))
    colors = ((0.53, 0.73, 0.86), (0.80, 0.48, 0.34), (0.035, 0.055, 0.12))
    r, g, b = colors[max(0, min(2, mode))]
    gl.glClearColor(r, g, b, 1.0)
    gl.glClear(_GL_COLOR_BUFFER_BIT | _GL_DEPTH_BUFFER_BIT)
    width, height = _render_width, _render_height
    gl.glViewport(0, 0, width, height)
    gl.glMatrixMode(_GL_PROJECTION)
    gl.glLoadIdentity()
    aspect = width / max(1.0, float(height))
    top = 0.41421356237
    gl.glFrustum(-top * aspect, top * aspect, -top, top, 1.0, 250.0)
    gl.glMatrixMode(_GL_MODELVIEW)
    gl.glLoadIdentity()
    fog = (ctypes.c_float * 4)(r, g, b, 1.0)
    gl.glFogi(_GL_FOG_MODE, _GL_EXP2)
    gl.glFogf(_GL_FOG_DENSITY, 0.009 if mode != 2 else 0.012)
    gl.glFogfv(_GL_FOG_COLOR, fog)
    gl.glEnable(_GL_FOG)
    directions = ((-0.35, 0.85, 0.40, 0.0), (-0.45, 0.80, 0.35, 0.0), (0.25, 0.85, -0.40, 0.0))
    direction = (ctypes.c_float * 4)(*directions[max(0, min(2, mode))])
    diffuse = (ctypes.c_float * 4)(1.0, 0.91, 0.76, 1.0) if mode != 2 else (ctypes.c_float * 4)(0.50, 0.62, 1.0, 1.0)
    gl.glLightfv(_GL_LIGHT0, 0x1203, direction)  # GL_POSITION
    gl.glLightfv(_GL_LIGHT0, 0x1201, diffuse)    # GL_DIFFUSE


@builtin("graphics3d", "camera", ["Number", "Number", "Number", "Number", "Number", "Number"], "Void")
def camera(vm, args):
    if not _context:
        return
    target_x, target_y, target_z, yaw, pitch, distance = args
    gl = _gl["api"]
    gl.glTranslatef(0.0, 0.0, -float(distance))
    gl.glRotatef(float(pitch), 1.0, 0.0, 0.0)
    gl.glRotatef(float(yaw), 0.0, 1.0, 0.0)
    gl.glTranslatef(-float(target_x), -float(target_y), -float(target_z))


@builtin("graphics3d", "draw_model", [], "Void")
def draw_model(vm, args):
    if _context and _display_list:
        _gl["api"].glCallList(_display_list)


@builtin("graphics3d", "hud_box", ["Number", "Number", "Number", "Number", "Number"], "Void")
def hud_box(vm, args):
    if not _context:
        return
    x, y, width, height, colour = map(int, args)
    gl = _gl["api"]
    _hud_begin()
    gl.glColor3ub((colour >> 16) & 255, (colour >> 8) & 255, colour & 255)
    gl.glBegin(_GL_QUADS)
    gl.glVertex2f(x, y)
    gl.glVertex2f(x + width, y)
    gl.glVertex2f(x + width, y + height)
    gl.glVertex2f(x, y + height)
    gl.glEnd()
    _hud_end()


@builtin("graphics3d", "hud_text", ["Number", "Number", "Text", "Number"], "Void")
def hud_text(vm, args):
    if not _context or not _font_base:
        return
    x, y, text, colour = int(args[0]), int(args[1]), str(args[2]), int(args[3])
    data = text.encode("ascii", "replace")[:240]
    buffer = ctypes.create_string_buffer(data)
    gl = _gl["api"]
    _hud_begin()
    gl.glColor3ub((colour >> 16) & 255, (colour >> 8) & 255, colour & 255)
    gl.glRasterPos2f(x, y)
    gl.glListBase(_font_base)
    gl.glCallLists(len(data), _GL_UNSIGNED_BYTE, ctypes.cast(buffer, ctypes.c_void_p))
    _hud_end()


@builtin("graphics3d", "present", [], "Void")
def present(vm, args):
    if _context:
        gl = _gl["api"]
        gl.glFlush()
        capture = os.environ.get("MUTYX_GRAPHICS3D_SNAPSHOT", "")
        if capture:
            _write_snapshot(capture)
        _gl["gdi32"].SwapBuffers(_dc)
        # Tk's event loop also services MutyX keyboard and close events.
        root = window._STATE.get("root")
        if root is not None:
            root.update_idletasks()
            root.update()


def _write_snapshot(path: str) -> None:
    """Optional lossless framebuffer capture for preview and regression work."""
    width, height = _render_width, _render_height
    _gl["api"].glPixelStorei(0x0D05, 1)  # GL_PACK_ALIGNMENT
    raw = (ctypes.c_ubyte * (width * height * 3))()
    _gl["api"].glReadPixels(0, 0, width, height, 0x1907, _GL_UNSIGNED_BYTE,
                            ctypes.cast(raw, ctypes.c_void_p))
    source = bytes(raw)
    stride = (width * 3 + 3) & ~3
    rows = bytearray()
    for y in range(height):
        row = source[y * width * 3:(y + 1) * width * 3]
        for x in range(width):
            at = x * 3
            rows.extend((row[at + 2], row[at + 1], row[at]))
        rows.extend(b"\0" * (stride - width * 3))
    size = 54 + len(rows)
    header = struct.pack("<2sIHHI", b"BM", size, 0, 0, 54)
    dib = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0,
                      len(rows), 2835, 2835, 0, 0)
    with open(path, "wb") as image:
        image.write(header)
        image.write(dib)
        image.write(rows)


@on_shutdown
def _shutdown():
    global _dc, _context, _display_list, _font_base, _building
    global _render_width, _render_height
    if not _context:
        return
    try:
        gl = _gl["opengl32"]
        gl.wglMakeCurrent(None, None)
        gl.wglDeleteContext(_context)
        _gl["user32"].ReleaseDC(int(window._STATE["canvas"].winfo_id()), _dc)
    except Exception:
        pass
    _dc = _context = None
    _display_list = 0
    _font_base = 0
    _render_width = 0
    _render_height = 0
    _building = False
