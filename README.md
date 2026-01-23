# mtp

mtp 是一个最小可嵌入的 Python 运行时。它把 IPython 的执行能力封装成统一的工具接口，并提供四种适配方式：
MCP、HTTP API、Pydantic 工具、LangChain 工具。它还内置一个 Infra 子系统，用于从 OpenAPI/gRPC 生成内部 SDK，
并自动生成多层级文档。

## 目录

- [Quickstart](#quickstart)
- [安装与可选依赖](#安装与可选依赖)
- [概念与运行机制](#概念与运行机制)
- [SDK 使用](#sdk-使用)
- [MCP 作为运行时服务](#mcp-作为运行时服务)
- [API 作为 HTTP 服务](#api-作为-http-服务)
- [作为工具使用（Pydantic / LangChain）](#作为工具使用pydantic--langchain)
- [CLI 使用](#cli-使用)
- [Infra（内部 SDK 与文档）](#infra内部-sdk-与文档)

## Quickstart

最小运行示例（Python 内嵌执行）：

```python
from mtp import Instance

instance = Instance()
output = instance.exec(code="result = {'ok': True}")
print(output.result)
```

最小 MCP stdio 服务：

```bash
mtp mcp --transport stdio
```

最小 HTTP API 服务：

```bash
mtp api --host 127.0.0.1 --port 8000 
```

## 安装与可选依赖

基础安装：

```bash
pip install mtp
```

可选依赖（按需安装）：

```bash
pip install "mtp[mcp]"
pip install "mtp[api]"
pip install "mtp[langchain]"
```

## 概念与运行机制

### 运行时与实例

- `Instance` 是一个轻量执行容器，内部使用 IPython 执行代码。
- `newinstance` 会创建一个新实例；`closeinstance` 释放实例并清理锁。
- `ensure_instance` 会返回当前实例或自动创建。

### 输入输出模型

- `BlockingInput`:
  - `code`: Python 代码字符串。
  - `timeout`: 仅作为上层传入的执行提示，运行时目前不强制中断。
  - `notebook_path`: 可选，指定后将执行记录写入 `.ipynb`。
- `BlockingOutput`:
  - `stdout`, `stderr`
  - `result`: 取 `result` 变量的值。
  - `traceback`: 结构化异常，便于机器消费。


### Notebook 输出

当提供 `notebook_path` 时：

- 每次执行会把 `stdout/stderr/result/traceback` 写入 `.ipynb`；
- 适合离线调试、审计与可复现记录。

## SDK 使用

核心对象可直接导入：

```python
from mtp import (
    Instance,
    BlockingInput,
    BlockingOutput,
    get_global_heap,
)
```

示例：结构化输入输出与异常处理：

```python
from mtp import Instance, BlockingInput

instance = Instance()
req = BlockingInput(code="raise ValueError('boom')")
out = instance.exec(code=req.code)
if out.traceback:
    print(out.traceback.to_string())
```

### 注册自定义函数到 registry

当你有自定义函数并希望它们出现在 MTP 的文档体系中，可使用 docgen 的手动注册接口：

```python
from mtp.core.docgen import namespace, toolset, tool

namespace("my_app")

@toolset("utils")
class Utils:
    """Utility helpers."""

    @tool()
    def hello(self, name: str) -> str:
        """Return a greeting.

        Examples:
            result = hello("world")
        """
        return f"hello {name}"
```

注册后可通过 `help_doc("my_app.utils.hello")` 或 `docs(namespace="my_app", generator="manual")` 获取文档。

## MCP 作为运行时服务

### 适用场景

- 作为 Claude Code / MCP Runtime
- 支持 stdio 与 HTTP 两种传输

### 启动

```bash
mtp mcp --transport stdio
```

```bash
mtp mcp --transport http --host 127.0.0.1 --port 8000 --path /mtp
```

### 可用工具

- `exec`: 执行 Python 代码
- `newinstance`: 创建新实例
- `closeinstance`: 关闭当前实例并释放锁
- `help`: 获取使用提示与工具列表

### Claude Code 示例

```json
{
  "mcpServers": {
    "mtp": {
      "command": "mtp",
      "args": ["mcp", "--transport", "stdio"]
    }
  }
}
```

Claude CLI 快速接入：

```bash
claude mcp add --transport stdio mtp -- "mtp mcp --transport stdio"
```

## API 作为 HTTP 服务

`APIAdapter().app()` 返回 FastAPI 应用，默认端点如下：

- `POST /mtp`
- `POST /mtp/newinstance`
- `POST /mtp/closeinstance`
- `GET /mtp/help`

CLI 启动：

```bash
mtp api --host 127.0.0.1 --port 8000 --path /mtp
```

HTTP 请求示例：

```bash
curl -X POST "http://127.0.0.1:8000/mtp" \
  -H "Content-Type: application/json" \
  -d "{\"code\":\"result = {'ok': True}\"}"
```

## 作为工具使用（Pydantic / LangChain）

### Pydantic 工具

`PydanticAdapter` 适合接入 `pydantic_ai` 的 FunctionToolset。

```bash
pip install pydantic-ai
```

```python
from pydantic_ai import FunctionToolset
from mtp import PydanticAdapter, Instance

tool = PydanticAdapter(Instance()).tool()
toolset = FunctionToolset(tools=[tool])
```

示例：`src/mtp/examples/pydantic_adapter.py`

### LangChain 工具

```python
from mtp import LangchainAdapter

tool = LangchainAdapter().tool()
result = tool.invoke({"code": "result = 10 * 2", "timeout": 5})
print(result)
```

示例：`src/mtp/examples/langchain_adapter.py`

## CLI 使用

### 基础命令

```bash
mtp add playwright
mtp add --openapi cyberhub --source ./swagger.json
mtp add --python ./tools/my_tools.py
mtp add --cmd "echo hello"
mtp install
mtp pip install httpx
mtp list
mtp remove cyberhub
mtp doc --namespace cyberhub
mtp doc --namespace playwright
mtp mcp --transport stdio
mtp api --host 127.0.0.1 --port 8000 --path /mtp
```

`mtp add` 默认从 MCP registry 添加；使用 `--python`、`--openapi` 或 `--cmd` 切换类型。
`mtp install` 默认基于 `infra.yaml` 进行初始化；需要手动安装 pip 包时使用 `mtp pip install ...`。
`mtp list` 输出所有 infra（SDK/MCP/Python/Cmd），一行一条。
`mtp remove <name>` 按 name 删除 infra（如命中 SDK 会清理生成产物）。

### Infra 使用场景示例

```bash
mtp add --openapi cyberhub --type openapi --source cyberhub.json --force
mtp doc --namespace cyberhub
```

### Infra 命令

```bash
mtp add --openapi cyberhub --source ./swagger.json
mtp doc --namespace cyberhub --output ./docs/cyberhub.md
mtp doc --namespace playwright --output ./docs/playwright.md
mtp list
mtp remove cyberhub
```

### Infra 管理（按 name）

- `mtp list`: 列出所有 infra 条目（SDK/MCP/Python/Cmd）。
- `mtp remove <name>`: 删除指定条目；如为 SDK 会移除生成产物。
- `mtp remove <name> --keep-sources`: 仅移除注册项，保留 SDK 缓存 sources 与生成配置。

## Infra（内部 SDK 与文档）

Infra 负责管理内部 SDK：

- 输入：OpenAPI 或 gRPC (`.proto`) 规范
- 输出：基于内部生成器的 Python SDK（默认保存到 `~/.mtp/sdks/<name>`）
- 注册：`infra.yaml` 记录 SDK 元信息（默认在 `~/.mtp/infra.yaml`）
- 文档：`mtp doc` 自动生成 SDK 文档层级

同时支持 MCP 作为 infra 来源，可通过 MCP registry 快速注册并生成 MCP 工具文档；`mtp doc` 会自动识别类型。


### infra.yaml 示例

```yaml
sdks:
  - name: cyberhub
    source: ./swagger.json
    type: openapi
mcps:
  - name: playwright
    transport: stdio
    command: npx
    args:
      - "@dinesh-nalla-se/playwright-mcp"
python:
  my_tools: ./tools/my_tools.py
  batch:
    path: ./tools/batch.py
    module: my_pkg.batch
cmd:
  hello: "echo hello"
  git:
    command: "git status"
    shell: true
dependencies:
  - httpx
  - pydantic
```

说明：`mtp add --python` 的相对路径会以当前目录为基准解析。`python` 与 `cmd` 支持使用 dict 形式定义别名。
默认使用 `~/.mtp/infra.yaml`，可以通过 `--infra /path/to/infra.yaml` 指定其他位置。
`dependencies` 会在 `mtp install` 时安装到 mtp venv。

### 生成流程概览

1) `mtp add --openapi` 拉取/复制 spec 到 `~/.mtp/infra/sources`
2) 写入生成器配置与 generators.yml
3) 调用 SDK 生成器生成 SDK
4) 更新 `infra.yaml`

