# JARVIS AI — Windows Desktop

Persian-first Windows desktop assistant with an offline speech-recognition workflow, a dark animated Qt interface, and allowlisted local commands.

See [README_FA.md](README_FA.md) for Persian setup, supported commands, privacy notes, model details, and build instructions.

The repository contains source code and a Windows build workflow. It does not contain a prebuilt EXE. GitHub Actions builds the installer on a Windows runner; the output is available in the workflow Artifacts. The installer is currently unsigned.

## Safety
There is no arbitrary CMD or PowerShell execution. Only predefined, limited commands are implemented.
