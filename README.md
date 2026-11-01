<div align="center">

<img src="docs/assets/hero.svg" alt="Jarvis — a voice interface for your Windows desktop" width="100%" />

[![CI](https://github.com/xarmaq/Jarvis/actions/workflows/ci.yml/badge.svg)](https://github.com/xarmaq/Jarvis/actions/workflows/ci.yml)
![Windows](https://img.shields.io/badge/Windows-11-0078D4?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Tauri](https://img.shields.io/badge/Tauri-2-24C8D8?logo=tauri&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-A78BFA)](LICENSE)

**Speak. Let the desktop respond.**

A local Windows voice assistant with Russian and English speech, desktop automation, screen understanding and a floating dynamic island.

[Capabilities](#capabilities) · [Components](#components) · [Setup](#setup) · [Development](#development)

</div>

## Overview

Jarvis connects a Python voice and automation engine to a React interface inside a transparent Tauri window. It listens for a wake word or `Ctrl+Space`, transcribes the request, selects tools and speaks a short reply. The island shows captions, actions and live activities as the work happens.

**Status: experimental developer project.** Setup requires local models and voice references. The repository contains source code, not a self-contained installer. Windows-specific automation and CUDA speech synthesis are part of the current implementation.

## Capabilities

| Area | What is implemented |
| --- | --- |
| Voice | Russian / English wake words, Silero VAD, adaptive end-of-turn detection, GigaAM transcription and streamed Qwen3-TTS voice synthesis |
| Desktop | Open and focus apps, manage windows, type text, press keys, adjust volume and brightness, control media and create timers |
| Screen understanding | UI Automation, Windows OCR, screenshots and model-based visual grounding |
| Browser | Chromium DevTools integration for page text and interaction; app aliases are configurable |
| Messaging | Desktop messenger actions for opening, reading and sending chats through the UI |
| Island | Listening/thinking/speaking states, live captions, tool cards, vision previews, timers and media |

## Components

<img src="docs/assets/architecture.svg" alt="Jarvis component flow: audio input, speech recognition, local agent, desktop tools and speech output; state streams to the island" width="100%" />

| Component | Responsibility |
| --- | --- |
| [`core/ears.py`](core/ears.py), [`core/turn.py`](core/turn.py) | Microphone, wake detection, voice activity and turn completion |
| [`core/stt.py`](core/stt.py), [`core/resolve.py`](core/resolve.py) | Transcription, wake-word cleanup and name matching |
| [`core/brain.py`](core/brain.py), [`core/reflexes.py`](core/reflexes.py) | Ollama agent, tool calls and direct command shortcuts |
| [`core/hands.py`](core/hands.py), [`core/browser.py`](core/browser.py) | Windows actions and browser integration |
| [`core/eyes.py`](core/eyes.py), [`core/grounding.py`](core/grounding.py) | UI tree, OCR, screenshots and visual target resolution |
| [`core/mouth.py`](core/mouth.py), [`core/activities.py`](core/activities.py) | Speech playback, timers and media activities |
| [`island/src/`](island/src/) | React UI and animation |
| [`island/src-tauri/`](island/src-tauri/) | Native window, tray, autostart and core process lifecycle |
| [`tests/`](tests/), [`scripts/`](scripts/) | Unit tests, diagnostics and local evaluation tools |

The illustrations above are explanatory vector artwork, not application screenshots.

## Setup

### 1. Prerequisites

- Windows 11, microphone and speakers.
- Python 3.12, Node.js 22+ with npm, Rust stable with the MSVC toolchain, Visual Studio C++ Build Tools and WebView2 for the native shell.
- Ollama installed and running locally.
- An NVIDIA GPU with a compatible CUDA-enabled PyTorch installation for the current TTS path. Memory use depends on the models you configure; a minimum VRAM requirement has not been established.

### 2. Python environment

Run from the repository root in PowerShell:

```powershell
git clone https://github.com/xarmaq/Jarvis.git
cd Jarvis
py -3.12 -m venv .venv
# Working environment uses PyTorch 2.11.0 with CUDA 12.8.
.venv\Scripts\python -m pip install torch==2.11.0 --index-url https://download.pytorch.org/whl/cu128
.venv\Scripts\python -m pip install -r requirements-dev.txt
```

The requirements record direct dependencies from the working environment; they are not a full transitive lockfile. A clean-machine installation has not yet been verified.

### 3. Local models and voices

The model names and paths live in [`core/config.py`](core/config.py). Pull the configured Ollama models:

```powershell
ollama pull qwen3.5:9b
ollama pull qwen3.6:35b-a3b
ollama pull ahmadwaqar/holo-3.1:4b
```

Prepare the following local assets; weights and voice samples are intentionally excluded from Git:

```text
models/
  vosk-model-small-ru-0.22/       # extracted Russian Vosk model
  vosk-model-small-en-us-0.15/   # extracted English Vosk model
  smart-turn-v3.2-cpu.onnx       # Smart Turn model expected by core/turn.py
voices/
  jarvis_ru.wav                 # reference audio you have permission to use
  jarvis_ru.txt                 # exact transcript of that audio
  jarvis_en.wav
  jarvis_en.txt
```

Obtain Vosk models from [Vosk](https://alphacephei.com/vosk/models) and the compatible Smart Turn ONNX asset from [Pipecat Smart Turn](https://huggingface.co/pipecat-ai/smart-turn-v3). GigaAM and Qwen3-TTS are loaded through their Python libraries and may download weights on first use. Model availability and licenses are separate from the source-code license. Do not substitute a different ONNX model without checking its input/output interface against `core/turn.py`.

Review app aliases (`Helium` / `AyuGram` by default), model options and voice paths before launch. The agent prompt also contains these app assumptions in `core/brain.py`. Browser DOM interaction requires a Chromium remote debugging endpoint; see `core/browser.py` for the configured port and launch behavior.

### 4. Launch

```powershell
cd island
npm ci
npm run tauri dev
```

The Tauri shell starts the Python core from the repository `.venv`, then connects over loopback WebSocket on port `8765`. Say “Jarvis” / “Джарвис” or press `Ctrl+Space`.

For browser-only UI development, start `.venv\Scripts\python core/main.py` from the root in one terminal and `npm run dev` inside `island/` in another. Do not start the core manually when using the native shell, which starts its own process.

## Configuration and local data

| Setting / path | Purpose |
| --- | --- |
| `core/config.py` | Models, aliases, hotkey, voice references and runtime options |
| `CONFIRM_DANGEROUS` | Defaults to `False` in the current source. Set to `True` to request spoken confirmation for the configured guarded tools |
| `logs/audio/` | Recent command audio and transcripts; recording is enabled by the current core |
| `cache/lexicon.json` | Learned application and messenger names |
| `logs/core.log` | Core output when launched through the shell |

Voice and model inference are designed to run locally after downloads, but browser actions and opened services can access the network. Desktop tools run with the user's permissions and can send messages, execute PowerShell and modify files. Inspect the tool implementations and configuration before enabling the assistant on your daily desktop. The confirmation flag is not a security sandbox.

## Development

```powershell
# From the repository root
.venv\Scripts\python -m pytest tests -q

# From island/
npm ci
npm run build
npm run tauri build -- --no-bundle
```

The GitHub Actions workflow runs the Python unit tests and the web build on Windows. Hardware-dependent microphone, GPU, model and UI automation behavior requires local validation. The Tauri installer does not currently bundle Python, voices or model weights; an installed shell falls back to `C:\jarvis` if it cannot find a project tree above its executable.

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md) for the workflow. Source code is available under the [MIT license](LICENSE). Model weights, voice references and third-party libraries retain their own terms. Jarvis is an independent project and is not affiliated with Marvel or Disney.
