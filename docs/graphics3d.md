# MutyX 3D graphics

`include graphics3d` exposes a small fixed-function OpenGL renderer to MutyX
programs. MutyX code creates and animates the scene; the standard-library
backend submits real 3D cube geometry to the system OpenGL driver. The renderer
uses perspective projection, a depth buffer, back-face culling, surface normals,
directional lighting and cached display lists.

The current interactive backend uses the Windows system OpenGL 1.1 library and
the window opened by `include window`. It has no asset or Python-package
dependencies. A Windows OpenGL driver is required; unsupported platforms report
`MTX4006` instead of silently drawing a 2D substitute.

```mutyx
include window
include graphics3d

window.open("MutyX 3D", 960, 640)
graphics3d.open()
graphics3d.begin_model()
graphics3d.cube(0, 0, 0, 2, 13386803)
graphics3d.end_model()

loop {
    graphics3d.begin_frame(1) # 0 day, 1 sunset, 2 night
    graphics3d.camera(0, 0, 0, 30, 20, 12)
    graphics3d.draw_model()
    graphics3d.present()
    when window.closed() { break }
}
window.close()
```

`begin_model`/`end_model` compile the cubes between them into a reusable model;
build large static scenery once and call `draw_model` each frame. `cube` also
draws immediately outside a model, which is useful for small animated objects.
The camera takes a target point, yaw in degrees, pitch in degrees, and distance.
`hud_box` and `hud_text` draw flat controls over the 3D view.

The pagoda garden demo is [gui/pagoda.mtyx](../gui/pagoda.mtyx). Run it with:

```powershell
python mutyx.py run gui/pagoda.mtyx
```

Drag with the left mouse button to orbit; the mouse wheel zooms. Arrow keys
orbit and pitch the camera, `WASD` pans, `+`/`-` zoom, `1`–`3` change the light,
clicking the HUD buttons changes the light, and Escape closes the scene. The
amber lantern cores use OpenGL emission in night mode so they stay visibly warm
against the cool night lighting. Set `MUTYX_GRAPHICS3D_SNAPSHOT=frame.bmp` to
capture a frame.
