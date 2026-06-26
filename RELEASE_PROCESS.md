# StateForge Windows Release Process

StateForge ships to testers as a normal Windows installer:

```text
artifacts/StateForgeSetup-0.1.0.exe
```

Users do not need Python, pip, Git Bash, or the source repo. The installer
contains the PyInstaller-built app, Python runtime, required packages, assets,
the app icon, Start Menu shortcut, Desktop shortcut, and uninstaller.

## Local Build For Discord

1. Update `APP_VERSION` in `version.py`.
2. Run:

   ```bat
   BUILD_RELEASE_INSTALLER.bat
   ```

3. Send this file to testers:

   ```text
   artifacts/StateForgeSetup-<version>.exe
   ```

The build script installs Python build requirements on your PC, builds
`dist/StateForge/StateForge.exe`, then wraps it with Inno Setup.

If Inno Setup is not installed, the script tries to install it with `winget`
or Chocolatey. You can also install Inno Setup 6 manually.

## GitHub Release Build

1. Update `APP_VERSION` in `version.py`, for example:

   ```python
   APP_VERSION = "0.1.1"
   ```

2. Commit and push the version change.
3. Create and push a matching tag:

   ```bash
   git tag v0.1.1
   git push origin v0.1.1
   ```

4. GitHub Actions builds the Windows installer and creates a GitHub Release.

The tag must match `version.py`. If `APP_VERSION` is `0.1.1`, the tag must be
`v0.1.1`.

## User Updates

Installed StateForge has a `CHECK FOR UPDATES` button on the setup screen.
It checks:

```text
https://api.github.com/repos/Jacksond2002/StateForge/releases/latest
```

If the latest release version is newer than the installed `APP_VERSION`, it
downloads the installer asset named like:

```text
StateForgeSetup-0.1.1.exe
```

Then it launches the installer silently and closes StateForge so the files can
be replaced.

## Important Rules

- Never include `stateforge_config.json` in public installers; it can contain
  your local HOI4/mod paths.
- Publish releases from clean commits only.
- Use GitHub Releases for updater-visible versions. A Discord-only EXE is fine
  for first installs, but the updater can only see GitHub Releases.
- If the repo is private, testers cannot update unless GitHub release downloads
  are public or you add authentication. Public releases are simplest.
- Windows SmartScreen may warn until StateForge gains reputation. Code signing
  is the long-term fix.
