# Development

What to install to work on the firmware, the web console and the tests. None of this is needed to use a blaster: for that, see [Building and Flashing](Building-and-Flashing).

## The repository

```bash
git clone https://github.com/davidpyo/trifolium-controller.git
```

The project lives in the `trifolium/` subfolder, and every path and command on this page starts there.

| Folder | What it holds |
|---|---|
| `src/` | The firmware |
| `boards/`, `blasters/` | Board presets and blaster configs |
| `tools/console/` | The web console |
| `tools/` | Release, site and serial scripts |
| `tests/` | The simulator, the test suite, the static checks and the hardware walk |

## What to install

Install what the part you are changing needs. The versions are the ones CI uses, in [ci.yml](https://github.com/davidpyo/trifolium-controller/blob/main/.github/workflows/ci.yml).

| Tool | Version | Firmware | Console | Test suite |
|---|---|:-:|:-:|:-:|
| [Git](https://git-scm.com/) | any recent | yes | yes | yes |
| [PlatformIO](https://platformio.org/) | 6.2.0 | yes | | yes |
| [Python](https://www.python.org/) | 3.12 | for the command line and `tools/` | | yes |
| [Node.js](https://nodejs.org/), with npm | 22 (22.12 or later) | | yes | for the browser tests |
| Host gcc or clang | CI uses winlibs GCC 14.2.0 | | | yes |

## Firmware

There are two ways to get PlatformIO. Either downloads the RP2040 toolchain and every library the first time you build.

**In VSCode:** install [VSCode](https://code.visualstudio.com/) and the **PlatformIO IDE** extension. Use **File > Open Folder** and pick `trifolium-controller/trifolium`:

```
trifolium-controller/          <- do NOT open this
└── trifolium/                 <- open THIS one
    ├── platformio.ini
    └── src/
```

If PlatformIO's toolbar does not appear, or you see "No PlatformIO project found", you have opened the parent by mistake.

**On the command line:**

```bash
pip install platformio==6.2.0
```

The extension has its own copy of `pio`, which is not on your `PATH`. Use its **PlatformIO Core CLI** terminal, or install it as above, before running any command here that calls `pio`.

Then build, or build and upload to a connected board:

```bash
pio run -e pico
pio run -e pico -t upload
```

The first build takes several minutes. Later builds take seconds.

There is nothing to edit before building. No pinout is compiled in, there is one build for every board, and `src/CONFIGURATION.h` holds only the defaults that are *not* wiring (tuning, timings and thresholds), which a factory reset lands on. A newly flashed board is unwired until you tell it which board it is: see [Building and Flashing](Building-and-Flashing).

## Web console

```bash
cd tools/console
npm ci
npm run dev
```

`npm run dev` serves the console with reload on save, and prints the address to open. Talking to a board needs a browser with Web Serial, such as Chrome or Edge.

| Command | Does |
|---|---|
| `npm run dev` | Development server |
| `npm run check` | Type check |
| `npm test` | Unit tests |
| `npm run build` | Type check, then build the single-file page, `dist/index.html` |
| `npm run smoke` | Check that the built page renders |
| `npm run verify` | Unit tests, build and smoke test, as CI runs them |

To try the console without hardware, run it against the simulator: see [Tools against the simulator](https://github.com/davidpyo/trifolium-controller/blob/main/trifolium/tests/README.md#tools-against-the-simulator).

## Test suite

The suite builds the firmware for your computer and runs it against a fake board, so no hardware is needed.

1. Install a host compiler and put it on `PATH`. On Windows, `scoop install mingw-winlibs`, using [Scoop](https://scoop.sh/). On macOS, `xcode-select --install`.
2. Install the Python packages and the browser the console tests use:
   ```bash
   pip install platformio==6.2.0 -r tests/requirements.txt
   python -m playwright install chromium
   ```
3. Fetch the PlatformIO packages:
   ```bash
   pio pkg install -e pico
   pio pkg install -e sim
   ```
4. Build the console, which the browser tests load. Rebuild it after any console change.
   ```bash
   cd tools/console
   npm ci
   npm run build
   cd ../..
   ```
5. Run it:
   ```bash
   cd tests
   python -m pytest -n auto
   ```

The upgrade tests read the settings each past release saved from its tag. Run `git fetch --tags` first, or they are skipped.

CI runs the suite on Windows with `PYTHONUTF8=1` set.

The static checks run on their own, without building anything, for example `python tests/checks/check_reset.py`.

[tests/README.md](https://github.com/davidpyo/trifolium-controller/blob/main/trifolium/tests/README.md) covers how to write tests, use the simulator panel, and what the simulator cannot tell you.

## Serial scripts

`tools/send_serial.py` and `tools/watch_serial.py` talk to a connected board, and need pyserial. `graph.py` plots its serial output, and needs matplotlib as well. Set the port at the top of `graph.py` before running it.

```bash
pip install pyserial==3.5 matplotlib
python tools/send_serial.py COM8 DUMP_PROFILE
```

## Before opening a pull request

CI tests every pull request. To catch failures first, run what covers your change:

| You changed | Run |
|---|---|
| Firmware | `pio run -e pico` and the test suite |
| Web console | `npm run verify` in `tools/console`, and the test suite |
| Boards or blaster configs | `python tests/checks/check_bundle.py` and `python tests/checks/check_bundle.py --presets` |

- If you add, change or remove a setting, update its page in `wiki/` in the same pull request.
- If a screen is meant to look different, rewrite the golden images with `TRIFOLIUM_UPDATE_GOLDEN=1` and review the diff before committing it.

## Releasing

Merging to `main` releases nothing; pushing a version tag does, and CI builds the firmware. See [RELEASING.md](https://github.com/davidpyo/trifolium-controller/blob/main/RELEASING.md).
