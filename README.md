# StateForge

StateForge is a Hearts of Iron IV mod creation/editor tool for Windows. It helps set up a HOI4 mod folder and edit common modding surfaces such as states, countries, focus trees, events, decisions, governments, OOBs, and generated patch fixes.

The app checks GitHub Releases on startup and shows an update prompt when a newer public release with a downloadable asset exists. The setup top bar also has a manual update check.

## Running From Source

1. Install Python 3.
2. Install dependencies:

```powershell
py -3 -m pip install -r requirements.txt
```

3. Launch:

```powershell
py -3 stateforge.py
```

You can also use `StateForge.pyw` or `OPEN_STATEFORGE.bat` on Windows.

## Building The Windows App

```powershell
.\BUILD_WINDOWS_EXE.bat
```

The build output goes to `dist/StateForge/`. Build output is intentionally ignored by Git.

## Syncing Between Two Computers

Use GitHub as the source of truth. This folder has already been initialized as a Git repo locally.

After creating an empty GitHub repo in the browser:

```powershell
git remote add origin https://github.com/YOUR_USERNAME/StateForge.git
git push -u origin main
```

If you already added a remote and need to change it:

```powershell
git remote set-url origin https://github.com/YOUR_USERNAME/StateForge.git
git push -u origin main
```

On the second computer:

```powershell
git clone https://github.com/YOUR_USERNAME/StateForge.git
cd StateForge
py -3 -m pip install -r requirements.txt
```

Daily workflow:

```powershell
git pull --rebase
# work on files
git status
git add .
git commit -m "Describe the change"
git push
```

Before switching computers, commit and push. Before starting on the other computer, pull.

## What Not To Commit

Personal config, logs, generated builds, snapshots, and game/mod backups are ignored:

- `stateforge_config.json`
- `stateforge_error.log`
- `build/`
- `dist/`
- `game_backups/`
- `artifacts/`
- `.stateforge_snapshots/`

Assets in `assets/` are source assets and should be committed.

## Testing

See [TESTING_GUIDE.md](TESTING_GUIDE.md).

## Event / Decision Nodes

See [README_EVENT_DECISION_NODE_SYSTEM.md](README_EVENT_DECISION_NODE_SYSTEM.md) for the exact node, wire, trigger, action, decision, focus hook, and generated-file behavior.
