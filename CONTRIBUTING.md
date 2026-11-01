# Contributing to Jarvis

Open an issue describing the problem or proposed behavior before starting a large change. Small fixes and documentation improvements can go straight to a pull request.

1. Fork the repository and create a focused branch.
2. Follow the setup in [README.md](README.md).
3. Keep changes scoped and explain the user-visible result.
4. Run the checks described below and include the results in your pull request.

Run `.venv/Scripts/python -m pytest tests -q` and `npm ci` / `npm run build` inside `island/`. Native shell changes also need a Windows `npm run tauri build -- --no-bundle` check. Tests do not replace a manual microphone, speaker and desktop check.

Never commit local configuration, recordings, model weights, pairing secrets, signing keys or generated build directories. Use synthetic examples in reports and screenshots.

By submitting a contribution, you agree to license your contribution under the repository MIT license. Third-party assets retain their own licenses.
