# Run GitHub's checks on your laptop

`scripts/laptop_checks.py` runs the checks of a pull request on your own computer, for when GitHub is not to run them. It reads them from the
workflow files of the branch, so they are the same commands. It works in a folder of its own, `mirum-checks` in your home folder. The Mirum
that you have installed, your sign-in and your parts stay as they are.

## What to install first

**Windows** (in PowerShell):

```powershell
winget install Git.Git astral-sh.uv OpenJS.NodeJS.LTS Docker.DockerDesktop
```

**macOS:** run `xcode-select --install` for git, then install [uv](https://docs.astral.sh/uv/getting-started/installation/), [Node.js](https://nodejs.org/en/download),
[Google Chrome](https://www.google.com/chrome/) and [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/).

On both, open Docker Desktop once and leave it running, and open a new terminal window so that it finds `uv` and `node`. On Windows, Docker may ask to turn on
WSL 2 and to restart. Leave Docker at least 8 GB of memory and 40 GB of disk. A Mac with an Apple chip runs the Linux checks more slowly, because they are made for Intel.

On Windows the pages are opened in Docker too, in a Chrome that the script puts there, so none has to be installed.

Without Docker the script still runs what belongs to your own system, and without Node.js (or Chrome, on a Mac) all but the checks that need them. It says what it left out.

## Run them

Save `laptop_checks.py` anywhere, and in that folder:

```
uv run --no-project --python 3.12 --with pyyaml==6.0.2 laptop_checks.py --branch mirum/bought-parts --quiet
```

It fetches the branch from GitHub, runs everything one after the other and ends with a list of what passed. You can stop it with Ctrl+C and run the same
line again: what passed for this version of the branch is not run twice.

If something failed, the last lines name one file, `what-failed.txt`, that has the list and the reasons. After a fix, add `--failed`: it runs only
what did not pass the last time, on the new version of the branch.

| To run only | Add |
|---|---|
| The engine and the language | `--only quick` |
| The tests of the app, on your system and on Linux | `--only app` |
| Installing Mirum and building every shape | `--only shapes` |
| The pages in Chrome, after `shapes` | `--only browser` |
| The full CAD gate, the longest one | `--only gate` |

`--again` also runs what passed before. When something fails, its line also names its whole log. `--quiet` shows only the steps; the log has everything.

To clean up afterwards, delete the folder `mirum-checks`. Docker keeps the images that it made until you run `docker system prune`.

## What one laptop cannot check

- **The other desktop system.** On Windows the app is not tested on macOS, and the other way round.
- **How fast the language is on Windows**, when you are on a Mac.
- **An older Mac or PC** than yours, and one without the programs that you have.

GitHub also measures how much of the code the tests reach. That decides nothing, so the script leaves it out.
