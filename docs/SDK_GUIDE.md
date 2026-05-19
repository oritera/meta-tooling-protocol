# MTP SDK 使用指南

本文档详细介绍如何使用 MTP Python SDK 进行开发。

## 目录

- [安装](#安装)
- [快速开始](#快速开始)
- [运行时实例](#运行时实例)
- [堆操作](#堆操作)
- [工具注册](#工具注册)
- [适配器使用](#适配器使用)
- [MCP 客户端](#mcp-客户端)
- [API 参考](#api-参考)

---

## 安装

### 基础安装

```bash
pip install mtp
```

### 可选依赖

```bash
# FastAPI 支持
pip install mtp[api]

# MCP 支持
pip install mtp[mcp]

# 全部安装
pip install mtp[api,mcp]
```

---

## 快速开始

### 基础代码执行

```python
from mtp.runtime import Instance, BlockingOutput

# 创建运行时实例
inst = Instance()

# 执行 Python 代码
out: BlockingOutput = inst.exec(code="x = 1 + 1\nx")
print(out.result)  # 输出: 2
print(out.stdout)  # 标准输出
print(out.stderr)  # 标准错误
```

### 持久化上下文

MTP 实例在多次执行之间保持状态：

```python
from mtp.runtime import Instance

inst = Instance()

# 第一次执行 - 定义变量
inst.exec(code="counter = 0")

# 第二次执行 - 变量仍然存在
out = inst.exec(code="counter += 1\ncounter")
print(out.result)  # 1

# 第三次执行
out = inst.exec(code="counter += 1\ncounter")
print(out.result)  # 2
```

### 返回最后表达式

MTP 使用最后表达式的值作为返回结果（IPython 语义）：

```python
from mtp.runtime import Instance

inst = Instance()

# 最后表达式的值会被返回
out = inst.exec(code="""
data = [1, 2, 3, 4, 5]
sum(data)
""")
print(out.result)  # 15

# 如果最后一行是语句（非表达式），返回 None
out = inst.exec(code="x = 10")
print(out.result)  # None
```

---

## 运行时实例

### 创建实例

```python
from mtp.runtime import Instance, new_instance, ensure_instance

# 方式 1: 直接创建
inst = Instance()

# 方式 2: 创建并注册一个显式实例 id
instance_id = new_instance()

# 方式 3: 在已绑定上下文中获取当前实例
inst = ensure_instance()
```

### 实例管理

```python
from mtp.runtime import (
    get_instance,
    set_instance,
    clear_instance,
    close_instance,
    list_registered_instances,
)

# 获取当前实例
inst = get_instance()

# 设置当前实例
set_instance(my_instance)

# 清除当前实例引用
clear_instance()

# 列出当前进程内已注册的所有 instance_id
ids = list_registered_instances()

# 按 id 关闭并释放实例资源
close_instance(instance_id)
```

### 注册内置函数

```python
from mtp.runtime import Instance

inst = Instance()

# 注册自定义内置函数
def my_helper(x):
    return x * 2

inst.register_builtin("double", my_helper)

# 在代码中使用
out = inst.exec(code="double(21)")
print(out.result)  # 42
```

### Notebook 持久化

```python
from mtp.runtime import Instance

inst = Instance()

# 设置 notebook 路径
inst.set_notebook_path("./session.ipynb")

# 执行的代码会保存到 notebook
inst.exec(code="import pandas as pd")
inst.exec(code="df = pd.DataFrame({'a': [1,2,3]})")
inst.exec(code="df.describe()")

# notebook 文件会自动更新
```

### 执行超时

```python
from mtp.runtime import Instance, BlockingInput

inst = Instance()

# 设置超时时间（秒）
out = inst.exec(code="import time; time.sleep(100)", timeout=5)
# 超时后会返回错误
```

---

## 堆操作

堆（Heap）是 MTP 提供的全局键值存储，用于跨执行共享数据。

### 基本操作

```python
from mtp.runtime import heap_set, heap_get, heap_keys, heap_delete, heap_clear

# 设置值
heap_set("user", {"name": "Alice", "age": 30})

# 获取值
user = heap_get("user")
print(user)  # {"name": "Alice", "age": 30}

# 获取值（带默认值）
value = heap_get("missing", default="default_value")

# 列出所有键
keys = heap_keys()
print(keys)  # ["user"]

# 删除键
heap_delete("user")

# 清空堆
heap_clear()
```

### 并发锁操作

```python
from mtp.runtime import heap_get, heap_set, heap_lock, heap_try_lock, heap_release

# 方式 1: 获取时锁定
value = heap_get("shared_data", lock=True)
# ... 处理数据 ...
heap_release("shared_data")

# 方式 2: 显式锁定
heap_lock("resource")  # 阻塞直到获取锁
# ... 独占访问 ...
heap_release("resource")

# 方式 3: 非阻塞尝试锁定
if heap_try_lock("resource"):
    # 获取锁成功
    # ... 处理 ...
    heap_release("resource")
else:
    # 锁已被占用
    print("Resource is busy")
```

### 在执行代码中使用堆

```python
from mtp.runtime import Instance, heap_set, heap_get

inst = Instance()

# 在主程序中设置
heap_set("config", {"debug": True})

# 在执行的代码中访问
out = inst.exec(code="""
from mtp.runtime import heap_get
config = heap_get("config")
config["debug"]
""")
print(out.result)  # True
```

---

## 工具注册

MTP 提供装饰器系统用于注册工具函数。

### 基本注册

```python
from mtp.core.docgen import namespace, toolset, tool

# 声明命名空间
namespace("myapi")

# 注册工具集
@toolset("math")
class MathTools:
    """数学工具集"""

    @tool()
    def add(self, a: int, b: int) -> int:
        """两数相加

        Args:
            a: 第一个数
            b: 第二个数

        Returns:
            两数之和
        """
        return a + b

    @tool()
    def multiply(self, a: int, b: int) -> int:
        """两数相乘"""
        return a * b
```

### 自定义工具名称和描述

```python
from mtp.core.docgen import namespace, toolset, tool

namespace("myapi")

@toolset("utils")
class UtilsTools:
    """实用工具集"""

    @tool(name="parse_json", desc="解析 JSON 字符串为 Python 对象")
    def parse(self, text: str) -> dict:
        import json
        return json.loads(text)

    @tool(name="format_date")
    def fmt_date(self, date: str, fmt: str = "%Y-%m-%d") -> str:
        """格式化日期字符串

        Args:
            date: ISO 格式日期
            fmt: 输出格式
        """
        from datetime import datetime
        return datetime.fromisoformat(date).strftime(fmt)
```

### 独立工具函数

```python
from mtp.core.docgen import namespace, tool

namespace("myapi")

@tool()
def standalone_tool(arg: str) -> str:
    """独立工具函数（不属于任何工具集）"""
    return arg.upper()
```

### 最简 @tool 用法（默认 namespace）

当不显式调用 `namespace(...)` 时，`@tool()` 会自动注册到默认命名空间 `default`，并以“模块名/文件名”为 toolset 名称。

```python
from mtp.core.docgen import tool

@tool()
def echo(value: str) -> str:
    return value

# 注册路径示例：
# default.<module_name>.echo
```

---

## 适配器使用

### FastAPI 适配器

```python
from mtp.adapters import APIAdapter
import uvicorn

# 创建适配器
adapter = APIAdapter()

# 获取 FastAPI 应用
app = adapter.app(path="/mtp")

# 运行服务
if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
```

**API 端点：**

- `POST /mtp/instances` - 创建显式运行时实例
- `GET /mtp/instances` - 列出当前进程内所有 instance_id
- `DELETE /mtp/instances/{instance_id}` - 关闭运行时实例
- `POST /mtp/python_exec` - 执行 Python 代码

**请求示例：**

```bash
curl -X POST http://localhost:8000/mtp/instances
curl http://localhost:8000/mtp/instances

curl -X POST http://localhost:8000/mtp/python_exec \
  -H "Content-Type: application/json" \
  -d '{"code": "1 + 1", "timeout": 30, "instance_id": "inst_123"}'
```

### MCP 服务器

```python
from mtp.adapters import MCPAdapter

# 基础服务器
server = MCPAdapter()
server.serve_stdio()  # stdio 模式

# HTTP 模式
server = MCPAdapter()
server.serve_http(host="0.0.0.0", port=8000, path="/mcp")
```

**聚合模式 - 暴露所有注册的工具：**

```python
from mtp.adapters import MCPAdapter

server = MCPAdapter(aggregate=True)
server.serve_stdio()
```

**过滤特定工具：**

```python
from mtp.adapters import MCPAdapter

# 只暴露特定命名空间
server = MCPAdapter(aggregate=True, namespace="myapi")

# 只暴露特定工具集
server = MCPAdapter(aggregate=True, namespace="myapi", toolset="math")

# 只暴露特定工具
server = MCPAdapter(aggregate=True, namespace="myapi", toolset="math", tool="add")
```

### Pydantic 适配器

```python
from mtp.adapters import PydanticAdapter

adapter = PydanticAdapter()
# 将工具转换为 Pydantic 模型用于验证
```

## MCP 客户端

MTP 提供 MCP 客户端用于调用外部 MCP 服务器。

### 同步调用

```python
from mtp.core.mcp_client import list_tools_sync, call_tool_sync
from mtp.infra.registry import McpInfra

# 定义 MCP 服务器
entry = McpInfra(
    type="mcp",
    name="github",
    transport="stdio",
    command="npx",
    args=["@modelcontextprotocol/server-github"],
    env={"GITHUB_TOKEN": "your_token"},
)

# 列出工具
tools = list_tools_sync(entry)
for t in tools:
    print(f"{t.name}: {t.description}")

# 调用工具
result = call_tool_sync(entry, "list_repos", {"owner": "anthropics"})
print(result.content)
```

### 异步调用

```python
import asyncio
from mtp.core.mcp_client import call_tool
from mtp.infra.registry import McpInfra

async def main():
    entry = McpInfra(
        type="mcp",
        name="github",
        transport="stdio",
        command="npx",
        args=["@modelcontextprotocol/server-github"],
    )

    result = await call_tool(entry, "list_repos", {"owner": "anthropics"})
    print(result.content)

asyncio.run(main())
```

---

## API 参考

### 核心类

| 类 | 描述 |
|---|---|
| `Instance` | 运行时实例，提供代码执行环境 |
| `BlockingInput` | 执行请求输入模型 |
| `BlockingOutput` | 执行结果输出模型 |
| `Traceback` | 结构化异常信息 |

### 实例管理函数

| 函数 | 描述 |
|---|---|
| `get_instance()` | 获取当前实例 |
| `set_instance(inst)` | 设置当前实例 |
| `clear_instance()` | 清除实例引用 |
| `ensure_instance()` | 获取当前绑定实例，不再隐式创建 |
| `new_instance()` | 创建并返回显式实例 id |
| `list_registered_instances()` | 列出当前进程内所有已注册 instance_id |
| `close_instance()` | 按实例 id 关闭并释放实例 |

### 堆操作函数

| 函数 | 描述 |
|---|---|
| `heap_get(key, default, lock)` | 获取值 |
| `heap_set(key, value)` | 设置值 |
| `heap_delete(key)` | 删除键 |
| `heap_keys()` | 列出所有键 |
| `heap_clear()` | 清空堆 |
| `heap_lock(key)` | 锁定键（阻塞） |
| `heap_try_lock(key)` | 尝试锁定键（非阻塞） |
| `heap_release(key)` | 释放锁 |

### 装饰器

| 装饰器 | 描述 |
|---|---|
| `@namespace(name)` | 注册命名空间 |
| `@toolset(name)` | 注册工具集 |
| `@tool(name, desc)` | 注册工具函数 |

### 适配器类

| 类 | 描述 |
|---|---|
| `APIAdapter` | FastAPI 适配器 |
| `MCPAdapter` | MCP 服务器适配器 |
| `PydanticAdapter` | Pydantic 适配器 |

