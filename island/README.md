# Jarvis Island

React + TypeScript renders the assistant state, captions, action cards, vision previews, timers and media. The Tauri shell owns the transparent always-on-top window, tray menu and Python child process.

See the [project README](../README.md) for the complete setup. From this directory:

```powershell
npm ci
npm run dev          # browser UI only; start the Python core separately
npm run tauri dev    # native shell; starts the core automatically
npm run build       # TypeScript and production web build
```

The UI connects to `ws://127.0.0.1:8765`. The shell expects `.venv/Scripts/python.exe`, `core/`, model assets and voices in the project root. The current installer does not bundle the Python environment or model assets.
