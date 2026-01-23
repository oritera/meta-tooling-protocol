# MTP 最佳实践

本文档总结了使用 MTP 的最佳实践和常见模式。

## 目录

- [项目组织](#项目组织)
- [运行时管理](#运行时管理)
- [堆操作最佳实践](#堆操作最佳实践)
- [工具设计原则](#工具设计原则)
- [错误处理](#错误处理)
- [性能优化](#性能优化)
- [安全考虑](#安全考虑)
- [测试策略](#测试策略)
- [部署模式](#部署模式)

---

## 项目组织

### 推荐的目录结构

```
my-project/
├── infra.yaml              # MTP 配置文件
├── tools/                  # 自定义工具目录
│   ├── __init__.py
│   ├── data_tools.py       # 数据处理工具
│   ├── api_tools.py        # API 调用工具
│   └── utils.py            # 通用工具函数
├── scripts/                # 脚本目录
│   ├── setup.py            # 初始化脚本
│   └── migrate.py          # 迁移脚本
├── tests/                  # 测试目录
│   ├── test_tools.py
│   └── test_integration.py
└── docs/                   # 文档目录
    └── TOOLS.md
```

### infra.yaml 管理

**开发/生产分离：**

```yaml
# infra.dev.yaml - 开发环境
config:
  default_generator: openapi

dependencies:
  - pytest
  - ipdb

mcps:
  - name: github
    transport: stdio
    command: npx
    args: ["@modelcontextprotocol/server-github"]
    env:
      GITHUB_TOKEN: "${GITHUB_TOKEN_DEV}"
```

```yaml
# infra.prod.yaml - 生产环境
config:
  default_generator: openapi

dependencies:
  - gunicorn

mcps:
  - name: github
    transport: streamable-http
    url: https://mcp.internal.company.com/github
    headers:
      Authorization: "Bearer ${GITHUB_TOKEN_PROD}"
```

**版本控制建议：**

```gitignore
# .gitignore
.mtp/
infra.local.yaml
*.env
```

---

## 运行时管理

### 实例生命周期

```python
from mtp import Instance, close_instance

def process_task():
    """推荐的实例使用模式"""
    inst = Instance()
    try:
        # 执行任务
        out = inst.exec(code="result = heavy_computation()")
        return out.result
    finally:
        # 确保释放资源
        close_instance()
```

### 使用上下文管理器（推荐）

```python
from contextlib import contextmanager
from mtp import Instance, set_instance, clear_instance

@contextmanager
def mtp_session():
    """MTP 会话上下文管理器"""
    inst = Instance()
    set_instance(inst)
    try:
        yield inst
    finally:
        inst.release_locks()
        clear_instance()

# 使用
with mtp_session() as inst:
    out = inst.exec(code="result = 1 + 1")
    print(out.result)
```

### 避免实例泄漏

```python
# ❌ 不推荐：可能导致资源泄漏
def bad_example():
    inst = Instance()
    out = inst.exec(code="risky_operation()")
    # 如果抛出异常，资源不会被释放

# ✅ 推荐：使用 try-finally
def good_example():
    inst = Instance()
    try:
        out = inst.exec(code="risky_operation()")
        return out.result
    finally:
        close_instance()
```

---

## 堆操作最佳实践

### 命名约定

```python
from mtp import heap_set, heap_get

# ✅ 使用清晰的命名空间前缀
heap_set("user:current", {"id": 1, "name": "Alice"})
heap_set("cache:api:users", [...])
heap_set("config:app", {...})

# ❌ 避免模糊的键名
heap_set("data", {...})
heap_set("temp", {...})
```

### 并发安全

```python
from mtp import heap_get, heap_set, heap_lock, heap_release

def safe_increment(key: str) -> int:
    """线程安全的计数器递增"""
    heap_lock(key)
    try:
        value = heap_get(key, default=0)
        value += 1
        heap_set(key, value)
        return value
    finally:
        heap_release(key)

# 或使用 lock 参数
def safe_read_modify_write(key: str):
    """使用 lock 参数的模式"""
    value = heap_get(key, lock=True)
    try:
        # 修改 value
        heap_set(key, modified_value)
    finally:
        heap_release(key)
```

### 避免死锁

```python
# ❌ 可能死锁：嵌套锁定不同的键
def deadlock_risk():
    heap_lock("a")
    heap_lock("b")  # 如果其他线程先锁 b 再锁 a，会死锁
    # ...
    heap_release("b")
    heap_release("a")

# ✅ 按固定顺序锁定
def no_deadlock():
    keys = sorted(["a", "b"])  # 总是按字母顺序
    for k in keys:
        heap_lock(k)
    try:
        # 操作
        pass
    finally:
        for k in reversed(keys):
            heap_release(k)
```

### 数据清理

```python
from mtp import heap_delete, heap_clear, heap_keys

def cleanup_session(prefix: str):
    """清理特定前缀的所有数据"""
    for key in heap_keys():
        if key.startswith(prefix):
            heap_delete(key)

def cleanup_all():
    """清理所有数据（谨慎使用）"""
    heap_clear()
```

---

## 工具设计原则

### 单一职责

```python
from mtp.core.docgen import namespace, toolset, tool

namespace("myapi")

@toolset("users")
class UserTools:
    """用户管理工具集 - 每个工具只做一件事"""

    @tool()
    def get_user(self, user_id: int) -> dict:
        """获取单个用户"""
        pass

    @tool()
    def list_users(self, page: int = 1, limit: int = 10) -> list:
        """列出用户（分页）"""
        pass

    @tool()
    def create_user(self, name: str, email: str) -> dict:
        """创建用户"""
        pass

    # ❌ 避免：一个工具做太多事情
    # def manage_user(self, action: str, ...):
    #     if action == "get": ...
    #     elif action == "create": ...
```

### 清晰的类型注解

```python
from typing import Optional, List
from pydantic import BaseModel

class User(BaseModel):
    id: int
    name: str
    email: str

@tool()
def search_users(
    query: str,
    *,
    limit: int = 10,
    include_inactive: bool = False,
) -> List[User]:
    """搜索用户

    Args:
        query: 搜索关键词
        limit: 返回数量上限
        include_inactive: 是否包含已停用用户

    Returns:
        匹配的用户列表
    """
    pass
```

### 完善的文档字符串

```python
@tool()
def process_data(
    data: List[dict],
    transform: str = "normalize",
) -> dict:
    """处理数据并返回统计结果

    对输入数据应用指定的转换，并计算统计信息。

    Args:
        data: 输入数据列表，每个元素是包含 'value' 键的字典
        transform: 转换类型，可选值:
            - "normalize": 归一化到 [0, 1]
            - "standardize": 标准化（z-score）
            - "none": 不转换

    Returns:
        包含以下键的字典:
        - "count": 数据点数量
        - "mean": 平均值
        - "std": 标准差
        - "transformed": 转换后的数据

    Raises:
        ValueError: 当 transform 参数无效时
        KeyError: 当数据元素缺少 'value' 键时

    Example:
        >>> process_data([{"value": 1}, {"value": 2}])
        {"count": 2, "mean": 1.5, ...}
    """
    pass
```

---

## 错误处理

### 结构化错误返回

```python
from mtp import Instance

inst = Instance()

out = inst.exec(code="""
try:
    result = risky_operation()
except ValueError as e:
    result = {"error": "validation_error", "message": str(e)}
except Exception as e:
    result = {"error": "unknown_error", "message": str(e)}
""")

if isinstance(out.result, dict) and "error" in out.result:
    print(f"Error: {out.result['error']}")
```

### 检查 traceback

```python
from mtp import Instance

inst = Instance()
out = inst.exec(code="1/0")

if out.traceback:
    print(f"Exception: {out.traceback.exc_type}")
    print(f"Message: {out.traceback.exc_value}")
    for frame in out.traceback.frames:
        print(f"  {frame.filename}:{frame.lineno} in {frame.name}")
        if frame.line:
            print(f"    {frame.line}")
```

### 超时处理

```python
from mtp import Instance

inst = Instance()

# 设置合理的超时
out = inst.exec(
    code="long_running_task()",
    timeout=60,  # 60 秒超时
)

if out.traceback and "timeout" in out.traceback.exc_value.lower():
    print("Task timed out, consider breaking into smaller chunks")
```

---

## 性能优化

### 批量操作

```python
# ❌ 低效：多次单独执行
for item in items:
    inst.exec(code=f"process({item})")

# ✅ 高效：批量执行
inst.exec(code=f"""
items = {items}
results = [process(item) for item in items]
result = results
""")
```

### 缓存中间结果

```python
from mtp import heap_get, heap_set

def get_expensive_data(key: str):
    """带缓存的数据获取"""
    cache_key = f"cache:{key}"

    # 检查缓存
    cached = heap_get(cache_key)
    if cached is not None:
        return cached

    # 计算并缓存
    data = expensive_computation(key)
    heap_set(cache_key, data)
    return data
```

### 懒加载

```python
from mtp.core.docgen import namespace, toolset, tool

namespace("myapi")

@toolset("heavy")
class HeavyTools:
    """重型工具集 - 懒加载依赖"""

    _client = None

    @property
    def client(self):
        if self._client is None:
            # 只在首次使用时初始化
            self._client = create_expensive_client()
        return self._client

    @tool()
    def query(self, sql: str) -> list:
        return self.client.execute(sql)
```

---

## 安全考虑

### 输入验证

```python
import re
from mtp.core.docgen import tool

@tool()
def execute_query(table: str, conditions: dict) -> list:
    """安全的查询执行"""
    # 验证表名（防止 SQL 注入）
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', table):
        raise ValueError(f"Invalid table name: {table}")

    # 使用参数化查询
    query = f"SELECT * FROM {table} WHERE "
    params = []
    for key, value in conditions.items():
        if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', key):
            raise ValueError(f"Invalid column name: {key}")
        query += f"{key} = ? AND "
        params.append(value)

    # ...
```

### 敏感数据处理

```python
# ❌ 避免：在堆中存储敏感数据
heap_set("user:password", "secret123")

# ✅ 推荐：使用环境变量
import os
api_key = os.environ.get("API_KEY")

# ✅ 推荐：加密存储
from cryptography.fernet import Fernet
cipher = Fernet(key)
heap_set("user:token", cipher.encrypt(token.encode()))
```

### 代码执行限制

```python
from mtp import Instance

inst = Instance()

# 限制可用的内置函数
safe_builtins = {
    "len": len,
    "range": range,
    "str": str,
    "int": int,
    "float": float,
    "list": list,
    "dict": dict,
    # 排除危险函数: exec, eval, __import__, open, etc.
}

out = inst.exec(
    code=user_provided_code,
    builtins=safe_builtins,
)
```

---

## 测试策略

### 单元测试

```python
import pytest
from mtp import Instance

def test_basic_execution():
    inst = Instance()
    out = inst.exec(code="result = 1 + 1")
    assert out.result == 2
    assert out.traceback is None

def test_error_handling():
    inst = Instance()
    out = inst.exec(code="1/0")
    assert out.traceback is not None
    assert out.traceback.exc_type == "ZeroDivisionError"

def test_persistence():
    inst = Instance()
    inst.exec(code="x = 10")
    out = inst.exec(code="result = x * 2")
    assert out.result == 20
```

### 集成测试

```python
import pytest
from mtp import heap_set, heap_get, heap_clear

@pytest.fixture(autouse=True)
def clean_heap():
    """每个测试前清理堆"""
    heap_clear()
    yield
    heap_clear()

def test_heap_operations():
    heap_set("test:key", {"value": 42})
    result = heap_get("test:key")
    assert result["value"] == 42
```

### 工具测试

```python
from mytools import UserTools

def test_create_user():
    tools = UserTools()
    user = tools.create_user(name="Alice", email="alice@example.com")
    assert user["name"] == "Alice"
    assert "id" in user
```

---

## 部署模式

### 单实例部署

```python
# 适用于简单场景
from mtp import MCPServer

server = MCPServer(aggregate=True)
server.serve_stdio()
```

### 多实例部署（使用 Gunicorn）

```python
# app.py
from mtp import APIAdapter

adapter = APIAdapter()
app = adapter.app(path="/mtp")
```

```bash
# 启动多 worker
gunicorn app:app -w 4 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000
```

### Docker 部署

```dockerfile
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 安装 MTP 工具
RUN mtp install --infra ./infra.yaml

EXPOSE 8000

CMD ["mtp", "api", "--host", "0.0.0.0", "--port", "8000"]
```

```yaml
# docker-compose.yml
version: "3.8"
services:
  mtp:
    build: .
    ports:
      - "8000:8000"
    environment:
      - GITHUB_TOKEN=${GITHUB_TOKEN}
    volumes:
      - ./infra.yaml:/app/infra.yaml:ro
```

### 健康检查

```python
from fastapi import FastAPI
from mtp import APIAdapter, get_instance

adapter = APIAdapter()
app = adapter.app(path="/mtp")

@app.get("/health")
def health_check():
    """健康检查端点"""
    inst = get_instance()
    return {
        "status": "healthy",
        "instance_active": inst is not None,
    }
```
