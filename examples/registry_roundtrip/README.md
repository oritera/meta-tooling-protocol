# Registry Remote Roundtrip Example

This example performs a **full remote registry roundtrip** using Git:

1) Add a registry
2) Create a local `mtp.yaml`
3) `mtp push` to the registry
4) Remove local cache
5) `mtp add` to pull it back

## Prerequisites

- Git is installed and configured
- You have **push** access to the registry repo
- `mtp` is available in PATH

## Environment variables

- `MTP_REGISTRY_REMOTE` (required for your repo)
  - Example: `https://github.com/intent-engineering/registry`
- `MTP_REGISTRY_NAMESPACE` (optional)
  - If not set, a random namespace is generated

## Run

PowerShell:

```
$env:MTP_REGISTRY_REMOTE = "https://github.com/intent-engineering/registry"
$env:MTP_REGISTRY_NAMESPACE = "remote_demo"
python .\run.py
```

Bash:

```
export MTP_REGISTRY_REMOTE=https://github.com/intent-engineering/registry
export MTP_REGISTRY_NAMESPACE=remote_demo
python ./run.py
```

## Notes

- The script writes to `~/.mtp/infra/<namespace>`.
- It uses only the git CLI (no extra git wrappers).
- If push fails, make sure your git credentials are configured (e.g. token/SSH).
