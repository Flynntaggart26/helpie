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

- Stream text responses and improve speech synchronization for informational requests.
- Add optional local Ollama startup and vision model selection.
- Improve visual notes, 2D and 3D diagrams, screen selection, and desktop action verification.
- Improve settings access, chat recovery, data persistence, and update verification.

Real microphone, desktop automation, installer upgrades and model performance still need broader Windows validation.