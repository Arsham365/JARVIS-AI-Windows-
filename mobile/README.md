# JARVIS Mobile — Android Preview

This is the first Android companion scaffold for the existing Windows JARVIS project.

Included:
- Persian RTL mobile command-center UI.
- Device speech recognition using the speech service installed on the Android phone.
- Android text-to-speech with Persian locale when the device has the voice data.
- Launch a small allowlist of installed apps (Chrome, YouTube, Telegram, Maps).
- Pick a document through Android's system document picker.
- Open the native phone dialer with a number; the user confirms the actual call in the dialer.

Not included yet:
- Cloud AI chat backend.
- Windows-to-phone remote control or device pairing.
- Always-on wake word or hidden microphone recording.
- Reading or uploading picked document contents.
- Direct background phone calls.

The cloud API key must never be embedded in the APK. The production Android release must be signed with a release key stored by the project owner. The first artifact from CI is a debug APK for private testing only.

See docs/MOBILE_ROADMAP_FA.md for the staged product plan.
