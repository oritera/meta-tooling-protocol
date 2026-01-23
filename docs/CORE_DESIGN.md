# MTP 核心设计与实现

MTP (Minimal Tool Protocol) 是代替并向下兼容 MCP 的 AI 基础设施解决方案。通过提供 Python 作为胶水语言 DSL，统一暴露所有基础设施。**Python is all you need.**

本文档详细介绍其核心设计理念、架构和关键抽象。

## 目录

- [架构概览](#架构概览)
- [核心抽象](#核心抽象)
- [数据模型](#数据模型)
- [运行时系统](#运行时系统)
- [注册表系统](#注册表系统)
- [文档生成系统](#文档生成系统)
- [适配器层](#适配器层)

---

## 架构概览

MTP 采用分层架构设计，从上到下分为四层：

```
┌─────────────────────────────────────────────────────┐
│                    CLI Layer                         │
│              (mtp/cli/app.py)                       │
├─────────────────────────────────────────────────────┤
│                 Adapter Layer                        │
│  (APIAdapter, MCPServer, PydanticAdapter, etc.)     │
├─────────────────────────────────────────────────────┤
│                  Core Layer                          │
│  (Instance, Registry, DocGen, MCP Client)           │
├─────────────────────────────────────────────────────┤
│                Infrastructure Layer                  │
│  (SDK Generator, Python Tools, Cmd Tools)           │
└─────────────────────────────────────────────────────┘
```

### 设计原则

1. **MCP 兼容**: 完全向下兼容 MCP 协议，可无缝替代 MCP
2. **统一抽象**: 通过 `InfraRegistry` 统一管理多种工具类型
3. **Python DSL**: 使用 Python 作为胶水语言连接所有基础设施
4. **可扩展性**: 装饰器系统和适配器模式便于扩展
5. **持久化执行**: 基于 IPython 的持久化执行环境
6. **并发安全**: 使用 ContextVar 和锁机制保证线程安全

---

## 核心抽象

### 目录结构

```
mtp/
├── __init__.py              # 包入口，导出所有公共 API
├── api.py                   # FastAPI 适配器
├── mcp_server.py            # MCP 服务器实现
    ├── ai.py                    # Pydantic AI 示例
├── langchain.py             # LangChain 适配器
├── help.py                  # 帮助文档生成
├── cli/                     # CLI 命令行模块
│   ├── __init__.py
│   ├── app.py               # 主 CLI 入口 (typer)
│   ├── infra.py             # SDK 基础设施命令
│   └── utils.py             # CLI 工具函数
└── core/                    # 核心运行时模块
    ├── __init__.py          # 核心模块导出
    ├── io.py                # I/O 数据模型
    ├── runtime.py           # 运行时实例和堆管理
    ├── registry.py          # YAML 注册表管理
    ├── docgen.py            # 文档生成系统
    ├── mcp_client.py        # MCP 客户端实现
    ├── mcp_registry.py      # MCP 注册表客户端
    ├── python_tools.py      # Python 工具动态加载
    ├── venv.py              # 虚拟环境管理
    └── infra/               # 基础设施子模块
        ├── __init__.py
        ├── cmd.py           # 命令行工具
        ├── mcp.py           # MCP 基础设施
        ├── openapi.py       # OpenAPI 处理
        ├── python.py        # Python 工具处理
        └── registry.py      # 基础设施注册表
```

---

## 数据模型

### BlockingInput - 工具输入模型

```python
class BlockingInput(BaseModel):
    """工具输入模型 - 定义执行请求的结构"""
    code: str                           # 要执行的 Python 代码
    timeout: int = 30                   # 执行超时时间(秒)
    notebook_path: Optional[str]        # .ipynb 持久化路径
    instance_id: Optional[str]          # 运行时实例 ID
```

### BlockingOutput - 工具输出模型

```python
class BlockingOutput(BaseModel):
    """工具输出模型 - 定义执行结果的结构"""
    stdout: str = ""                    # 捕获的标准输出
    stderr: str = ""                    # 捕获的标准错误
    result: Optional[JsonValue]         # result 变量的值
    traceback: Optional[Traceback]      # 错误追踪信息
```

### Traceback - 结构化异常

```python
class Traceback(BaseModel):
    """结构化异常对象 - 提供详细的错误信息"""
    exc_type: str                       # 异常类型名
    exc_value: str                      # 异常消息
    frames: List[TracebackFrame]        # 调用栈帧列表

class TracebackFrame(BaseModel):
    """调用栈帧 - 单个栈帧信息"""
    filename: str                       # 文件名
    lineno: Optional[int]               # 行号
    name: str                           # 函数名
    line: Optional[str]                 # 代码行内容
```

---

## 运行时系统

### Instance - 核心执行环境

`Instance` 是 MTP 的核心类，提供持久化的 Python 执行环境：

```python
class Instance(BaseModel):
    """MTP 运行时实例 - 核心执行环境"""

    heap: Dict[str, Any]                # 共享堆存储
    builtins: Dict[str, Any]            # 内置函数
    notebook_path: Optional[str]        # Jupyter notebook 路径
    _shell: Optional[InteractiveShell]  # IPython shell 实例
    _notebook: Optional[Any]            # nbformat notebook
    _held_locks: set[str]               # 持有的锁集合
```

#### 核心方法

```python
def exec(self, *, code: str, builtins: Optional[Dict] = None) -> BlockingOutput:
    """执行 Python 代码并返回结果

    执行流程:
    1. 创建或复用 IPython shell
    2. 注入 builtins 到执行环境
    3. 执行代码并捕获输出
    4. 提取 result 变量的值
    5. 可选持久化到 notebook
    """

def register_builtin(self, name: str, value: Any) -> None:
    """注册内置函数到执行环境"""

def set_notebook_path(self, path: Optional[str]) -> None:
    """设置 notebook 持久化路径"""

def release_locks(self) -> None:
    """释放所有持有的锁"""
```

### 堆管理 (Heap Management)

MTP 提供全局堆管理函数，用于跨执行的数据共享：

```python
# 基本操作
def heap_get(key: str, default: Any = None, lock: bool = False) -> Any
def heap_set(key: str, value: Any) -> Any
def heap_delete(key: str) -> bool
def heap_keys() -> list[str]
def heap_clear() -> None

# 锁操作
def heap_lock(key: str) -> None        # 阻塞锁定
def heap_try_lock(key: str) -> bool    # 非阻塞尝试锁定
def heap_release(key: str) -> bool     # 释放锁
```

### 实例管理

```python
# 获取/设置当前实例
def get_instance() -> Optional[Instance]
def set_instance(instance: Instance) -> None
def clear_instance() -> None

# 实例工厂
def ensure_instance(instance: Optional[Instance] = None) -> Instance
def new_instance() -> Instance
def close_instance() -> None
```

### 数据流

```
用户代码 → BlockingInput → Instance.exec() → IPython Shell
                                    ↓
                            BlockingOutput ← 捕获输出
                                    ↓
                            (可选) Notebook 持久化
```

---

## 注册表系统

### InfraRegistry - 基础设施注册表

`InfraRegistry` 是统一管理所有工具类型的核心组件：

```python
class InfraRegistry(BaseModel):
    """基础设施注册表 - 管理所有工具类型"""
    config: InfraConfig                 # 全局配置
    dependencies: list[str]             # pip 依赖
    sdks: list[SdkEntry]               # OpenAPI/gRPC SDK
    mcps: list[McpEntry]               # MCP 服务器
    python: list[PythonEntry]          # Python 模块
    cmd: list[CmdEntry]                # 命令行工具
```

### 工具类型条目

#### SdkEntry - SDK 注册条目

```python
class SdkEntry(BaseModel):
    name: str                           # SDK 名称
    source: str                         # OpenAPI/gRPC 规范 URL
    type: str | None                    # "openapi" 或 "grpc"
    generator: str | None               # 生成器类型
```

#### McpEntry - MCP 服务器条目

```python
class McpEntry(BaseModel):
    name: str                           # 服务器名称
    transport: str                      # "stdio" 或 "streamable-http"
    command: str | None                 # stdio 命令
    args: list[str]                     # 命令参数
    env: dict[str, str]                 # 环境变量
    url: str | None                     # HTTP URL
    headers: dict[str, str]             # HTTP 头
    server: str | None                  # 服务器标识
    version: str | None                 # 版本
    description: str | None             # 描述
```

#### PythonEntry - Python 模块条目

```python
class PythonEntry(BaseModel):
    name: str                           # 模块名称
    path: str                           # 模块路径
    module: str | None                  # 模块导入名
    description: str | None             # 描述
```

#### CmdEntry - 命令行工具条目

```python
class CmdEntry(BaseModel):
    name: str                           # 工具名称
    command: str                        # 命令
    args: list[str]                     # 参数
    cwd: str | None                     # 工作目录
    env: dict[str, str]                 # 环境变量
    shell: bool = False                 # 是否使用 shell
    description: str | None             # 描述
```

### 注册表路径

| 路径 | 描述 |
|------|------|
| `~/.mtp/` | MTP 根目录 |
| `~/.mtp/infra.yaml` | 默认注册表配置 |
| `~/.mtp/sdks/` | 生成的 SDK 目录 |
| `~/.mtp/infra/sources/` | SDK 源文件缓存 |
| `~/.mtp/.venv/` | MTP 虚拟环境 |

---

## 文档生成系统

### 文档模型层次

```python
class DocModel(BaseModel):
    """文档模型 - 单个工具的文档"""
    description: str = ""
    signature: str = ""

class ToolModel(BaseModel):
    """工具模型"""
    name: str
    func: Any
    docmodel: DocModel

class ToolsetModel(BaseModel):
    """工具集模型"""
    name: str
    obj: type | None
    tools: dict[str, ToolModel]
    docmodel: DocModel

class NamespaceModel(BaseModel):
    """命名空间模型"""
    name: str
    toolsets: dict[str, ToolsetModel]
    tools: dict[str, ToolModel]
    docmodel: DocModel
```

### 装饰器 API

```python
from mtp.core.docgen import namespace, toolset, tool

# 注册命名空间
namespace("myapi")

# 注册工具集
@toolset("utils")
class UtilsTools:
    """工具集描述"""

    # 注册工具
    @tool()
    def my_tool(self, arg: str) -> str:
        """工具描述"""
        return arg
```

### DocGenerator 接口

```python
class DocGenerator:
    """文档生成器接口"""
    list_namespaces: Callable[..., list[str]]
    list_toolsets: Callable[..., list[str]]
    list_tools: Callable[..., list[str]]
    docs: Callable[..., str]
```

---

## 适配器层

MTP 使用适配器模式将核心功能暴露为多种协议：

### APIAdapter - FastAPI 适配器

```python
class APIAdapter:
    """将 MTP 适配为 FastAPI REST API"""

    def app(self, path: str = "/mtp") -> FastAPI:
        """获取 FastAPI 应用实例"""
```

### MCPServer - MCP 服务器适配器

```python
class MCPServer:
    """将 MTP 适配为 MCP 协议"""

    def __init__(
        self,
        instance: Optional[Instance] = None,
        *,
        name: str = "mtp",
        aggregate: bool = False,        # 聚合所有 @tool 函数
        namespace: str | None = None,   # 限制命名空间
        toolset: str | None = None,     # 限制工具集
        tool: str | None = None,        # 限制工具
    ):

    def serve_stdio(self) -> None:
        """启动 stdio 传输"""

    def serve_http(self, *, host: str, port: int, path: str) -> None:
        """启动 HTTP 传输"""
```

### PydanticAdapter - Pydantic 适配器

将工具转换为 Pydantic 模型，便于类型验证和序列化。

### LangchainAdapter - LangChain 适配器

将工具转换为 LangChain 工具，便于集成到 LangChain 应用。

---

## 设计模式总结

| 模式 | 应用 | 说明 |
|------|------|------|
| 适配器模式 | APIAdapter, MCPServer | 将核心功能适配为不同协议 |
| 注册表模式 | InfraRegistry, Registry | 统一管理工具注册和发现 |
| 装饰器模式 | @namespace, @toolset, @tool | 声明式工具注册 |
| 上下文变量 | ContextVar | 管理当前实例，支持并发 |
| 策略模式 | DocGenerator | 支持多种文档生成策略 |
| 工厂模式 | ensure_instance, new_instance | 实例创建和管理 |

---

## 工具发现机制

```
infra.yaml → InfraRegistry → load_tools()
                  ↓
         ┌───────┴───────┐
         ↓               ↓
    Python Tools    MCP Servers
         ↓               ↓
    @tool 装饰器    list_tools_sync()
         ↓               ↓
    Registry ←──────────┘
         ↓
    DocGenerator.docs()
```
