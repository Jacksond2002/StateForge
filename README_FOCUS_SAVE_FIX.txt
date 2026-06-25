STATEFORGE FOCUS SAVE / SYNTAX FIX

What this fixes:
- Focus saves appeared to vanish because StateForge created .stateforge_backup_*.txt beside the live focus file.
  On reopen, the scanner could load the stale backup instead of the real saved file.
- HOI4 also loads those backup .txt files as live script, causing duplicate focuses/crashes.
- Focus scanner now ignores backup files and quarantines old live .txt backups.
- Backups now go into .stateforge_backups with a .bak extension, not inside active HOI4 folders.
- Focus saves now validate generated text before writing and re-parse the saved file after writing.
- The validator catches common HOI4 focus mistakes: unbalanced braces, duplicate focus IDs, visible = {} in focuses, _shine icons, add_army_experience/add_air_experience/add_claim_of.

Install:
1. Replace the included .py files in your StateForge folder.
2. Run OPEN_STATEFORGE.bat from source first.
3. Open Focus Tree Editor, create a focus, save, close, reopen.
4. After it works, rebuild the exe.

Important cleanup:
The patched launcher tries to move old *.stateforge_backup_*.txt files out of live folders automatically.
If HOI4 still logs old backup files, manually move/delete them from common/national_focus, common/decisions, common/ideas, events, history/countries, and history/states.
