# The MutyX GUI toolkit

`gui/` is a small, pure-MutyX widget toolkit for **real desktop windows**. It
draws pixels into an operating-system window with a real font — no terminal, no
character cells, no ANSI escapes. Mouse and keyboard both work.

```bash
python mutyx.py run gui/demo.mtyx                       # managed: a Tk window
python mutyx.py llvm build gui/demo.mtyx -o build/gui.exe --gui
build\gui.exe                                           # native: a Win32 window
```

| File | What it is |
| --- | --- |
| `gui/canvas.mtyx` | colours, primitives (fill, round rect, ring, line, text), text metrics, centring |
| `gui/theme.mtyx` | every colour and metric in one file |
| `gui/widgets.mtyx` | the form model: layout, focus, hit testing, keys, and the drawing |
| `gui/demo.mtyx` | a settings window: field, list, progress, accent button, live summary |
| `gui/calculator.mtyx` | a dark calculator: display, 4x4 keypad, full-width `=` |
| `gui/scientific.mtyx` | a scientific calculator: expression display, live result, 34-key pad, DEG/RAD and INV |
| `gui/scimath.mtyx` | its evaluator: a MutyX recursive-descent parser and the transcendental functions |

Both apps are the same program in both modes. `--gui` links the executable as a
Windows *desktop* application (subsystem `windows`), so no console window is
attached.

## What it looks like

A dark macOS/WinUI-style window on a near-black page:

* **The window** is a rounded card (radius 14) with a hairline edge and a soft
  shadow, on the page. The title bar is 46 pixels tall: three 12-pixel window
  dots (red/amber/green), the title centred in 13-pixel semibold text, and a
  hairline under the bar.
* **Fields** are a settings row: an 11-pixel muted label, then a 36-pixel
  rounded input with the value in 13-pixel text. The focused field gets an
  accent ring and a 2-pixel accent caret; hovering it brightens the ring; an
  empty field shows a `TYPE HERE` placeholder rather than nothing.
* **Buttons** are 36-pixel rounded controls (radius 9). The *primary* button is
  accent-filled with white semibold text, the secondary is a raised neutral, and
  the calculator's operator keys are amber, like a calculator's operator column.
  Hover lightens the fill; a focused secondary control gets an accent ring.
* **Lists** are rounded wells with 34-pixel rows; the selected row is a
  full-width accent band with white text.
* **Progress** is a label with a right-aligned percentage over an 8-pixel track
  whose fill is the accent, both rounded.
* **The status strip** at the bottom of the card is an 8-pixel coloured dot
  (green, muted for `READY`, amber for a message starting with `ERROR`) and the
  last event at 12 pixels.

Nothing outside `gui/theme.mtyx` knows a colour or a radius: recolouring the
toolkit is editing numbers in that one file.

Two things make this a pixel GUI rather than a text one:

* `window.text` draws with the platform **UI font** (Segoe UI on Windows)
  through GDI, so text is antialiased and proportional, and `window.text_width`
  measures with the same font. A label centred by measurement is centred in
  both modes because managed mode asks GDI for the metrics too (see
  `stdlib/window.py`).
* Shapes are **pixels**, not glyphs: `window.round` gives a quarter-circle
  corner at any radius and a ring is a one-pixel outline of the same shape.
  Both are **antialiased** — the runtime measures each pixel's distance to the
  edge and blends one pixel of coverage — so a 14-pixel radius is a smooth
  curve rather than a staircase.
* The frame is **drawn at the display's device resolution**, not stretched to
  it: both backends declare DPI awareness and multiply every coordinate by
  `dpi / 96`, so a 150% display shows this layout in 1.5x the pixels. Without
  that the compositor upscales a 100% frame, which is what makes a window look
  blocky on a scaled display.

## The layers

**Window** — `include window` (`stdlib/window.py`) is the only platform layer:
`open`, `close`, `fill`, `round`, `ring`, `line`, `text`, `text_width`,
`text_height`, `present`, `event`, `mouse_x`, `mouse_y`, `closed`, `visible`.
Managed mode implements it with Tk, native mode with a Win32 window and a DIB
back buffer. See `docs/window.md`.

**Canvas** — a `Canvas` is the window's size, the pointer position and a frame
counter, plus the drawing helpers the widgets use (`fill_rect`, `round_rect`,
`outline_round`, `draw_line`, `draw_text`, `draw_text_middle`,
`draw_text_right`, `text_baseline`). `canvas_begin` latches the mouse position
for the frame (hover needs it) — and again when a click arrives, so the hit
test uses the position the click happened at rather than the frame's earlier
latch — `canvas_present` shows it.

**Theme** — colours are numbers `rgb(r, g, b)`; metrics are pixels. Every task
in `gui/theme.mtyx` returns one or the other.

**Widgets** — a `Form` owns a `Widget[]`, a focus index, a status line, list
items, a selection, a progress value and a hover index. A `Widget` is
`kind, x, y, w, h, label, value, variant` where `kind` is label, button, field,
progress or list and `variant` is secondary, primary (accent) or operator
(amber).

| Call | What it does |
| --- | --- |
| `layout(form, x, y, width)` | stacks widgets, returns the y after the last one |
| `form_height(form)` | what `layout` advances by, for sizing a card from content |
| `focus_set`, `move_focus`, `focused_index` | focus control (a grid can jump) |
| `pick(form, x, y)` | the widget under a point, or `-1` |
| `press_at(form, x, y)` | a click: focus, select a list row, or press a button |
| `hover_set(form, x, y)` | remembers what the pointer is over |
| `handle(form, key)` | one key name in, one event name out |
| `draw_window(form, canvas, x, y, w, h)` | shadow, card, title bar, hairline, status |
| `draw_panel(form, canvas, x, y, w, h)` | the same card without its shadow, for a borderless window |
| `draw_controls(form, canvas)` | every widget in order |
| `draw_hint(x, y, text)` | a dot and a one-line key hint on the page |

Events: `"press:<label>"`, `"open:<item>"`, `"change"`, `"focus"`, `"quit"`, `""`.

| Key | Effect | Event |
| --- | --- | --- |
| `tab` / `down` / `j`, `up` / `k` | next / previous focusable widget | `"focus"` |
| `enter` on a button | activate it | `"press:<label>"` |
| `enter` on a list | pick the selection | `"open:<item>"` |
| `left` / `right` in a list | move the selection (wraps) | `"change"` |
| letters, digits, `space` in a field | append | `"change"` |
| `backspace` in a field | delete the last character | `"change"` |
| `escape` | leave | `"quit"` |

The application decides what an event *means*; the toolkit never calls back into
your code, because the language has no function values.

## Using it in your own program

```mutyx
include collections
include core
include system
include text
include time
include window

include "widgets.mtyx"

entity canvas = canvas_open("MY TOOL", 560, 360)
entity form = form_new("MY TOOL")
entity name_index = add_field(form, "NAME", "")
add_primary_button(form, "APPLY")
layout(form, 48, 92, 300)
focus_set(form, name_index)

loop {
    when window.closed() {
        break
    }
    canvas_begin(canvas)
    hover_set(form, canvas.mouse_x, canvas.mouse_y)
    fill_rect(0, 0, canvas.width, canvas.height, theme_page())
    draw_window(form, canvas, 24, 24, 512, 300)
    draw_controls(form, canvas)
    canvas_present(canvas)

    entity event = window.event()
    when event == "click" {
        event = press_at(form, canvas.mouse_x, canvas.mouse_y)
    } elsewhen event != "" {
        event = handle(form, event)
    }
    when event == "quit" {
        break
    }
    when event == "press:APPLY" {
        form.status = "APPLIED " + form.widgets[name_index].value
    }
    when window.visible() {
        time.sleep(16)          # headless runs must not sleep
    }
}
window.close()
```

## Testing a GUI without a screen

Opening a window in a test is a bad idea, so the runtime has two headless modes.
With `MUTYX_WINDOW_RECORD=1` — or with any `MUTYX_WINDOW_KEYS` script — no
window is created and every drawing call prints one line instead:

```
FRAME 1 720x516
fill 0 0 720 516 #101013
round 28 28 664 452 14 #1C1C21
ring 28 28 664 452 14 #34343C
round 46 45 12 12 6 #FF5F57
text 301 42 13 600 #E2E2E8 MUTYX SETTINGS
```

`MUTYX_WINDOW_KEYS="s,a,v,e,tab,tab,enter"` feeds `window.event`, one event per
call, and `MUTYX_WINDOW_FRAMES=n` stops the loop after *n* frames (the apps read
it with `system.env`; a real window runs until it is closed). The tests assert
on that transcript — colours, the accent button, the selection band, the
progress fill, the status line — and compare the native transcript with the
managed one line for line, which is what keeps the two renderers from drifting.

`MUTYX_WINDOW_SNAPSHOT=frame.bmp` (native only) writes the frame to a bitmap and
shows no window, which is how the layout was checked while it was being built.

## What it is not

* **Windows is the only native target.** Managed mode has a window everywhere
  Tk runs (on FreeBSD: `python311-tkinter` plus an X server), but a native build
  for Linux or FreeBSD compiles and then `window.open` panics with `MTX4006` —
  there is no window server layer for those targets, and writing one needs a
  FreeBSD machine to build and test it on.
* **One window per process.** Reopening is ignored; there are no dialogs or
  child windows.
* **ASCII text.** `window.text` passes bytes to GDI's `TextOutA`, so non-ASCII
  characters are not laid out. The toolkit draws words and numbers.
* **No scrolling, no nested panels, no rich text.** A form is a flat list of
  widgets; content that does not fit is clipped by the window.
* **Full repaint every frame.** Fine at desktop sizes; it is not a diffing
  renderer. It does allocate nothing in the native runtime per frame, because
  the drawing calls only touch the DIB and a small handle cache.
* **No alpha blending in the drawing calls.** A "shadow" is a darker rounded
  rectangle behind the card, not a blur, and no primitive paints a
  half-transparent pixel. The one transparency is the whole-window alpha
  from `window.opacity`; there is no backdrop blur.

## The apps

**`gui/demo.mtyx`** is a 720x516 settings window: `NAME` field, `MODE` list
(raycaster/text/snake), a `LOAD` progress bar, `SAVE` (accent) and `QUIT`, a
status strip, and a summary panel on the right that shows the live name, mode,
load and status. Typing works, clicking works, tab and arrows move the focus,
`escape` and `QUIT` close it. It prints its final state on stdout so a headless
run is assertable.

**`gui/calculator.mtyx`** is a 288x452 calculator — the card *is* the window:
`window.opacity(90)` lets the desktop tint it and
`window.frameless(14, theme_card())` removes the operating-system title bar
and cuts the card's corners out of the window, so the desktop shows through
them instead of a black nub. What is left is a glass card with its own bar:
a lighter title band, a rim of light one pixel inside the edge, three window
dots. Dragging it moves the window (`window.drag`) and the red dot closes it.
Inside are a 30-pixel right-aligned display (amber and 15 pixels for an error
message), 4x4 keys with 12-pixel corners, and a full-width accent `=`. Digits and the four operators come from the keyboard, `enter` is
`=`, `space` presses the highlighted key, and arrows walk the keypad. Arithmetic
is `Decimal`, rounded to six places before display, so managed and native builds
print identical text (`1/3` is `0.333333` in both).

**`gui/scientific.mtyx`** is a 380x600 expression calculator. It reuses the
widget layer but keeps a small state structure instead of immediate execution:
keys build a visible expression, a second line previews the result on every
keystroke, and `=` commits it (a following operator then continues from the
result). `DEG` toggles degrees/radians, `INV` turns the `sin`/`cos`/`tan` keys
into `asin`/`acos`/`atan`, and the pad also has `pi`, `e`, `x²`, `√`, `^`, `!`,
`%`, parentheses, `C` and `DEL`. The evaluator is `gui/scimath.mtyx`, written
entirely in MutyX: recursive-descent parsing, operator precedence, postfix `!`
and `%`, and series implementations of `sin`, `cos`, `atan`, `ln` and `exp` (no
libm, only builtins the LLVM back end also supports). Run `gui/scimath.mtyx`
directly for its 22-case conformance table.

**`gui/desktop.mtyx`** is a 960x600 desktop shell built out of the same
widgets and primitives: a wallpaper of contour haloes, a top bar with a live
clock and frame rate, a dock of apps, and FILES / NOTES / MONITOR windows
that stack, drag, zoom and close. Its model lives in `gui/desk.mtyx`, so the
z-order, hit tests and clock are tested without a screen. See
[`docs/desktop.md`](desktop.md), including what a native FreeBSD build still
needs.

All three apps use only the native subset (`collections.push`/`length`, `text.*`,
`core.to_text`/`to_number`/`to_decimal`, `math.floor`/`round`,
`window.*`, `time.sleep`, `system.env`), so they build natively as well as
running managed — and the tests check that the native and managed frames are
byte-identical.
