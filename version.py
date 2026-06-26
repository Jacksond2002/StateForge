"""StateForge release/version metadata.

Update APP_VERSION before creating a GitHub release tag. The Windows updater
uses GitHub Releases from UPDATE_API_URL and downloads the installer asset.
"""

APP_VERSION = "0.1.0"
GITHUB_OWNER = "Jacksond2002"
GITHUB_REPO = "StateForge"
UPDATE_API_URL = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases"
INSTALLER_ASSET_PREFIX = "StateForgeSetup"
