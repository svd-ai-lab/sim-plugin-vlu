# sim-plugin-vlu

`sim-plugin-vlu` is a sim driver plugin for VirtualLab Unity automation through
a user-provided `vlu_sdk` Python package.

This plugin does not include VirtualLab Unity, `vlu_sdk`, examples from private
SDK documentation, or any license material. Use it only with a licensed
VirtualLab Unity installation and a `vlu_sdk` wheel supplied through the
appropriate vendor or partner channel.

## Install

Python 3.13 is required because the current vendor SDK targets Python 3.13.

```powershell
uv python pin 3.13
uv add sim-cli-core "sim-plugin-vlu @ https://github.com/svd-ai-lab/sim-plugin-vlu/releases/download/v0.1.0/sim_plugin_vlu-0.1.0-py3-none-any.whl"
uv run sim plugin sync-skills --target .agents/skills --copy
uv run sim check vlu
uv run sim plugin doctor vlu --deep
```

Install the vendor-provided `vlu_sdk` wheel in the same Python environment as
`sim` before opening a live VLU session:

```powershell
uv add C:\path\to\vlu_sdk-1.0.0-py3-none-any.whl
```

## Configure

Point the plugin at the VirtualLab Unity install root by setting one of:

- `SIM_VLU_ROOT`
- `VLU_ROOT`
- `VIRTUAL_LAB_UNITY_ROOT`

The root should be the directory that contains the VirtualLab Unity executable.
If no environment variable is set, the driver also checks
`config/install_path.ini` in the current working directory.

## Use

```powershell
uv run sim check vlu
uv run sim serve
uv run sim connect --solver vlu --workspace C:\path\to\workspace
uv run sim exec --label smoke "print('connected to vlu'); _result = {'ok': True}"
uv run sim inspect last.result
uv run sim disconnect
```

`sim exec` snippets receive these names:

- `vlu_sdk`: imported vendor SDK module
- `srv`: active `BackEndService` instance
- `workspace`: session workspace path as a string
- `_result`: set this to a JSON-serializable value for `sim inspect last.result`

## Public Scope

The first release is intentionally thin. It provides a persistent SDK session
and a small inspect surface, but it does not expose high-level optical or
coating helper APIs. Those should be added only after real workflows prove a
stable abstraction.
