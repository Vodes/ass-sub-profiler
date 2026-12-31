# ass-sub-profiler

Measures how expensive ASS subtitles are to render.
<br>It renders every frame of a script with libass and shows which frames are slow and which lines are to blame.

Uses [iced](https://iced.rs/) via [pyzed](https://albakore.github.io/pyzed/) for its UI.

<details>

<summary>Small visual demonstration</summary>

![(ass-prof-demo.webp)](https://github.com/Vodes/ass-sub-profiler/blob/master/assprof-demo.webp)

</details>

Also uses Zig for the build system because you get (relatively) easy cross-compilation and anyone can build the sdist without having to install any C/Cpp compiler things on the machine.

## Installation

```
pip install ass-sub-profiler
```

Or run it without installing: `uvx ass-sub-profiler`. libass is included.

## Usage

```
assprof
```

opens a window that ASS files can be dropped on. Profiles exported as JSON can be opened again later.
<br>Without a desktop, it prints the command line help instead.
<br>`assprof gui "Episode 01.ass"` opens the window with files.

In the graphs, drag over a range or use the mouse wheel to zoom in. 
<br>Shift+drag moves the visible part, a double click shows everything again.

### CLI

```
assprof "Episode 01.ass"
assprof *.ass --csv --json --png -o profiles
assprof "Episode 01.ass" -r 3840x2160 --start 1:30 --end 3:00 --passes 3
```

prints a summary and exports the files you ask for. See `assprof --help` for all options.

A `fonts` directory next to the script is always used. Add others with `--font-dir`. 
<br>Watch out for missing fonts in the output, since the times are for whatever replaced them. 
<br>If no font can be found at all, libass draws nothing, not even shapes.

## What the numbers mean

- **Render time** is how long libass takes for a frame, without the time to load fonts. Players still have to blend the bitmaps and decode the video in the same frame, so subtitles need to stay well below the frame duration.
- **Mostly** is the part of libass that took the most time in a frame or line. The full breakdown is shown for all frames, for whatever is selected in the window, and in the JSON export:
  - Shaping: turning text into positioned glyphs.
  - Glyphs: loading glyph outlines and parsing drawings (`\p`).
  - Border: creating the outlines for `\bord`.
  - Rasterizing: turning outlines into bitmaps.
  - Blur: `\blur` and `\be`.
  - Other: everything that is not timed separately, like vector `\clip`s, combining bitmaps, parsing tags, line breaking, and looking things up in the cache. If this is high, vector clips or a large number of lines are the usual suspects. Use a real profiler with a debug build of libass to find out more.
- **Total area** adds up the pixels of all bitmaps in a frame. It is a good hint for how much work blending is, which this tool does not measure.
- **Largest bitmap** and **bitmap count** help to find out why the area is high.
- **Visible** and **reused** need `--bitmaps` or "Analyze bitmaps" in the window, which takes another pass:
  - Visible pixels are those that are not fully transparent. The rest is wasted, but still has to be blended. Pixels hidden behind other bitmaps count as visible.
  - Reused bitmaps were already part of the previous frame, all others are new. This is not the hit rate of the libass cache: a bitmap that comes back after a pause is new, and so is one cut out by a moving `\clip`.
- **Expensive lines** are estimates. The lines of the slowest frames are rendered one by one, so their costs add up to roughly that of the frame. When lines share a bitmap, like the strips of a gradient, the first one gets all of its cost.

Times depend on the machine and on what else is running. Use `--passes` for steadier results, and only compare numbers from the same computer.

## Building

```
uv build
```

Everything is compiled with zig, which is installed as a build dependency, so no other compiler is needed.
<br>The sources of libass and its dependencies are part of the sdist. On x86_64, zig downloads NASM for the assembly in libass.

Set `ASSPROF_TARGET` to build a wheel for another platform:

| Target | |
|---|---|
| `win_amd64`, `win_arm64` | |
| `manylinux_2_28_x86_64`, `manylinux_2_28_aarch64` | Finds system fonts with fontconfig, if it is installed |
| `macosx_13_0_x86_64`, `macosx_13_0_arm64` | Only finds system fonts if built on macOS |

For development, run `uv sync`, then `just lint` and `just test`.

## Credits

The idea for metrics and basic functionality come from assytics in [specter-fansub-tools](https://github.com/N0r01/specter-fansub-tools) by N0r01, including the fixes from [witchymary's fork](https://github.com/witchymary/specter-fansub-tools) and some more features that were brought up to me in DMs.
<br>This is a new implementation. The CSV export works with the graph script of assytics. With `--bitmaps`, it has two more columns at the end.

## License

MIT.
<br>The wheels contain libass, FreeType, HarfBuzz, FriBidi, libunibreak and nanobind, together with their licenses.
