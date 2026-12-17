# JARVIS AI — Windows Desktop

Persian-first Windows desktop assistant with an offline speech-recognition workflow, a dark animated Qt interface, and allowlisted local commands.

See [README_FA.md](README_FA.md) for Persian setup, supported commands, privacy notes, model details, and build instructions.

The repository contains source code and a Windows build workflow. It does not contain a prebuilt EXE. GitHub Actions builds the installer on a Windows runner; the output is available in the workflow Artifacts. The installer is currently unsigned.

## Safety
There is no arbitrary CMD or PowerShell execution. Only predefined, limited commands are implemented.


## AI chat (new development)
Unknown local commands are routed to the OpenAI Responses API. The API key is stored using the Windows credential store via the `keyring` package; it is never written to the repository or plain-text settings. The default model is `gpt-6-luna`. Local allowlisted commands still work without an API key. The model cannot execute local system commands in this release. API access and any billing must be managed by a parent/guardian; ChatGPT subscriptions and API billing are separate.
