STATEFORGE - START HERE

Best first try:
1. Extract this whole folder somewhere, like Desktop\StateForge.
2. Double-click INSTALL_REQUIREMENTS.bat once if you have the source version.
3. Double-click OPEN_STATEFORGE.bat.

If it still does not open:
1. Double-click DEBUG_STATEFORGE.bat.
2. Read the error in the black window.
3. Also check stateforge_error.log in this folder.

Main editor controls:
- Left click a land state to select it.
- Left click ocean/empty map space to deselect everything.
- Right click a land state to open the country info popup.
- Use CREATE COUNTRY to create a new HOI4 country scaffold.
- Use FOCUS TREE EDITOR to open the separate Country & Focus Manager.
- Use EVENT / DECISION EDITOR to open the visual event-chain tool.
- Use BACKUP / RESTORE MOD on the setup screen before major edits.

Focus / country manager notes:
- Countries appear in the launcher only if they currently own at least one loaded state.
- Clicking a country should show country details, leader preview, starting ideas, owned states, and buttons.
- EDIT FOCUS TREE opens/writes common/national_focus inside the mod folder only.
- IMPORT LEADER PNG accepts PNG/JPG/TGA/BMP, crops/resizes it to a leader portrait, writes gfx/leaders/<TAG>/<TAG>_stateforge_leader.tga, writes interface/stateforge_<tag>_leader_portraits.gfx, and updates/copies the character file inside the mod folder.
- EVENT / DECISION LINKS opens the event/decision editor preloaded for that country.
- ADD NATIONAL SPIRIT writes common/ideas, localisation, and the country history file in the mod folder only.
- The focus editor uses existing in-game GFX icon references. It does not generate new focus icon art.
- This is a first-pass visual editor for simple custom trees. Complex vanilla trees can be copied as a starting point, but saving rewrites into StateForge's simpler format.

Event / decision editor notes:
- The event/decision editor scans focuses, events, and decisions and tries to rebuild StateForge-style visual chains.
- Focus hooks write event firing effects into the mod focus file, never into the HOI4 game folder.
- Third-party event sends and date events are written into mod files.

Backup notes:
- Mod backups are stored in <your mod folder>\.stateforge_snapshots.
- Restoring a snapshot replaces current mod files, except the snapshot folder itself. StateForge warns before restoring.

Optional real .exe build:
1. Double-click BUILD_WINDOWS_EXE.bat.
2. When it finishes, open dist\StateForge\StateForge.exe.

Notes:
- Do not move just one file by itself. Keep all the .py files together in the same folder.
- Your saved HOI4 paths are in stateforge_config.json.
- The first real map build may take a bit because it traces provinces.bmp. After that, it caches.
