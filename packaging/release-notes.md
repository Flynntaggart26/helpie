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

Helpie checks the downloaded installer against the release SHA-256 before
starting it. The digest confirms agreement with the GitHub release record.
Installers are not currently signed, so a compromised release account could
also replace the published digest.

## What changed

- Hold Ctrl+H and trace a closed loop to select an area, then ask about it.
- Keep a closed selection while finishing speech and show capture failures.
- Send the selected region to the configured vision model for screen questions.
- Open a desktop paper card for selected-region answers and report failures.
- Request schematic 2D or 3D drawings based on the vision model description.
- Open text chat with a double Control tap and refresh pixel-styled buttons.

Screen capture, speech and model-generated drawings require real desktop validation. Drawing fidelity depends on the configured model.