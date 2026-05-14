# Codex Project Memory

Read this file before exploring the project. Keep it short and update it when the project state changes.

## Project

- Root: `E:/M-Agent/Modex-MH-Agent`
- App: packaged Electron desktop app `Modex-MH-Agent.exe`
- Runtime services:
  - Electron main process: `resources/app/main.js`
  - FastAPI backend: `resources/app/backend/main.py`
  - Frontend bundle: `resources/app/dist/`
  - User data: `C:/Users/Swift/AppData/Roaming/MHAgent`
- Git remote: `https://github.com/lix965996-art/MMM.git`
- Branch: `main`

## Current Known State

- The original black-screen issue was caused by a corrupted frontend bundle:
  `resources/app/dist/assets/index-DrTdRyfH.js`
- It was restored from:
  `backup_before_cleanup/index-DrTdRyfH.js.bak`
- The bad backup file `resources/app/dist/assets/index-DrTdRyfH.js.corrupt-20260514-checked` was deleted.
- All `__pycache__` directories were deleted.
- `resources/app/dist/assets/index-DrTdRyfH.js` was repaired after a license-status snippet introduced `SyntaxError: Unexpected number`; it now passes `node --check`.
- The JS bundle still has local modifications compared with Git, including disclaimer/localStorage behavior and asset-reference related changes. Do not revert them without checking with the user.
- Reconstructed backend `.py` files now exist for formerly `.pyc`-only modules under `resources/app/backend/models`, `routers`, and `services`.

## Important Fixes Already Made

- `resources/app/backend/routers/settings.py` was rewritten as clean ASCII source.
- `/api/settings` now returns `{ "settings": ... }`, matching the frontend expectation.
- Settings save logic now skips masked sensitive values correctly.
- Reconstructed backend route compatibility was fixed:
  - workflow list/create routes are `/api/workflows`, not `/api/workflows/`
  - checkpoint routes are `/api/workflows/{wf_id}/checkpoints/current` and `/api/workflows/{wf_id}/checkpoints/resolve`
- The frontend bundle's `function o1` license-status check was restored to the valid Git version after comparing the broken local snippet.
- Sensitive keys include:
  - `minimax_api_key`
  - `gemini_api_key`
  - `executor_api_key`
  - `reviewer_api_key`
  - `editor_ai_api_key`
  - `gpt_image_api_key`

## Git / Upload Policy

- Do not commit packaged runtime or Electron shell binaries.
- `.gitignore` excludes:
  - `runtime/`
  - `locales/`
  - `*.exe`
  - root Electron DLL/PAK files
  - `backup_before_cleanup/`
  - `__pycache__/`
  - corrupt/temp/log files
- The GitHub repo is for code rollback, not full installer archival.

## Known Risks

- Backend `.py` files reconstructed from `.pyc` compile and import successfully, and their OpenAPI route list matches the running backend. Treat them as recovered source, not guaranteed original source.
- Frontend source is not present; only the built JS/CSS bundle exists.
- `resources/app/skills/` is large because it contains fonts and templates.
- Several fonts are duplicated across LaTeX template folders. Do not delete them casually, because templates may rely on local relative paths.
- User data and possible secrets live under:
  `C:/Users/Swift/AppData/Roaming/MHAgent`
  Never upload that directory to GitHub.

## Useful Checks

Run from project root:

```powershell
git status --short --branch
node --check resources\app\dist\assets\index-DrTdRyfH.js
runtime\python\python.exe -m py_compile resources\app\backend\main.py resources\app\backend\routers\settings.py
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:18088/api/health
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:18088/api/settings
```

## Working Rule

- Before broad searching, read this file first.
- Prefer focused checks over scanning large generated bundles or documentation.
- Do not revert user changes unless explicitly asked.
- If updating project state, update this file in the same change.
