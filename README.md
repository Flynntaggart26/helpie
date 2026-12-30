# Helpie

**A screen-aware desktop assistant for Windows.**

Helpie brings chat, voice, visual explanations, notes and selected desktop actions into a Windows application. Use the main window to manage conversations and settings, or open the compact companion while working in another application.

Helpie is under active development. Some features depend on your selected AI model, Windows permissions and hardware. Model-generated answers and drawings can be inaccurate. Check important results before relying on them.

[Download the latest release](https://github.com/Flynntaggart26/helpie/releases/latest) · [Report an issue](https://github.com/Flynntaggart26/helpie/issues)

## What Helpie can do

| Area | Capabilities |
| --- | --- |
| Chat and voice | Type a question, use push-to-talk, review past conversations and choose a speech voice. Turkish and English requests are supported. |
| Screen assistance | With screen permissions enabled, ask about the visible screen or trace a closed loop around an area while using the companion. Helpie can send the relevant image to a vision-capable model. |
| Visual explanations | Display supported annotations, paper cards, 2D diagrams, graphs, formulas and schematic 3D scenes. Output depends on the model and the request. |
| Notes and reminders | Create and review notes and reminders. Paper cards can present visual answers on the desktop. |
| Desktop actions | Open supported apps and prepare selected actions. Some operations require review or confirmation. |
| AI providers | Configure Gemini, a local Ollama server, or an OpenAI-compatible endpoint such as OpenRouter or Groq. |

Screen capture, speech and desktop interaction can behave differently across systems. The release's real-world behavior should be verified on your own Windows setup.

## Installation

1. Open the [latest release](https://github.com/Flynntaggart26/helpie/releases/latest).
2. Download `Helpie_<version>_x64-setup.exe`.
3. Run the installer and open Helpie from the Start menu.

The installer includes the Python backend. A separate Python installation is not needed. Helpie uses the Microsoft Edge WebView2 runtime. If a window does not load, check that [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) is installed.

For a portable copy, download `Helpie_<version>_x64-portable.zip`, extract it and run `basla.bat` or `helpie.exe`. The portable and installed builds use the same Windows user data location unless configured otherwise.

Releases are built for 64-bit Windows. The project targets Windows 11. The installer is currently unsigned, so Windows may display an unknown-publisher warning. Download releases from this repository and review the release checksums before running an installer.

## Getting started

1. Open Helpie and go to **Settings → AI Providers**.
2. Select a provider and configure its model and credentials where needed.
3. Send a short text message to confirm the connection.
4. For screen questions, enable the relevant screen access options in Settings and use a model that accepts images.
5. For spoken interaction, select a microphone and voice, and allow microphone access in Windows.

### Companion shortcuts

| Shortcut | Action |
| --- | --- |
| Tap **Ctrl + H** | Open the desktop companion. |
| Hold **Ctrl + H**, then release | Speak to the companion. |
| Hold **Ctrl + Alt + Space**, then release | Alternative push-to-talk shortcut while the companion is open. |
| Tap **Ctrl** twice | Open the compact text chat. |
| **Ctrl + K** in the main window | Open Settings and focus its search. |

Shortcuts can conflict with other applications or Windows settings. If a shortcut does not respond, check that Helpie is running and that another application has not claimed it.

## Screen understanding

Screen access is off by default. In **Settings**, enable **Allow full chat to read your screen** for screen questions. For the desktop companion, also enable **Allow on-demand screen access in the Ctrl + H companion**.

In the companion, hold a talk shortcut and trace one closed loop around a single visible target. Then ask about it before releasing the shortcut. Helpie attempts to capture the selected area and send it with your request to the configured vision model. An explicit request such as “What is on my screen?” can request a screen image without a drawn selection.

The companion currently verifies the selected area against the active window and primary display. Selections may be rejected if the window changes, the area is covered or capture cannot be verified. Full-chat screen requests use the Windows capture picker.

An image sent to a cloud provider leaves your computer. A local Ollama endpoint processes it through the configured local server. Helpie does not need to save a selection image as a user file to send it for an answer. Text, notes and conversation history may be stored locally. Review provider privacy terms and avoid sharing sensitive content you do not intend to send.

## Configure an AI provider

### Ollama

Ollama runs models on your computer and does not require an API key for a local server.

1. Install and start [Ollama](https://ollama.com/download).
2. Download a model that fits your hardware. For example:

   ```powershell
   ollama pull qwen3-vl:8b
   ```

3. In Helpie, select **Settings → AI Providers → Active provider → Ollama (local)**.
4. In the **Ollama** settings page, set the server URL to `http://127.0.0.1:11434` and the model to `qwen3-vl:8b`, then save.
5. Use **Find installed models** to inspect the local list. Keep Ollama running while using the model.

Choose a vision-capable model for screen questions. Download size, memory use and response speed depend on the model and your hardware. Automatic local Ollama startup is optional.

### Gemini, OpenRouter and Groq

For Gemini, select its provider page and enter your own API key. For OpenRouter or Groq, use **Custom OpenAI** and enter the provider's base URL, API key and exact model ID.

| Provider | Base URL |
| --- | --- |
| OpenRouter | `https://openrouter.ai/api/v1` |
| Groq | `https://api.groq.com/openai/v1` |

Model availability, image support, pricing and rate limits vary by provider. Helpie does not turn a text-only model into a vision model. Check the provider's current model documentation before choosing one.

## Notes, drawings and actions

Helpie can open a desktop paper card for supported visual answers. Ask for a graph, diagram or schematic 3D model, or request an explanation of a selected screen region. Cards can include text and supported visual elements. Complex or unfamiliar subjects may produce incomplete or inaccurate drawings. A 3D function graph is not currently supported.

The companion can prepare certain desktop actions. Review the proposed action and its target before approving it. Use the visible stop control or **Esc** to cancel an active desktop task. Do not rely on an action having succeeded until you verify its result.

## Data and privacy

- Installed and portable builds normally store settings and history under `%APPDATA%\Helpie`.
- Saved provider credentials use Windows DPAPI. Never commit API keys, personal settings or conversation data to a repository.
- Screen capture requires the corresponding setting and a supported request. Cloud vision sends the selected image to the configured provider.
- Helpie can use network services for selected AI, speech and other features. Review settings and provider terms for the services you enable.
- Back up any important notes and data before uninstalling or changing builds.

## Troubleshooting

| Problem | What to check |
| --- | --- |
| Ollama cannot be reached | Start Ollama, check `http://127.0.0.1:11434`, select Ollama as the active provider and save the settings. |
| The model says it cannot see the screen | Check the active provider, model image support, screen permissions and whether the correct window or display was selected. |
| A drawn area is not captured | Keep the talk shortcut held, trace a single closed loop on the active primary display and check for a capture error. |
| No microphone input | Check the selected device and Windows microphone permissions. |
| No desktop card appears | Check whether Helpie reported that the card could not be opened and confirm the active conversation has not changed. |
| Responses are slow | Local model speed depends on CPU, GPU and available memory. Cloud speed also depends on the provider and network. |

## Development

Helpie uses a Tauri v2 Windows shell, a Python backend and a frontend written with HTML, CSS and JavaScript. The shell starts the backend locally and manages desktop windows.

```text
helpie.py       Python entry point
core/           assistant logic, providers, actions and local server
plugins/        bundled integrations
ui/             application frontend
src-tauri/      Windows desktop shell and installer configuration
tests/          automated tests
```

For a local backend setup:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

For silent development and testing, disable voice and automatic window opening:

```powershell
$env:HELPIE_NO_VOICE = "1"
$env:HELPIE_NO_BROWSER = "1"
$env:HELPIE_NO_HOTKEY = "1"
python helpie.py --hidden
```

Run automated checks:

```powershell
python -B -m unittest discover -s tests -v
Get-ChildItem tests/test_*.cjs | ForEach-Object {
    node $_.FullName
    if ($LASTEXITCODE -ne 0) { throw $_.Name }
}
cargo test --locked --manifest-path src-tauri/Cargo.toml
```

Tests may require the development dependencies, Windows capabilities or an interactive fixture. Read skipped-test output before treating a run as complete.

To create a Windows release build with the build dependencies installed:

```powershell
python build_sidecar.py
npx @tauri-apps/cli@2 build
```

Keep `VERSION`, `src-tauri/tauri.conf.json` and `src-tauri/Cargo.toml` synchronized. The GitHub release workflow builds the installer and archives when a version tag is pushed.

## Feedback

When reporting a problem, include the Helpie version, Windows version, selected provider and model, the steps you followed, and the exact error message. Remove API keys and private screen contents from logs or screenshots before sharing them.
