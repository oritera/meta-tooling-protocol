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

## Usage

```
python run.py [REMOTE] [NAMESPACE]
```

- `REMOTE` — registry Git URL (default: `https://github.com/intent-engineering/registry`)
- `NAMESPACE` — namespace name (default: `remote_demo`)

## Run

PowerShell:

```
python .\run.py https://github.com/intent-engineering/registry remote_demo
```

Bash:

```
python ./run.py https://github.com/intent-engineering/registry remote_demo
```

## Notes

- The script writes to `~/.mtp/infra/<namespace>`.
- It uses only the git CLI (no extra git wrappers).
- If push fails, make sure your git credentials are configured (e.g. token/SSH).
