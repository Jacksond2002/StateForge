STATEFORGE FOCUS HOOK FILTER / SEARCH FIX

What this fixes:
- Focus_Hook node picker now has a real typeable search field with a filtered list.
- The focus list is country-specific: URG only shows URG_* focus IDs, PRE only shows PRE_* focus IDs, etc.
- If the selected country has any mod focus IDs, the picker uses ONLY those mod focuses and hides vanilla/game focuses.
- If the selected country has no mod focus IDs yet, it falls back to game/vanilla focus IDs.
- StateForge backup .txt files are ignored during focus-hook scanning so stale backup files do not appear in the hook list.
- Focus hook patching also ignores backup files when finding the focus file to edit.

Install:
1. Replace event_decision_editor.py first.
2. For safest sync, replace the other included .py files too.
3. Run OPEN_STATEFORGE.bat from source first, not the old exe.
4. Open Event / Decision Editor -> select a country -> add Focus Hook.
5. Type in the Focus Hook search box. Example: for Uruguay, only URG_* IDs should appear.
6. If a mod tree exists for that country, vanilla focuses should not appear.
7. Once confirmed, rebuild with BUILD_WINDOWS_EXE.bat.
