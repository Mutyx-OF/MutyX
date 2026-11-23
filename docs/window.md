# The `window` module

`include window` gives a MutyX program a real operating-system window and the
calls to draw in it. It is the only platform layer in the GUI stack: everything
in `gui/` is built on it (`docs/gui.md`).

```mutyx
include window

window.open("MY TOOL", 480, 320)
window.fill(0, 0, 480, 320, 0x101013)
window.text(24, 24, "HELLO", 13, 600, 0xF2F2F7)
window.present()
```

## Calls

```mutyx
window.open(title: Text, width: Number, height: Number) -> Void
window.close() -> Void
window.frameless(radius: Number, colour: Number) -> Void
                                # before open: no title bar, cut corners
window.opacity(percent: Number) -> Void
                                # before open: whole-window alpha, 10..100
window.drag() -> Void           # move a borderless window with the mouse

window.fill(x: Number, y: Number, w: Number, h: Number, colour: Number) -> Void
window.round(x: Number, y: Number, w: Number, h: Number, radius: Number, colour: Number) -> Void
window.ring(x: Number, y: Number, w: Number, h: Number, radius: Number, colour: Number) -> Void
window.line(x1: Number, y1: Number, x2: Number, y2: Number, colour: Number) -> Void
window.text(x: Number, y: Number, value: Text, size: Number, weight: Number, colour: Number) -> Void

window.text_width(value: Text, size: Number, weight: Number) -> Number
window.text_height(size: Number, weight: Number) -> Number

window.present() -> Void

window.event() -> Text
window.mouse_x() -> Number
window.mouse_y() -> Number
window.closed() -> Boolean
window.visible() -> Boolean
```

* **Colours** are one number, `0xRRGGBB`. `system.blit` uses the same packing.
* **Sizes** are pixels; `weight` is 400 (regular) or 600 (semibold).
* `window.fill` and `window.round` paint a filled shape, `window.ring` the
  one-pixel outline of the same rounded shape, `window.line` a one-pixel line.
* `window.text` puts the **top-left** of the text at `(x, y)`. Because GDI's text
  box is taller than the glyphs, centre with
  `y + (height - window.text_height(size, weight)) / 2` rather than guessing.
* `window.present` shows the frame that was drawn and pumps the event queue.
  Nothing appears before it: a frame is drawn off-screen.
* `window.visible` is false in a headless run (see below), which is how an app
  chooses between "loop until closed" and "draw the frames I was asked for".

## Events

`window.event` returns one event name, or `""` when nothing is waiting. It never
blocks, so an event loop polls it once per frame:

| Value | Meaning |
| --- | --- |
| `"click"` | the left button went down; read `mouse_x`/`mouse_y` now |
| `"release"` | the left button came up; the end of a drag |
| `"a"`…`"z"`, `"0"`…`"9"` | a printable key |
| `"backspace"`, `"tab"`, `"enter"`, `"escape"`, `"space"`, `"delete"` | named keys |
| `"left"`, `"right"`, `"up"`, `"down"` | arrows |

`window.closed` turns true when the window manager asked to close the window
(the close button, Alt+F4). The runtime keeps that flag until `window.close`.

## Two backends, one behaviour

| | managed | native (Windows) |
| --- | --- | --- |
| window | Tk (`tkinter`) | `CreateWindowExA`, fixed size, no console |
| borderless | `overrideredirect` | `WS_POPUP` |
| translucency | `-alpha` on the toplevel | `WS_EX_LAYERED` + `SetLayeredWindowAttributes` |
| drawing | a Tk canvas, scaled to the display | GDI into a 32-bit DIB back buffer |
| rounded shapes | Tk arcs | our own coverage rasteriser (antialiased) |
| font | the platform UI font, measured through GDI | Segoe UI through GDI |
| input | Tk key/mouse events | `WM_KEYDOWN`, `WM_MOUSEMOVE`, `WM_LBUTTONDOWN` |
| colour | `#RRGGBB` on the canvas | `COLORREF` |
| scale | `dpi / 96`, from `tk scaling` | `dpi / 96`, from the monitor |

Both modes measure text with the same GDI call, so a layout computed from
`window.text_width` is identical in both — that is what lets the tests compare
the native and managed frames line for line.

Both modes also draw at the display's **device resolution**. A process that
does not declare DPI awareness is bitmap-stretched by Windows on a scaled
display: the window manager draws a 320-pixel frame, the compositor blows it
up to 480, and every edge and letter becomes a block. Both backends therefore
declare per-monitor awareness (v2 natively, with fallbacks for older
Windows) and multiply every coordinate by `dpi / 96`, so a 150% display gets
a 480-pixel frame that was rendered at 480 pixels. The native runtime also
follows `WM_DPICHANGED`, rebuilding the back buffer when the window is moved
to a monitor with a different scale.

Rounded shapes are **antialiased**. GDI has no antialiased `RoundRect`, so its
14-pixel corners were a staircase; `window.round` and `window.ring` now
compute the signed distance from each pixel to the rounded edge and blend one
pixel of coverage, which is smooth at every radius and every scale.

Native window programs are built with `--gui`, which links the executable with
the Windows subsystem so no console window is attached:

```bash
python mutyx.py llvm build gui/demo.mtyx -o build/gui.exe --gui
```

Without `--gui` the program is a console executable that can still open a
window; it just keeps its console for `display`/`core.write` output.

**The native window layer is Windows-only.** Linux and FreeBSD builds compile,
but `window.open` panics with `MTX4006` there instead of pretending to draw.
What is missing is not one call: the freestanding runtime links no system
libraries, so a FreeBSD window needs the X11 connection plus a font stack
(fontconfig/Xft) spoken by hand or linked in — and that cannot be built, let
alone run, from a Windows machine, so it is not written yet.

Managed mode has no such limit: on FreeBSD, `pkg install python311-tkinter
xorg` and `python mutyx.py run gui/demo.mtyx` opens a real Tk window (Tk draws
text with the system font stack, so it is crisp there too).

## Borderless windows

`window.frameless(radius, colour)` — called **before** `window.open` — asks
for a window with no operating-system title bar: a `WS_POPUP` window
natively, an override-redirect Toplevel in managed mode. The window is then
exactly the size the program passed, because its client area *is* the
window; an app draws its own card edge to edge (`gui/calculator.mtyx` is
288x452, which is the card's own size).

The two arguments keep rounded corners honest on any desktop:

* `radius` cuts the corners **out of the window** with a window region
  (`CreateRoundRectRgn` + `SetWindowRgn` natively, the same call through
  `ctypes` in managed mode), so nothing is painted there and whatever is
  behind the window shows through. Without it the corner pixels are
  whatever the frame buffer started as — a black nub on a light desktop.
  This holds for an **opaque** window only: a translucent one keeps its
  corner fill, because the layered surface is composited whole (see the
  limitations at the end of this page). `0` means square corners and no
  region.
* `colour` is the colour the frame buffer starts as, so the antialiased
  edge of a card blends into the card rather than into black.

The region is set through `SetWindowRgn` in both backends on Windows. On
Linux and FreeBSD there is no X11 shape implementation yet, so managed mode
there leaves the corners as the background colour (no black nub, but the
desktop does not show through).

Pass the card's own radius and fill: `window.frameless(14, theme_card())`.

A borderless window has no frame to drag and no close button, so the app
provides both:

```mutyx
window.frameless()
entity canvas = canvas_open("MY TOOL", 288, 452)

# ... when a click lands on the app's own title bar:
window.drag()        # moves the window until the button is released
```

`window.drag` starts the move from wherever the pointer is, so it works from
any part of an app's chrome. Escape (or whatever the app decides) leaves the
loop and `window.close` destroys the window; Alt+F4 still reaches `WM_CLOSE`
and turns `window.closed` true.

## Translucent windows

`window.opacity(percent)` — also called **before** `window.open` — makes
the whole window composite at *percent*: the desktop shows through the card
instead of the card covering it. `10` to `100`, clamped, because a window at
5% is one a user cannot find again; `100` is the default and means opaque.

```mutyx
window.opacity(90)
window.frameless(14, theme_card())
entity canvas = canvas_open("MY TOOL", 288, 452)
```

The alpha belongs to the window, so every pixel is equally translucent —
the card, its edges and its text — which is why a 90% card lifts off a
wallpaper without the digits turning grey. Natively the window is created
`WS_EX_LAYERED` and `SetLayeredWindowAttributes` sets one alpha for the
whole window; managed mode asks Tk for the same with `wm attributes
-alpha`. A square frameless window — `window.frameless(0, …)`, which is what
`gui/desktop.mtyx` uses — asks for no region at all and so has no corner to
lose. Where a region *is* set, it is not composited with the alpha: the
corner fill stays, because but it does not survive the
transparency on Windows: the compositor blends the entire layered surface,
so a translucent card keeps its corner pixels in the frame buffer's fill
colour. Opaque cards are unaffected.

There is **no blur**. A compositor's backdrop filter is not something either
backend can ask for, so this is a tinted pane rather than frosted glass, and
nothing in the toolkit pretends otherwise. On X11 the alpha only shows if a
compositing window manager is running; without one Tk refuses the attribute
and the window stays opaque, which is the one case where the two backends
look different — the window manager's doing, not a missing feature.

## Headless: recording and snapshots

Three environment variables, honoured by both backends:

| Variable | Effect |
| --- | --- |
| `MUTYX_WINDOW_RECORD=1` | no window; every drawing call prints one line |
| `MUTYX_WINDOW_KEYS="a,b,enter"` | no window; feeds `window.event`, one per call |
| `MUTYX_WINDOW_MOUSE="x,y;x,y"` | no window; steps the pointer, one position per call |
| `MUTYX_WINDOW_SNAPSHOT=frame.bmp` | native only: draw quietly and write the last frame to a bitmap |
| `MUTYX_WINDOW_DPI=144` | native only: force the device scale, to check a 150% display on a 100% one |

A recording prints a header per frame and one line per call:

```
FRAME 1 720x516
fill 0 0 720 516 #101013
round 28 28 664 452 14 #1C1C21
ring 28 28 664 452 14 #34343C
line 29 73 691 73 #34343C
text 301 42 13 600 #E2E2E8 MUTYX SETTINGS
```

Numbers are layout pixels, colours are `#RRGGBB`, and the text of a `text` call
follows the colour. Geometry, colour and text are exactly what the renderer
received, so a test can assert on the picture without a screen — and the native
transcript is compared with the managed one byte for byte.

`MUTYX_WINDOW_SNAPSHOT` draws into the back buffer, shows nothing and writes a
32-bit bottom-up `.bmp` at every `present` (the last one wins). It is a
debugging aid: a bitmap is trivial to produce with no compressor in the
freestanding runtime, and any image viewer or converter opens it.

## Limits

* Windows can be 1 to 4096 pixels on a side (`MTX4011` otherwise); the back
  buffer is `width × height × 4` bytes.
* One window per process. A second `window.open` is ignored until
  `window.close`.
* A borderless window has no drag area and no close button of its own; the
  app must call `window.drag` and offer a way out, or it can only be closed
  with Alt+F4.
* Translucency is uniform window alpha, not a backdrop blur, and needs a
  compositing window manager on X11 (FreeBSD/Linux managed mode).
* On Windows a **translucent frameless** window loses the corner cut: the
  region is set (`COMPLEXREGION`) but the compositor blends the whole
  layered surface, so the corner pixels show the frame buffer's fill
  colour. Opaque borderless windows keep their cut corners. A card that
  must be both translucent and corner-cut needs per-pixel alpha through
  `UpdateLayeredWindow`, which is not implemented.
* Text is bytes: `window.text` uses `TextOutA`, so it lays out ASCII. There is
  no rich text, no wrapping and no alignment beyond the helpers in
  `gui/canvas.mtyx`.
* The window is not resizable, so the client area always equals the size passed
  to `window.open`. Drawing outside it is clipped by GDI.
* Drawing coordinates are scaled by the monitor's DPI and measurements are
  reported back in layout pixels, so a 150% display shows the same layout in
  1.5x the pixels. `MUTYX_WINDOW_DPI` forces the scale for testing. A window
  dragged to a monitor with another DPI is resized and its buffer rebuilt.
* `window.round` and `window.ring` are antialiased by coverage; `window.fill`
  is a plain `FillRect`, because an axis-aligned rectangle has no edge to
  smooth.
* Native drawing allocates nothing per frame: brushes, pens and fonts are cached
  (24 of each) and the back buffer is created once.
* A native program that never closes its window exits when `main` returns.
