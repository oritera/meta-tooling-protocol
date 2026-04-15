# MTP Runtime - AI Usage Guide

MTP exposes `new_instance` and `python_exec` as the primary runtime tools for AI agents.

## Core Features

### 1. Explicit Runtime Instances
Create a runtime explicitly with `new_instance()` and pass the returned `instance_id` to `python_exec`. Execution results persist across calls for the same `instance_id`.

### 2. Cross-Instance Shared Heap
The global heap enables **data sharing across different runtime instances**. Use `heap_set`/`heap_get` to share state between independent executions.

### 3. Stateful Multi-Call Workflows
- **MCP Integration**: Call `python_exec` multiple times to process the same object across requests
- **Pydantic-AI Integration**: Share the entire Python context directly with agents for deep integration

## python_exec

Execute Python code in a persistent runtime context. The last expression value is automatically returned. Use `print()` for stdout output.

**Signature:**
```python
new_instance(notebook_path: Optional[str] = None) -> str
python_exec(code: str, instance_id: str, notebook_path: Optional[str] = None) -> BlockingOutput
```

**Returning data:**
- **Last expression** → returned as `result` field (like Jupyter/IPython)
- **`print()`** → captured as `stdout` field

```python
# Last expression → result
x = 1
x + 1                    # result=2

# print() → stdout
print("hello")           # stdout="hello\n"

# Both work together
print("processing...")
{"answer": 42}           # stdout="processing...\n", result={"answer": 42}
```

**Persistent context** - variables remain in memory across calls for the same instance:
```python
instance_id = new_instance()

python_exec(code="counter = 1", instance_id=instance_id)
python_exec(code="counter += 1\ncounter", instance_id=instance_id)  # result=2

python_exec(code="data = {'items': []}", instance_id=instance_id)
python_exec(code="data['items'].append('first')", instance_id=instance_id)
python_exec(code="data['items'].append('second')\ndata", instance_id=instance_id)
# result={'items': ['first', 'second']}
```

**Access Infra Tools:**
```python
instance_id = new_instance()

python_exec(code='''
from mtp.tools import mytools
mytools.math.add(a=1, b=2)
''', instance_id=instance_id)
```

## Infra Tools

All registered tools are available via `from mtp.tools import <name>`:


### Cmd Tools (infra type: cmd)
```python
from mtp.tools import gogo
gogo(args=["--version"])
```

### MCP Tools (infra type: mcp)
```python
from mtp.tools import github
github.list_repos(owner="anthropics")
```

### OpenAPI SDKs (infra type: openapi)
```python
from mtp.tools import myapi
# Use help(myapi) to explore generated SDK
help(myapi)
```

### Python Tools (infra type: python)
```python
from mtp.tools import mytools
mytools.math.add(a=1, b=2)
```

## Progressive Discovery

Use `docs()` to get MTP tool documentation, and `help()` / `dir()` to explore Python objects:

```python
from mtp.core.docgen import docs

# Get all MTP tools documentation
docs()

# Get specific namespace documentation
docs('mtp')

# Get specific toolset documentation
docs('mtp', 'runtime')

# Get specific tool documentation
docs(tool='python_exec')

# Explore infra tools
from mtp.tools import github
help(github)  # Python's built-in help
dir(github)   # List available methods

# Use discovered method
github.list_repos(owner="anthropics")
```

**Note**: `docs()` is for MTP tools, `help()` is Python's built-in for any object.

## Shared Heap - Cross-Instance Data Sharing

The global heap enables **data sharing across different runtime instances**. This is crucial for:
- Sharing state between independent `python_exec` calls
- Coordinating work across multiple agents or sessions
- Maintaining global application state

```python
from mtp.runtime import heap_set, heap_get

# Instance A: Store data
heap_set("job", {"status": "running", "progress": 0})

# Instance B: Access the same data (different execution context)
job = heap_get("job")  # {"status": "running", "progress": 0}

# Instance B: Update shared state
job["progress"] = 50
heap_set("job", job)

# Instance A: See the updated state
job = heap_get("job")  # {"status": "running", "progress": 50}
```

**Heap is global and persistent** - data remains available across all instances until explicitly deleted or the process terminates.

## Notebook Output

Persist execution outputs to a Jupyter notebook:

```python
python_exec(
    code="import matplotlib.pyplot as plt\nplt.plot([1,2,3])\n'chart created'",
    instance_id=instance_id,
    notebook_path="output.ipynb"
)
```

## Use Cases

### MCP Integration - Stateful Multi-Call Workflows

In MCP, you can call `python_exec` multiple times to process the same object across requests. The runtime instance stays alive, preserving all state:

```python
instance_id = new_instance()

# Request 1: Initialize data structure
python_exec(code='''
import pandas as pd
df = pd.DataFrame({'name': ['Alice', 'Bob'], 'age': [25, 30]})
f"Created DataFrame with {len(df)} rows"
''', instance_id=instance_id)

# Request 2: Process the same DataFrame (still in memory)
python_exec(code='''
df['age_group'] = df['age'].apply(lambda x: 'young' if x < 30 else 'adult')
df.to_dict()
''', instance_id=instance_id)

# Request 3: Continue working with the same object
python_exec(code='''
df.groupby('age_group').size().to_dict()
''', instance_id=instance_id)
```

**Key benefit**: Complex objects (DataFrames, ML models, database connections) remain in memory across multiple MCP tool calls, avoiding expensive re-initialization.

### Pydantic-AI Integration - Shared Python Context

With pydantic-ai, agents can directly share the entire Python context, enabling deep integration:

```python
instance_id = new_instance()

# Agent can maintain long-lived objects across its entire lifecycle
python_exec(code='''
# Initialize expensive resources once
import torch
model = torch.load('model.pt')
cache = {}
''', instance_id=instance_id)

# Agent makes multiple calls, all sharing the same context
python_exec(code='''
# Use pre-loaded model and cache
if input_key in cache:
    cache[input_key]
else:
    prediction = model.predict(input_data)
    cache[input_key] = prediction
    prediction
''', instance_id=instance_id)
```

**Key benefit**: Agents can maintain stateful workflows, reuse expensive resources, and build up context over multiple interactions without serialization overhead.

## Best Practices

1. **Last expression is returned** - The last expression value is automatically returned as `result`
2. **Leverage persistent context** - Initialize expensive resources once, reuse across calls
3. **Use heap for cross-instance sharing** - Share state between independent executions via `heap_set`/`heap_get`
4. **Import infra tools** - All tools are available via `from mtp.tools import <name>`
5. **Explore dynamically** - Use `help()` and `dir()` to discover available tools
6. **Design for statefulness** - In MCP, structure workflows to benefit from persistent objects
7. **Avoid re-initialization** - Keep database connections, ML models, and large data structures in memory
