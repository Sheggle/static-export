# Static Export for FastAPI

Export FastAPI applications as self-contained HTML files with mocked API responses.

## Installation

```bash
pip install static-export
```

## Usage

### 1. Mark endpoints with `@static_response`

```python
from fastapi import FastAPI
from static_export import static_response

app = FastAPI()

@app.get("/api/users")
@static_response({"users": [{"id": 1, "name": "Alice"}]})
async def get_users():
    return db.get_users()

@app.post("/api/login")
@static_response(
    {"token": "mock-token-123"},
    status_code=200,
    description="Mock successful login"
)
async def login(credentials: Credentials):
    return auth.login(credentials)
```

### 2. Export to HTML

**CLI:**
```bash
python -m static_export myapp.main:app --output demo.html
```

**Python:**
```python
from static_export import export_to_html

export_to_html(app, "demo.html", title="My App")
```

### 3. Open in browser

The generated HTML file works without any server - just open it in your browser.

## CLI Options

```
python -m static_export APP_PATH [OPTIONS]

Arguments:
  APP_PATH              Module path in format 'module.path:attribute'

Options:
  -o, --output PATH     Output HTML file (default: static_export.html)
  -t, --title TEXT      Page title
  -f, --frontend PATH   Path to frontend files (directory or HTML file)
  -d, --docs PATH       Document files to embed (can be repeated)
  -l, --list-routes     List routes with @static_response and exit
```

## How It Works

The library:
1. Scans your FastAPI app for endpoints decorated with `@static_response`
2. Generates a JavaScript mock layer that intercepts `fetch` and `XMLHttpRequest`
3. Combines your frontend with the mock layer into a single HTML file

The mock layer simulates network delays and returns the static responses you defined.
