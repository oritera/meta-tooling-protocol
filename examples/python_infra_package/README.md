# Python Infra Package Example

This example shows how to organize a multi-file Python infra as a package.

## Layout

```
examples/python_infra_package/
  infra.yaml
  mytools/
    __init__.py
    math.py
    text.py
```

## How it works

- `mytools` is a Python package (has `__init__.py`).
- `__init__.py` calls `namespace("mytools_example")` and imports submodules so their toolsets register.
- Each submodule defines a `@toolset` class with `@tool` methods.

## Run it

From `examples/python_infra_package/`, point `MTP_INFRA` at the example `infra.yaml`.

PowerShell:

```
$env:MTP_INFRA = (Resolve-Path .\infra.yaml)
python -c "from mtp.tools import mytools_example; print(mytools_example.math.add(a=2, b=3)); print(mytools_example.text.upper(value='hello'))"
```

Bash:

```
export MTP_INFRA=$(pwd)/infra.yaml
python -c "from mtp.tools import mytools_example; print(mytools_example.math.add(a=2, b=3)); print(mytools_example.text.upper(value='hello'))"
```

## Notes

- For multi-file tools, always use a package directory with `__init__.py`.
- Use a unique `module` name in `infra.yaml` (here: `mtp_dynamic.mytools_example`) to avoid module cache collisions.
- Keep `namespace(...)` in `__init__.py` so all submodules share the same namespace.
