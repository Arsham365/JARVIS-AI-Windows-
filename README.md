# JARVIS AI — Windows Desktop

Persian-first Windows desktop assistant with an offline speech-recognition workflow, a dark animated Qt interface, and allowlisted local commands.

See [README_FA.md](README_FA.md) for Persian setup, supported commands, privacy notes, model details, and build instructions.

The repository contains source code and a Windows build workflow. It does not contain a prebuilt EXE. GitHub Actions builds the installer on a Windows runner; the output is available in the workflow Artifacts. The installer is currently unsigned.

## Safety
There is no arbitrary CMD or PowerShell execution. Only predefined, limited commands are implemented.


## AI chat (new development)
Unknown local commands are routed to the OpenAI Responses API. The API key is stored using the Windows credential store via the `keyring` package; it is never written to the repository or plain-text settings. The default model is `gpt-6-luna`. Local allowlisted commands still work without an API key. The model cannot execute local system commands in this release. API access and any billing must be managed by a parent/guardian; ChatGPT subscriptions and API billing are separate.


## Version 0.4.0
- Adds free-form AI chat using the OpenAI Responses API.
- API keys are stored in Windows Credential Manager, not in source files or the repository.
- Adds a connection-test button in settings. The test makes one short API request and may incur a small usage charge.
- Default model: `gpt-6-luna`.
- Existing allowlisted local commands still work without an API key. The model cannot execute local system commands.
- User text for AI responses is sent to OpenAI; raw microphone audio is processed locally for speech recognition.
- The installer does not try to close running apps automatically. Close JARVIS before upgrading.
- API access and billing should be managed by a parent/guardian. ChatGPT subscription and API billing are separate.


## Hotfix 0.4.1
Fixes the startup ImportError by restoring the `AIWorker` class and adds a CI import smoke test for required AI classes before packaging.


## Version 0.5.0 — Motion, speech, and controlled file access
- Animated waveform and live visual indicators in the JARVIS interface.
- Choose an installed Windows TTS voice, with automatic preference for voices tagged Persian/Farsi when detected.
- Markdown and URL cleanup before local Windows TTS playback.
- AI response instructions prefer natural, grammatically correct, concise Persian for speech.
- File manager lists only a folder the user explicitly selects; it does not scan the whole drive or recurse into subfolders.
- Local read-only preview is limited to TXT, MD, CSV, LOG, and INI files up to 400 KB.
- New notes can be created only in Documents/JARVIS Workspace after confirmation. No file deletion or file execution is offered.
- System app launching is allowlisted (Explorer, Task Manager, Control Panel, Notepad, Calculator, Paint); no arbitrary CMD or PowerShell execution.
- File contents are never automatically sent to the AI service.
- Installed Windows voices may not pronounce Persian perfectly; flawless pronunciation is not guaranteed.


## Version 0.6.0 — Full desktop UI redesign
- New command-center layout with a dedicated right navigation rail, information header, compact reactor panel, and conversation workspace.
- Replaces the previous oversized blue orb and white chat area with a consistent dark visual system.
- Separate message bubbles for user, assistant, and system messages.
- Smaller reactor core with technical rings, orbit ticks, and animated audio spectrum.
- Live clock, microphone and AI connection indicators, and a new-conversation action.
- Preserves the existing AI chat, local voice input/output, and controlled file manager.


## Version 0.7.0 — UI and speech recognition upgrade
- New command-center layout, status cards, redesigned conversation panel, and compact animated core.
- Local Vosk recognition remains available as a private offline mode.
- Optional cloud transcription uses the current `gpt-transcribe` model for completed recordings.
- Cloud mode records up to 45 seconds and uploads only after the user presses Stop & Transcribe.
- Audio is not saved to disk; a temporary WAV payload is built in memory.
- Cloud transcription is off by default and requires explicit opt-in in Settings.
- API transcription billing is separate from ChatGPT subscriptions and should be managed by a parent/guardian.
- Recognition still depends on microphone quality, distance, noise, and accent; review the transcript before relying on important commands.


## Hotfix 0.7.1
Restores the microphone button and idle UI state after cloud transcription finishes, including success and error paths.


## Version 0.8.0 — full visual redesign
- Removes the oversized orb and full-height side rail; replaces them with a horizontal command bar and a conversation-first workspace.
- New graphite, warm-gold, and muted-violet palette; retires the previous neon-blue look.
- A horizontal animated audio spectrum replaces the central orb.
- The Qt chat area and its viewport now have an explicit dark background to prevent white rendering.
- Separate high-contrast message bubbles for user, JARVIS, and system messages.
- Status indicators clearly distinguish local Vosk, API-key availability, and cloud gpt-transcribe mode.
- Preserves speech, chat, file manager, and allowlisted local commands.


## Version 0.9.0 — app, game, and file launch fixes
- Parses Persian and English open/run/launch/play requests.
- Built-in Windows apps launch from a fixed allowlist using argument arrays; no user-supplied shell, CMD, or PowerShell commands are executed.
- Installed apps are discovered from Start Menu and Desktop shortcuts.
- Installed Steam games are discovered through local appmanifest files; Epic games through local launcher manifests and the Epic URI protocol.
- File lookup is limited to Desktop, Documents, Downloads, Pictures, Videos, Music, and a folder explicitly selected in the JARVIS file manager.
- Documents open with the Windows default app; executables and scripts are blocked from the document-opening path.
- Double-clicking a file in the file manager opens it with the default app; single-click preview remains local and limited.
- Ambiguous or missing matches are reported; JARVIS does not guess and launch an unrelated item.
- Adds unit tests for command parsing, safe file opening, script blocking, and allowlisted app launch.
- Refines the UI with a dark navy, cyan, and violet palette, compact system monitor, and larger conversation canvas.


## Hotfix 0.9.1 — startup crash fix
- Fixes `AttributeError: 'JARVISWindow' object has no attribute '_launcher_extra_roots'`.
- Defines the callback as a real method on `JARVISWindow`; it returns the last folder explicitly selected by the user in the file manager.
- Adds startup-hook unit and smoke tests so the missing method is caught before packaging.
