# Helpie v__VERSION__

## Download

| File | Size | SHA-256 |
|---|---|---|
| `__SETUP_NAME__` | __SETUP_SIZE__ B | `__SETUP_SHA__` |
| `__PORTABLE_NAME__` | __PORTABLE_SIZE__ B | `__PORTABLE_SHA__` |
| `__SOURCE_NAME__` (source) | __SOURCE_SIZE__ B | `__SOURCE_SHA__` |

**Installer:** download `__SETUP_NAME__` and double-click it. No Python and no
administrator rights are needed.
**Portable:** download `__PORTABLE_NAME__`, extract anywhere, run `basla.bat`.

Verify a download with PowerShell:

```powershell
Get-FileHash .\__SETUP_NAME__ -Algorithm SHA256
```

## What changed

- Ask for a screen walkthrough in Turkish or English. Next step checks a new frame, and guidance pauses when the foreground window changes.
- Improved local Ollama equation answers, underline placement and readability. Underlined text can track horizontal and vertical scrolling when it remains visually identifiable.
- Updated the companion heartbeat, thinking dots, click ripple and visual note styling.
- Added local read-only button inspection for a selected window. Cross-app typing and clicking remain outside this release.

Live PDF walkthroughs and mixed-DPI behavior still need desktop validation.