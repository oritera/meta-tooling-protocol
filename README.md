# MTP (Minimal Tool Protocol)

MTP 是代替并向下兼容 MCP 的 AI 基础设施解决方案。通过提供 Python 作为胶水语言 DSL，统一暴露所有基础设施。

**Python is all you need.**

## 特性

- **统一基础设施** - 通过 `infra.yaml` 统一管理 OpenAPI SDK、MCP 服务器、Python 模块和命令行工具
- **MCP 兼容** - 完全向下兼容 MCP 协议，可作为 MCP 服务器运行
- **Python DSL** - 使用 Python 作为统一的胶水语言，连接所有工具和服务
- **持久化执行** - 基于 IPython 的执行环境，支持跨调用的状态保持
- **多适配器** - 支持 FastAPI、MCP、Pydantic、LangChain 等多种适配器

---

## Quick Start

### 安装

```bash
pip install mtp
```

### Python SDK 使用

```python
from mtp import Instance

# 创建运行时实例
inst = Instance()

# 执行 Python 代码
out = inst.exec(code="x = 1 + 1\nresult = x")
print(out.result)  # 2

# 持久化上下文 - 变量跨执行保持
inst.exec(code="counter = 0")
out = inst.exec(code="counter += 1\nresult = counter")
print(out.result)  # 1
```

### CLI 使用

```bash
# 添加 MCP 服务器
mtp add github --env GITHUB_TOKEN=$GITHUB_TOKEN

# 添加 OpenAPI SDK
mtp add myapi --openapi https://api.example.com/openapi.json

# 列出已注册的工具
mtp list

# 启动 MCP 服务器
mtp mcp --aggregate

# 启动 REST API 服务
mtp api --host 0.0.0.0 --port 8000
```

### 注册自定义工具

```python
from mtp.core.docgen import namespace, toolset, tool

namespace("myapi")

@toolset("math")
class MathTools:
    """数学工具集"""

    @tool()
    def add(self, a: int, b: int) -> int:
        """两数相加"""
        return a + b

    @tool()
    def multiply(self, a: int, b: int) -> int:
        """两数相乘"""
        return a * b
```

---

## 文档导航

| 文档 | 描述 |
|------|------|
| [核心设计与实现](./docs/CORE_DESIGN.md) | 架构概览、核心抽象、数据模型、设计模式 |
| [SDK 使用指南](./docs/SDK_GUIDE.md) | Python SDK 的完整使用说明和 API 参考 |
| [CLI 使用指南](./docs/CLI_GUIDE.md) | 命令行工具的详细使用方法 |
| [最佳实践](./docs/BEST_PRACTICES.md) | 项目组织、性能优化、安全考虑、部署模式 |

---

## 核心概念

### 运行时实例 (Instance)

MTP 的核心执行环境，提供持久化的 Python 执行上下文：

```python
from mtp import Instance

inst = Instance()
inst.exec(code="data = [1, 2, 3]")
out = inst.exec(code="result = sum(data)")  # data 变量仍然存在
```

### 堆 (Heap)

全局键值存储，用于跨执行共享数据：

```python
from mtp import heap_set, heap_get

heap_set("config", {"debug": True})
config = heap_get("config")
```

### 工具注册

使用装饰器系统注册工具：

```python
@namespace("api")
@toolset("users")
class UserTools:
    @tool()
    def get_user(self, id: int) -> dict:
        """获取用户信息"""
        pass
```

### 适配器

将 MTP 适配为不同协议：

- **APIAdapter** - FastAPI REST API
- **MCPServer** - MCP 协议服务器
- **PydanticAdapter** - Pydantic 模型
- **LangchainAdapter** - LangChain 工具

---

## 配置文件

MTP 使用 `infra.yaml` 管理工具配置：

```yaml
config:
  default_generator: openapi

dependencies:
  - requests
  - pandas

sdks:
  - name: myapi
    source: https://api.example.com/openapi.json
    type: openapi

mcps:
  - name: github
    transport: stdio
    command: npx
    args: ["@modelcontextprotocol/server-github"]
    env:
      GITHUB_TOKEN: "${GITHUB_TOKEN}"

python:
  - name: mytools
    path: ./tools/mytools.py

cmd:
  - name: curl
    command: curl
    args: ["-s"]
```

---

## License

MIT
