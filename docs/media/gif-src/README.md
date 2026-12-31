# README animations

Each folder holds one animation of the project README: `stage.html` (`window.render(t)` draws the
frame at second `t`), `timeline.json` (size, frame rate, length) and one `strings.<lang>.json` per
language. They are animations, not recordings; their steps and names match a real run.

| Folder | Output |
| --- | --- |
| `hero` | `../readme-gate-<lang>.gif` |
| `rules` | `../readme-rules-<lang>.gif` |
| `trace` | `../readme-trace-<lang>.gif` |
| `resume` | `../readme-resume-<lang>.gif` |

To render one again, serve its folder over HTTP, open `stage.html?lang=en` in a headless browser,
await `window.ready`, take a screenshot after `window.render(frame / fps)` for every frame, and turn
the frames into a GIF 1200 pixels wide with `ffmpeg` (`palettegen` and `paletteuse`).
