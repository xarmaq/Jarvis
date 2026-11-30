<img src="docs/assets/banner.png" alt="Jarvis: a local voice assistant for Windows" width="100%" />

<div align="center">

**Say "Jarvis", ask for something, and it does it on your PC: opens apps, finds things on screen, clicks, types, answers out loud.<br/>Speech recognition, the language models and the voice all run locally.**

[![CI](https://github.com/xarmaq/Jarvis/actions/workflows/ci.yml/badge.svg)](https://github.com/xarmaq/Jarvis/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-0B0B0E?style=flat-square&logo=python&logoColor=white)
![Tauri](https://img.shields.io/badge/Tauri-React-0B0B0E?style=flat-square&logo=tauri&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-local%20LLMs-0B0B0E?style=flat-square&logo=ollama&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-0B0B0E?style=flat-square)

<img src="docs/assets/listening.gif" alt="The island listening, with the voice orb reacting to the microphone" width="560" />

</div>

## What it is

Jarvis is a Python engine (ears, brain, hands, eyes, mouth) behind a "dynamic island": a transparent Tauri + React window at the top of the screen that shows what the assistant hears, which tools it is calling, what it sees and what it answers. It understands Russian and English and replies in the same language.

<img src="docs/assets/states.png" alt="Island states: listening, acting, seeing the screen, answering with a card" width="100%" />

<sub>Real UI, rendered from the island's built-in preview mode (`?demo=…`). The commands are in Russian: "set the volume to forty percent", "click Andrey's contact".</sub>

## Capabilities

| Area | What is implemented |
| --- | --- |
| Voice | Russian / English wake words, Silero VAD, adaptive end-of-turn detection, GigaAM transcription and streamed Qwen3-TTS voice synthesis |
| Desktop | Open and focus apps, manage windows, type text, press keys, adjust volume and brightness, control media and create timers |
| Screen understanding | UI Automation, Windows OCR, screenshots and model-based visual grounding |
| Browser | Chromium DevTools integration for page text and interaction; app aliases are configurable |
| Messaging | Desktop messenger actions for opening, reading and sending chats through the UI |
| Island | Listening/thinking/speaking states, live captions, tool cards, vision previews, timers and media |

## How a command flows

```mermaid
flowchart TD
    Mic([mic]) --> Wake["wake word<br/>Vosk"] --> VAD["Silero VAD"] --> Turn{"end of turn?<br/>Smart Turn + grammar"}
    Turn --> STT["GigaAM STT<br/>CPU, ~150 ms"]
    STT --> Reflex{"reflex?"}
    Reflex -- "yes, ~50 ms" --> Hands
    Reflex -- no --> Brain["Qwen 9B agent<br/>tool calls"]
    Brain -. "stalls or needs judgement" .-> Deep["Qwen 35B MoE"]
    Brain --> Hands["hands: apps, keys,<br/>windows, browser"]
    Brain --> Eyes["eyes: UIA, OCR,<br/>Holo 4B grounding"]
    Hands --> Mouth["Qwen3-TTS<br/>streamed voice"]
    Brain --> Mouth
    Mouth --> Island["Tauri island<br/>WebSocket"]
```

## Engineering decisions, with measurements

A voice assistant lives or dies on latency, so most choices here were made by measuring on my own commands and voice (scripts in [`scripts/`](scripts/)).

**Reflexes before the LLM.** Frequent, unambiguous commands ("volume 30", "open Telegram", "timer for 5 minutes") are parsed by a small grammar in [`core/reflexes.py`](core/reflexes.py) and executed in **~50 ms** instead of one or two LLM round trips. Anything compound or unknown falls through to the agent, so a reflex never has to be clever. Fixed replies are pre-rendered by the voice at boot, so they start instantly.

**Two models, routed.** With one-call skills, the 9B model gets compound app tasks right in **~1.5 s**; the 35B MoE gets the same answers in **8–12 s** ([`scripts/agent_eval.py`](scripts/agent_eval.py)). So the big model only handles requests that need judgement ("explain", "compare") and serves as the escalation when the fast one stalls ([`core/brain.py`](core/brain.py)).

**Speech recognition on the CPU, on purpose.** GigaAM multilingual reached **4.1 % WER at ~150 ms** on Jarvis commands, against **5.6 % at ~290 ms** for Whisper large-v3-turbo on the GPU ([`scripts/stt_compare.py`](scripts/stt_compare.py)). Running it on the CPU also frees ~2 GB of VRAM for the LLMs, which matters: when the GPU fills up, Windows silently spills video memory to RAM and everything on it gets 10–40× slower.

**End of turn: audio model + grammar.** A fixed silence threshold either cuts people off mid-sentence or makes every command wait. Smart Turn v3 judges from intonation, but on commands with a 600 ms pause in the middle it called 5 of 6 pauses "complete". [`core/turn.py`](core/turn.py) pairs it with a cheap check on the live caption: text that ends in a preposition, a conjunction or a verb still waiting for its object ("set a timer for…") is not finished, whatever the intonation says.

**Clicking what it sees.** For "click Andrey's contact", the UI Automation tree and OCR come first; when they are not enough, Holo 3.1 4B, a vision model trained for GUI element localisation, answers "where on this screenshot is the target" ([`core/grounding.py`](core/grounding.py)).

## Components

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

> [!NOTE]
> **Status: experimental developer project.** It runs on my machine (Windows 11, NVIDIA GPU). Setup needs local models and voice references; the repository is source code, not an installer.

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

## How I built it

I built Jarvis with AI coding agents and I'm open about that. The parts I owned were the ones you can't delegate: deciding what "fast enough" means for a voice assistant, writing the evaluation scripts, recording and measuring on my own voice and commands, picking models from those numbers (CPU speech recognition, the 9B/35B split, the turn detector plus grammar), and designing the island. The agents wrote a lot of the code against those decisions; I tested every change by actually talking to it.

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md) for the workflow. Source code is available under the [MIT license](LICENSE). Model weights, voice references and third-party libraries retain their own terms. Jarvis is an independent project and is not affiliated with Marvel or Disney.
