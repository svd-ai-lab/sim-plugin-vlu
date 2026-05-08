---
name: vlu
description: "Drive VirtualLab Unity through sim using a licensed installation and a user-provided vlu_sdk Python package."
---

# VLU Skill

Use this skill when working with VirtualLab Unity through `sim-plugin-vlu`.

## Requirements

- Use Python 3.13.
- Install the vendor-provided `vlu_sdk` wheel in the same environment as `sim`.
- Configure the VirtualLab Unity install root with `SIM_VLU_ROOT`, `VLU_ROOT`,
  `VIRTUAL_LAB_UNITY_ROOT`, or the SDK-created `config/install_path.ini`.

## Workflow

1. Check availability:
   ```powershell
   sim check vlu
   ```
2. Start or reuse a sim server, then connect:
   ```powershell
   sim connect --solver vlu --workspace <workspace>
   ```
3. Execute small Python snippets. The namespace includes:
   - `vlu_sdk`
   - `srv`
   - `workspace`
   - `_result`
4. Inspect after each meaningful step:
   ```powershell
   sim inspect session.summary
   sim inspect last.result
   ```
5. Disconnect when done:
   ```powershell
   sim disconnect
   ```

## Guidance

- Keep snippets explicit and small while the SDK is changing.
- Set `_result` to a JSON-serializable dict so agents can inspect progress.
- Call `sim inspect last.result` after actions that create, modify, export, or
  run project data.
- Reopen the native GUI when visual inspection of SDK-created or SDK-modified
  project files is needed.
