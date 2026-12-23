# Mirum in the terminal

Pick a part or describe one, set its sizes, and get the CAD file. Mirum runs on your own computer: Windows, macOS or
Linux, with no Docker. The finished part opens in your browser in 3D.

## Install

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), which brings its own Python.

   Windows (PowerShell):

   ```powershell
   winget install --id=astral-sh.uv -e
   ```

   macOS or Linux:

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. Open a new terminal and install Mirum:

   ```bash
   uv tool install --python 3.12 https://github.com/Azrkiel/Mirum/archive/refs/heads/main.zip
   ```

3. Start it:

   ```bash
   mirum
   ```

If the terminal does not find `mirum`, run `uv tool update-shell` and open a new one. To update, run the command in
step 2 again with `--reinstall`. To remove it, run `uv tool uninstall mirum`.

Installed, it takes about 1 GB, most of it the CAD kernel. On Windows, a missing `VCRUNTIME140.dll` message means the
[Visual C++ runtime](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) is not installed.

## What works without signing in

`mirum list` shows the ready-made shapes. Every one is built by fixed code from the sizes you set, and measured
before you get it. A rocket chamber, glider, bay or dragster that fails a check is not saved. A STEP part from a
design is saved with the failed check marked, and the command reports failure.

| Shape | What you get | Checked against your sizes |
|---|---|---|
| `rocket-chamber` | Chamber and nozzle with spiral cooling channels in the wall, STL | Whole surface, every channel open, wall and rib thickness, volume |
| `glider` | The best glider of a search, STL parts and full-size cutting templates | Balance, trim, stability, stall, your size and mass limits (predictions) |
| `motor-housing` | Finned motor housing, STEP | One valid solid, same volume when read back |
| `valve-manifold` | Hydraulic valve block with crossing galleries, STEP | One valid solid, same volume when read back |
| `equipment-bay` | Tray with 8 to 12 modules, STEP assembly and parts list | Fits the bay, every hole lines up |
| `dragster-*` | Three CO2 dragster bodies, STEP | Size, volume, wall around the cartridge and axles |

```bash
mirum make rocket-chamber --set channel_count=40 --set wall_thickness_mm=8
mirum sizes motor-housing
mirum build my-part.mir
```

Parts are saved in a new folder in `Mirum` in your home folder, or where `--out` says. `view.html` in that folder is
the 3D view. It has the mesh inside it and works offline. **Cut through** shows the inside.

## Describe a part, with your ChatGPT plan

```bash
mirum login
mirum describe "a 90 degree bracket, 60 x 40 x 5 mm, two M6 holes on each side, with a rib"
```

`mirum login` opens your browser at OpenAI, where you sign in and allow Mirum to use your plan. The plan has to
include that; OpenAI decides which do. Mirum never sees your password.

ChatGPT answers with sizes for a ready-made shape, or with a design in MEL, Mirum's design language. MEL is data:
the compiler checks it and the CAD kernel builds it. **Mirum does not run code that a model wrote here**, which is
why this needs no sandbox. If the compiler or the kernel refuses a design, Mirum sends the reason back at most twice,
so each time you describe a part or answer a question uses one to three requests. You see the sizes and what was assumed before anything is built.

Mirum checks that the result is one valid solid. It cannot check that it is what you meant, so look at it first.

- Your sign-in is kept in one file in a folder that only your user can open: `%LOCALAPPDATA%\Mirum` on Windows,
  `~/.config/mirum` elsewhere. `mirum logout` revokes it.
- Your description goes to OpenAI. Nothing goes to Mirum, which has no server here.
- See or limit what Mirum uses at <https://chatgpt.com/settings/usage>.
- `mirum models` lists the models your plan offers, and `mirum models --use NAME` picks one.

A build stops at its time limit and, on Windows and Linux, at 6 GB of memory. macOS does not enforce the memory limit.

## What still needs the Docker version

- Mirum's older pipeline, where the model writes CadQuery code. That code must run in the Linux sandbox.
- Reading drawings, pictures and CAD files.
- The PicoGK builder for the rocket chamber. The terminal version builds the same shape from the same sizes with its
  own mesher, because Mirum has PicoGK's runtime only for Linux. The same checker judges both.
- The beam, plate and heat pages, and the CAD evaluations.

## For developers

`pyproject.toml` packages `mirum_terminal/` with the parts of `backend/` it uses. From a checkout:

```bash
uv venv --python 3.12 && uv pip install -e . pytest==8.3.3 hypothesis==6.168.5
uv run --no-sync pytest mirum_terminal/tests
```

`.github/workflows/terminal.yml` installs it as above on Windows, macOS and Linux and builds every shape.
