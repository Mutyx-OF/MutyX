# The MutyX desktop

`gui/desktop.mtyx` is a desktop *shell* written in MutyX: a wallpaper, a top bar
with a live clock and frame rate, a dock of apps, and floating cards that
stack, drag, zoom and close. The window itself is translucent — 92% by
default, so the host desktop shows through the glass — and the loop targets
240 Hz. It is the same program in both modes: a Tk window when managed, a
native Win32 executable when built.

```bash
python mutyx.py run gui/desktop.mtyx                                   # managed window
python mutyx.py llvm build gui/desktop.mtyx -o build/desktop.exe --gui  # native exe
desktop.cmd                                                            # Windows launcher
```

## What is on the desk

| Piece | Where | What it does |
| --- | --- | --- |
| Wallpaper | whole window | ink background, three contour haloes that drift a few pixels, a dot grid, the desk's wordmark |
| Top bar | y 0..44 | logo, name, build tag, frame-rate pill, UTC clock pill |
| Dock | y 520..584, centred | a glass plate with FILES, NOTES, SYS and the power tile; a tile grows under the pointer and shows a running dot when its app has a card |
| FILES | window | five files with sizes; arrows move the selection; a footer path |
| NOTES | window | one line of text, up to 30 characters, with a caret when focused |
| MONITOR | window | two meters and a 24-sample sparkline of the frame time just taken |

The clock, the frame rate and the sparkline are real: `time.millis` is read
every frame, so the numbers move with the machine instead of being decoration.

## Controls

| Input | Effect |
| --- | --- |
| click a dock tile | open the app, or bring its window forward |
| drag a title bar | move that window (it stays on the desk) |
| click the red dot | close that window |
| click the amber dot | zoom to the desk area, click again to restore |
| `Tab` | next open window |
| `up` / `down` | move the FILES selection |
| letters, `space`, `backspace` | edit NOTES |
| `Escape` | drop a drag, or quit |

## Where the code is

`gui/desk.mtyx` is the model and has no window in it: the palette, the
`DeskWindow` record, the stacking ranks, the hit test, the drag clamp and the
clock formatting. `gui/desktop.mtyx` is the picture and the event loop. That
split is why the rules are tested with no screen at all (`DesktopModelTests`),
the picture through a recorded frame (`DesktopTests`) and the click paths —
focus, drag, close, zoom and the dock — through a scripted pointer
(`DesktopClickTests`, below).

## Testing it on Windows

Both of these open a real window:

```bash
python mutyx.py run gui/desktop.mtyx
python mutyx.py llvm build gui/desktop.mtyx -o build/desktop.exe --gui && build\desktop.exe
```

Headless knobs, shared with every other GUI program. `MUTYX_WINDOW_MOUSE`
moves the pointer one position per `window.event` call, so a click is
`MUTYX_WINDOW_KEYS=click` with the pointer where the click should land:

| Variable | Effect |
| --- | --- |
| `MUTYX_WINDOW_FRAMES=n` | draw n frames, then exit |
| `MUTYX_WINDOW_KEYS="tab,h,i"` | feed events instead of the keyboard (also turns recording on) |
| `MUTYX_WINDOW_MOUSE="300,120;360,180"` | step the scripted pointer, one position per call, so clicks and drags run headless |
| `MUTYX_WINDOW_RECORD=1` | print one line per drawing call, no window |
| `MUTYX_WINDOW_SNAPSHOT=desk.bmp` | native only: write the last frame to a bitmap |
| `MUTYX_DESK_ALPHA=92` | the shell's window alpha, 10..100 (default 92) |

One test drags the FILES window with
`MUTYX_WINDOW_KEYS="click,,,,,,release"` and
`MUTYX_WINDOW_MOUSE="300,120;300,120;330,150;360,180;360,180;360,180"`, which
leaves its corner at 216,156 — the exact pixel the test asserts.

## Glass, and 240 frames a second

`window.opacity(92)` before `window.open` is the transparency: one alpha for
the whole window, so the host desktop shows through the wallpaper and the
cards alike, with the text at the same 92%. That is the only translucency
either backend offers — there is no backdrop blur and no per-pixel alpha —
so the glass is a tinted pane, and `docs/window.md` says so plainly. The knob
is `MUTYX_DESK_ALPHA` (10..100); anything outside that range is ignored. The
window is `window.frameless(0, …)`: square corners, so the one thing a
translucent frameless window loses on Windows — the cut corner — never comes
up.

Inside the window the cards are drawn as glass too: every panel colour is
`desk_mix` towards the backdrop, so the gradient wash and the two contour
rings read through the cards instead of being hidden by them.

The loop targets 240 Hz — one frame every 4 ms — and prints the rate it
reaches in the bar and in the MONITOR card. Three things make that possible:

* Drawing a frame costs about 1.3 ms at 960x600 on this machine: 240 frames
  in recording mode (no window, no wait) take 312 ms.
* `time.millis` is the performance counter anchored to the wall clock, not
  `GetTickCount`, so it resolves far below a millisecond. With the old
  15.6 ms tick a 4 ms frame budget rounded up to 16 ms — 62 fps, measured.
* The wait spins on that clock instead of sleeping: `time.sleep(1)` cannot
  return in 1 ms on Windows, so the shell spends the unused part of the
  frame holding the slot open — and none of it when recording headless.

What the loop actually reaches is the display, not the budget: 240 native
frames take about 1.13 s (4.7 ms each, process start included) and the bar
reports 230–242, which is this machine's 239 Hz refresh. Built with the
budget removed the same 240 frames take the same time, so the ceiling is the
compositor and the loop is not the thing holding it back. The counter is an
average of the 24 frame times the MONITOR card plots, not a single delta,
because one late frame would otherwise flash 90 fps and the next 400.

## FreeBSD

FreeBSD is free software under the 2-clause BSD licence: images are at
<https://www.freebsd.org/where> — 15.1 is the current production release, and
the amd64 `disc1` ISO or the `memstick` image installs on a normal PC. To try
it without touching this machine, boot the same ISO in VirtualBox, QEMU or
Bhyve; the desktop needs no GPU, only X.

**Managed mode works on FreeBSD today.** Tk draws the same frames:

```bash
pkg install -y python311 py311-tkinter xorg picom
export DISPLAY=:0
picom &                                        # compositor for the alpha
python3.11 mutyx.py run gui/desktop.mtyx
```

Start X first (`startx` with an `.xinitrc` that starts a window manager).
Managed mode has no window region on X11, and `window.opacity` is the
compositor's business: without `picom` (or another compositing manager) Tk
refuses `-alpha` and the desk is opaque. Tk also redraws every shape through
its canvas, so the frame rate is a fraction of the native one — treat the
240 Hz loop as a Windows figure and the FreeBSD run as the look, not the speed.

**A native FreeBSD build compiles** to a static ELF:

```bash
python mutyx.py llvm build gui/desktop.mtyx --target freebsd -o build/desktop-freebsd
# ELF 64-bit LSB executable, x86-64, statically linked, 60 152 bytes
```

The window layer behind it is the Windows one only, so `window.open` is
compiled to the documented `MTX4006` panic there. That is honest rather than
accidental. A FreeBSD desktop needs one of these in
`compiler/llvm/runtime_c.py`:

* **X11** — connect to `/tmp/.X11-unix/X$DISPLAY`, `CreateWindow`, `MapWindow`,
  `PutImage` for the frame, `KeyPress`/`ButtonPress` back. Text then needs a
  font stack (fontconfig/Xft) or a bitmap font shipped in the runtime.
* **A framebuffer** — the better fit for an OS of your own: open `/dev/fb0` (or
  a VBE linear framebuffer), ask `FBIOGET_VSCREENINFO` for stride and depth, and
  copy the same back buffer that snapshot mode already writes to a bitmap.
  Keyboard input comes from the console device, and text is a bitmap font
  because there is no GDI.

Neither changes the desktop: `gui/desktop.mtyx` makes eighteen `window` calls
and uses only the native subset, so a backend that implements those calls runs
it unchanged. The work is in the backend, not in the app.

## Limits

* It is a window, not a session: no login, no per-app processes, no file manager
  beyond the five names in FILES. One process draws everything.
* Fixed 960x600; there is no fullscreen or multi-monitor handling. The desk
  area is `x 24..936, y 56..500`, below the bar and above the dock, and a
  window cannot be dragged out of it.
* Text is one line with no wrapping and no scrolling — NOTES caps at 30
  characters precisely so it cannot overflow its window.
* Translucency is one alpha for the whole window: panels and text are as
  see-through as the wallpaper, there is no blur, and on X11 the alpha
  needs a compositing window manager (see `docs/window.md`).
* 240 Hz needs a display that does it; on a 60 Hz panel the counter stops at
  the panel's rate, and the loop's own 250 fps budget is not the limit.
