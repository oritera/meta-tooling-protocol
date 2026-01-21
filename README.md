# tooling

tooling 是一个最小可嵌入的 Python 运行时。它把 IPython 的执行能力封装成统一的工具接口，并提供四种适配方式：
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
- [最佳实践](#最佳实践)

## Quickstart

最小运行示例（Python 内嵌执行）：

```python
from tooling import Instance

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
mtp api --host 127.0.0.1 --port 8000 --path /meta_tooling
```

## 安装与可选依赖

基础安装：

```bash
pip install tooling
```

可选依赖（按需安装）：

```bash
pip install "tooling[mcp]"
pip install "tooling[api]"
pip install "tooling[langchain]"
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

### 全局 heap 与锁

- `heap` 是跨实例共享的全局字典（默认绑定到 `_global_heap`）。
- 内建函数：`heap_get/heap_set/heap_delete/heap_keys/heap_clear`。
- 并发控制：
  - `heap_lock(key)` / `heap_try_lock(key)` / `heap_release(key)`
  - `heap_get(key, lock=True)` 可直接加锁访问

### Notebook 输出

当提供 `notebook_path` 时：

- 每次执行会把 `stdout/stderr/result/traceback` 写入 `.ipynb`；
- 适合离线调试、审计与可复现记录。

## SDK 使用

核心对象可直接导入：

```python
from tooling import (
    Instance,
    BlockingInput,
    BlockingOutput,
    get_global_heap,
)
```

示例：结构化输入输出与异常处理：

```python
from tooling import Instance, BlockingInput

instance = Instance()
req = BlockingInput(code="raise ValueError('boom')")
out = instance.exec(code=req.code)
if out.traceback:
    print(out.traceback.to_string())
```

### 注册自定义函数到 registry

当你有自定义函数并希望它们出现在 MTP 的文档体系中，可使用 docgen 的手动注册接口：

```python
from tooling.core.docgen import namespace, toolset, tool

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
mtp mcp --transport http --host 127.0.0.1 --port 8000 --path /meta_tooling
```

### 可用工具

- `exec`: 执行 Python 代码
- `newinstance`: 创建新实例
- `closeinstance`: 关闭当前实例并释放锁
- `help`: 获取使用提示与工具列表

### Claude Code 示例

参考：`src/tooling/examples/CLAUDE_CODE_META_TOOLING.md`

```json
{
  "mcpServers": {
    "meta_tooling": {
      "command": "python",
      "args": ["-m", "tooling.examples.mcp_tooling", "--transport", "stdio"]
    }
  }
}
```

Claude CLI 快速接入：

```bash
claude mcp add --transport stdio tooling -- "mtp mcp --transport stdio"
```

## API 作为 HTTP 服务

`APITooling().app()` 返回 FastAPI 应用，默认端点如下：

- `POST /meta_tooling`
- `POST /meta_tooling/newinstance`
- `POST /meta_tooling/closeinstance`
- `GET /meta_tooling/help`

CLI 启动：

```bash
mtp api --host 127.0.0.1 --port 8000 --path /meta_tooling
```

HTTP 请求示例：

```bash
curl -X POST "http://127.0.0.1:8000/meta_tooling" \
  -H "Content-Type: application/json" \
  -d "{\"code\":\"result = {'ok': True}\"}"
```

## 作为工具使用（Pydantic / LangChain）

### Pydantic 工具

`PydanticTooling` 适合接入 `pydantic_ai` 的 FunctionToolset。

```bash
pip install pydantic-ai
```

```python
from pydantic_ai import FunctionToolset
from tooling import PydanticTooling, Instance

tool = PydanticTooling(Instance()).tool()
toolset = FunctionToolset(tools=[tool])
```

示例：`src/tooling/examples/pydantic_tooling.py`

### LangChain 工具

```python
from tooling import LangchainTooling

tool = LangchainTooling().tool()
result = tool.invoke({"code": "result = 10 * 2", "timeout": 5})
print(result)
```

示例：`src/tooling/examples/langchain_tooling.py`

## CLI 使用

### 基础命令

```bash
mtp add playwright
mtp add -g playwright
mtp mcp --transport stdio
mtp api --host 127.0.0.1 --port 8000 --path /meta_tooling
```

`mtp add` 会创建或复用一个 mtp venv（默认 `.venv`，或 `-g` 使用全局 `~/.tooling/.venv`）。

### Infra 使用场景示例

```bash
mtp infra add petstore --type openapi --source petstore.json --force
mtp infra doc --namespace petstore
```

### Infra 命令

```bash
mtp infra add petstore --source ./swagger.json
mtp infra list
mtp infra doc --namespace petstore --output ./docs/petstore.md
```

## Infra（内部 SDK 与文档）

Infra 负责管理内部 SDK：

- 输入：OpenAPI 或 gRPC (`.proto`) 规范
- 输出：基于 Fern 的 Python SDK（位于项目根目录的同名文件夹）
- 注册：`infra.yaml` 记录 SDK 元信息
- 文档：`mtp infra doc` 自动生成 SDK 文档层级


### infra.yaml 示例

```yaml
sdks:
  - name: petstore
    source: ./swagger.json
    type: openapi
```

### 生成流程概览

1) `mtp infra add` 拉取/复制 spec 到 `.aide-infra/sources`
2) 写入 Fern 配置与 generators.yml
3) 调用 `fern generate` 生成 SDK
4) 更新 `infra.yaml`

## 最佳实践

- 明确设置 `result`：运行完成后请将最终结果写入 `result` 变量。
- 需要复现记录时传 `notebook_path`，自动生成 `.ipynb`。
- 用 `heap_*` 进行跨调用共享；高并发时使用锁。
- 需要彻底清理状态时调用 `heap_clear()` 并配合 `newinstance`。
- 只使用可靠的执行入口（MCP/HTTP/Tool），不要直接拼接任意字符串执行。

## 参考与示例

- `src/tooling/examples/README.md`
- `src/tooling/examples/mcp_tooling.py`
- `src/tooling/examples/api_tooling.py`
- `src/tooling/examples/pydantic_tooling.py`
- `src/tooling/examples/langchain_tooling.py`
