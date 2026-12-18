# Quick start

Written for: a teammate who has just cloned the repository and wants WarmLink AI running locally in a few minutes.

## You need

* **Python 3.12** (3.10 or newer is accepted by the scripts but only 3.12 has been tested) and Git.
* A browser. Internet access for the first start (public DUSIB report and weather); offline is possible, see below.
* You do **not** need: AWS credentials, paid APIs, Docker, an existing database, or a downloaded road network.

## Windows

```powershell
git clone https://github.com/Prudhvisunku14/WarmLink-AI.git
cd WarmLink-AI
.\start_demo.bat
```

If PowerShell blocks the script, run it from `cmd` or Explorer (double-click `start_demo.bat`). The script runs `setup_windows.ps1` with a one-off execution-policy bypass for that script only.

## Linux and macOS

```bash
git clone https://github.com/Prudhvisunku14/WarmLink-AI.git
cd WarmLink-AI
bash start_demo.sh
```

On Debian or Ubuntu you may first need `sudo apt install python3-venv`.

## What the script does

1. Finds Python and checks it is 3.10 or newer.
2. Creates `.venv` and installs `requirements.txt` (which names no third-party package).
3. Starts `run.py --demo` on port 8081: builds simulated operations in `demo/`, writes demo logins to `demo/credentials.txt`, opens http://localhost:8081.

## Sign in

Open `demo/credentials.txt` (`notepad demo\credentials.txt` or `cat demo/credentials.txt`), choose a Duty Officer, Supplier or Volunteer, and sign in. These accounts exist only on your computer and only in Demo Mode. **Never paste that file into an issue or chat.**

## Options

| Need | Do |
|---|---|
| Another port | `.\start_demo.bat 9000` or `bash start_demo.sh 9000` |
| Do not open a browser | set `WARMLINK_NO_OPEN=1` first |
| No internet | `py -3.12 run.py --demo --offline --open` (uses the recorded public data) |
| Rebuild the demo data | Duty Officer → Administration → Demonstration Control, or delete the `demo/` folder |
| Live Mode (empty, real entries only) | `.\start_live.bat` or `bash start_live.sh` (port 8080; creates the first Duty Officer) |
| Real road routing | `py -3.12 tools\setup_road_network.py`, then restart (optional; see [advanced routing](advanced-routing.md)) |
| Settings file | copy `.env.example` to `.env` and uncomment what you need (all optional) |

## Check it works

```powershell
py -3.12 -X utf8 -B -m unittest discover -s tests -t .
```

About six minutes, standard library only. Next: the [team testing guide](team-testing-guide.md) and the [demo walkthrough](demo-walkthrough.md).

## Trouble

| Symptom | Cause |
|---|---|
| "Python 3.10 or newer was not found" | Install Python 3.12 from python.org and tick *Add python.exe to PATH* |
| Port already in use | Pass another port, as above |
| Blank page for a moment on first load | The server is still building the demo data; wait and reload |
| "database or disk is full" in tests | Your temp drive is nearly full; free space or set `TEMP`/`TMP` to another drive |
