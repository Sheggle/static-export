"""
Core export logic for generating static HTML with mocked API responses.
"""

import base64
import io
import json
import mimetypes
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.routing import APIRoute

from .decorator import File, Output


def capture_html_from_app(app: FastAPI) -> str | None:
    """
    Call the app's HTML route (typically GET /) to get its HTML.

    Scans the app's routes for GET endpoints that return HTMLResponse
    and captures the HTML content.

    Args:
        app: The FastAPI application instance.

    Returns:
        The HTML content from the first HTML route found, or None.
    """
    from starlette.testclient import TestClient

    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if "GET" not in route.methods:
            continue
        # Check for HTMLResponse
        response_class = getattr(route, "response_class", None)
        if response_class and response_class.__name__ == "HTMLResponse":
            with TestClient(app) as client:
                response = client.get(route.path)
                if response.status_code == 200:
                    return response.text
    return None


def collect_static_routes(app: FastAPI) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """
    Scan FastAPI routes for endpoints marked with @static_response.

    Args:
        app: The FastAPI application instance.

    Returns:
        A tuple of (routes_dict, referenced_files) where:
        - routes_dict: Dictionary mapping route keys (e.g., "GET /api/users") to their
          static export metadata including response data and status code.
        - referenced_files: Set of file names referenced in @static_response(file=...)
          or File() input specifications.
    """
    routes: dict[str, dict[str, Any]] = {}
    referenced_files: set[str] = set()

    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue

        endpoint = route.endpoint
        static_export = getattr(endpoint, "_static_export", None)

        if static_export is None:
            continue

        response = static_export["response"]
        compute = static_export.get("compute", False)
        inputs = static_export.get("inputs")

        # Track referenced file if present
        file_ref = static_export.get("file")
        if file_ref:
            referenced_files.add(file_ref)

        # Track files from inputs
        if inputs:
            for value in inputs.values():
                if isinstance(value, File):
                    referenced_files.add(value.name)

        # If response is a string path to a JSON file, load it
        if isinstance(response, str) and response.endswith(".json"):
            json_path = Path(response)
            if not json_path.exists():
                raise FileNotFoundError(
                    f"Static response file not found: {response} "
                    f"(for endpoint {route.path})"
                )
            with open(json_path, "r", encoding="utf-8") as f:
                response = json.load(f)

        # Handle multiple HTTP methods on the same path
        for method in route.methods:
            if method in ("HEAD", "OPTIONS"):
                continue

            route_key = f"{method} {route.path}"
            routes[route_key] = {
                "response": response,
                "compute": compute,
                "inputs": inputs,
                "file": static_export.get("file"),
                "status_code": static_export["status_code"],
                "description": static_export["description"],
                "path": route.path,
                "method": method,
            }

    return routes, referenced_files


def load_frontend(path: str | Path | None) -> dict[str, str]:
    """
    Load frontend files from a directory or single HTML file.

    Args:
        path: Path to a directory containing frontend files, or a single
              HTML file. If None, returns empty dict (placeholder will be used).

    Returns:
        A dictionary with keys 'html', 'css', 'js' containing the file contents.
    """
    if path is None:
        return {}

    path = Path(path)

    if not path.exists():
        raise FileNotFoundError(f"Frontend path not found: {path}")

    result: dict[str, str] = {}

    if path.is_file():
        # Single HTML file
        result["html"] = path.read_text(encoding="utf-8")
        return result

    # Directory - look for common file patterns
    html_patterns = ["index.html", "main.html"]
    js_patterns = ["main.js", "app.js", "index.js", "script.js"]
    css_patterns = ["styles.css", "main.css", "index.css", "style.css"]

    for pattern in html_patterns:
        html_file = path / pattern
        if html_file.exists():
            result["html"] = html_file.read_text(encoding="utf-8")
            break

    for pattern in js_patterns:
        js_file = path / pattern
        if js_file.exists():
            result["js"] = js_file.read_text(encoding="utf-8")
            break

    for pattern in css_patterns:
        css_file = path / pattern
        if css_file.exists():
            result["css"] = css_file.read_text(encoding="utf-8")
            break

    return result


def embed_documents(paths: list[str | Path]) -> list[dict[str, str]]:
    """
    Base64 encode files for embedding in the HTML output.

    Args:
        paths: List of file paths to embed.

    Returns:
        List of dicts with 'name', 'mime_type', and 'data' (base64 encoded).
    """
    documents: list[dict[str, str]] = []

    for path in paths:
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Document not found: {path}")

        mime_type, _ = mimetypes.guess_type(str(path))
        if mime_type is None:
            mime_type = "application/octet-stream"

        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("utf-8")

        documents.append({
            "name": path.name,
            "mime_type": mime_type,
            "data": data,
        })

    return documents


def compute_responses(
    app: FastAPI,
    routes: dict[str, dict[str, Any]],
    documents: list[dict[str, str]],
) -> dict[str, dict[str, Any]]:
    """
    Execute computed routes in dependency order.

    1. Build dependency graph from Output() references
    2. Topological sort to determine execution order
    3. Execute each route, storing outputs
    4. Resolve Output() references from stored results

    Args:
        app: The FastAPI application instance.
        routes: Dictionary of route keys to static response metadata.
        documents: List of embedded documents with 'name', 'mime_type', 'data'.

    Returns:
        Updated routes dictionary with computed responses filled in.
    """
    from starlette.testclient import TestClient
    from fastapi import UploadFile

    # Find routes that need computation
    computed_routes = {
        key: route for key, route in routes.items()
        if route.get("compute", False)
    }

    if not computed_routes:
        return routes

    # Build dependency graph
    # Map route path -> list of route paths it depends on
    dependencies: dict[str, set[str]] = {}
    path_to_key: dict[str, str] = {}  # Map path -> route_key

    for route_key, route in computed_routes.items():
        path = route["path"]
        path_to_key[path] = route_key
        dependencies[path] = set()

        inputs = route.get("inputs") or {}
        for value in inputs.values():
            if isinstance(value, Output):
                dependencies[path].add(value.route)

    # Topological sort using Kahn's algorithm
    in_degree: dict[str, int] = {path: 0 for path in dependencies}
    for deps in dependencies.values():
        for dep in deps:
            if dep in in_degree:
                in_degree[dep] = in_degree.get(dep, 0)

    # Calculate actual in-degrees
    for path, deps in dependencies.items():
        for dep in deps:
            if dep in in_degree:
                pass  # We only count dependencies within computed routes

    # Recalculate: count how many routes depend on each route
    in_degree = {path: 0 for path in dependencies}
    for path, deps in dependencies.items():
        for dep in deps:
            if dep not in in_degree:
                # Dependency on a non-computed route - that's an error
                raise ValueError(
                    f"Route {path} depends on {dep} which is not a computed route"
                )

    # Count incoming edges properly
    for path, deps in dependencies.items():
        in_degree[path] = len(deps)

    # Start with routes that have no dependencies
    queue = [path for path, degree in in_degree.items() if degree == 0]
    execution_order: list[str] = []

    while queue:
        path = queue.pop(0)
        execution_order.append(path)

        # Reduce in-degree for routes that depend on this one
        for other_path, deps in dependencies.items():
            if path in deps:
                in_degree[other_path] -= 1
                if in_degree[other_path] == 0:
                    queue.append(other_path)

    if len(execution_order) != len(dependencies):
        raise ValueError("Circular dependency detected in computed routes")

    # Store computed results
    results: dict[str, Any] = {}  # path -> response JSON

    # Helper to get document by name
    def get_document(name: str) -> dict[str, str] | None:
        for doc in documents:
            if doc["name"] == name:
                return doc
        return None

    # Execute routes in order
    with TestClient(app) as client:
        for path in execution_order:
            route_key = path_to_key[path]
            route = computed_routes[route_key]
            method = route["method"]
            inputs = route.get("inputs") or {}

            print(f"Computing {path}...")

            # Resolve inputs
            resolved_inputs: dict[str, Any] = {}
            files_to_send: dict[str, tuple[str, io.BytesIO, str]] = {}

            for param_name, value in inputs.items():
                if isinstance(value, File):
                    # Get the embedded document
                    doc = get_document(value.name)
                    if not doc:
                        raise ValueError(f"Document not found: {value.name}")
                    # Decode base64 data
                    file_data = base64.b64decode(doc["data"])
                    files_to_send[param_name] = (
                        value.name,
                        io.BytesIO(file_data),
                        doc["mime_type"],
                    )
                elif isinstance(value, Output):
                    # Get from previous results
                    if value.route not in results:
                        raise ValueError(
                            f"Cannot resolve Output({value.route!r}, {value.field!r}): "
                            f"route not yet computed"
                        )
                    result = results[value.route]
                    if value.field not in result:
                        raise ValueError(
                            f"Field {value.field!r} not found in output of {value.route}"
                        )
                    resolved_inputs[param_name] = result[value.field]
                else:
                    resolved_inputs[param_name] = value

            # Make the request
            if files_to_send:
                # Multipart form data request
                response = client.request(
                    method,
                    path,
                    files=files_to_send,
                    data=resolved_inputs,
                )
            elif resolved_inputs:
                # JSON body request
                response = client.request(method, path, json=resolved_inputs)
            else:
                response = client.request(method, path)

            if response.status_code >= 400:
                raise RuntimeError(
                    f"Route {path} returned error {response.status_code}: "
                    f"{response.text}"
                )

            # Store result
            result_json = response.json()
            results[path] = result_json

            # Update route with computed response
            routes[route_key]["response"] = result_json
            # Clear compute flag since we've computed it
            routes[route_key]["compute"] = False
            # Clear inputs (they contain non-JSON-serializable objects)
            routes[route_key]["inputs"] = None

    return routes


def generate_html(
    routes: dict[str, dict[str, Any]],
    frontend: dict[str, str] | None = None,
    documents: list[dict[str, str]] | None = None,
    title: str = "Static Export",
) -> str:
    """
    Generate a single self-contained HTML file with mocked API responses.

    Args:
        routes: Dictionary of route keys to static response metadata.
        frontend: Optional dict with 'html', 'css', 'js' content.
        documents: Optional list of embedded documents.
        title: Page title for the generated HTML.

    Returns:
        Complete HTML string ready to be saved to a file.
    """
    frontend = frontend or {}
    documents = documents or []

    # Build the routes JSON for the mock layer
    routes_json = json.dumps(routes, indent=2)
    documents_json = json.dumps(documents, indent=2)

    # JavaScript mock layer
    mock_script = f"""
// Static Export Mock Layer
(function() {{
    const STATIC_ROUTES = {routes_json};
    const EMBEDDED_DOCS = {documents_json};

    // Expose embedded documents globally
    window.__STATIC_EXPORT__ = {{
        routes: STATIC_ROUTES,
        documents: EMBEDDED_DOCS,
        activeFile: null,
        getDocument: function(name) {{
            const doc = EMBEDDED_DOCS.find(d => d.name === name);
            if (doc) {{
                const binary = atob(doc.data);
                const bytes = new Uint8Array(binary.length);
                for (let i = 0; i < binary.length; i++) {{
                    bytes[i] = binary.charCodeAt(i);
                }}
                return new Blob([bytes], {{ type: doc.mime_type }});
            }}
            return null;
        }}
    }};

    // Helper to activate a file from embedded docs
    function activateFile(fileName) {{
        const doc = EMBEDDED_DOCS.find(d => d.name === fileName);
        if (doc) {{
            window.__STATIC_EXPORT__.activeFile = doc;
            console.log('[Static Export] Activated embedded file:', fileName);
        }}
    }}

    // Override fetch
    const originalFetch = window.fetch;
    window.fetch = async function(url, options = {{}}) {{
        const method = (options.method || 'GET').toUpperCase();
        let path;

        try {{
            path = new URL(url, window.location.origin).pathname;
        }} catch (e) {{
            path = url;
        }}

        const routeKey = `${{method}} ${{path}}`;

        if (STATIC_ROUTES[routeKey]) {{
            // Simulate network delay
            await new Promise(r => setTimeout(r, 100 + Math.random() * 200));

            const route = STATIC_ROUTES[routeKey];

            // If route has a file reference, activate the embedded document
            if (route.file) {{
                activateFile(route.file);
            }}

            return new Response(
                JSON.stringify(route.response),
                {{
                    status: route.status_code,
                    headers: {{ 'Content-Type': 'application/json' }}
                }}
            );
        }}

        console.warn(`[Static Export] No mock for: ${{routeKey}}`);
        return originalFetch.apply(this, arguments);
    }};

    // Override XMLHttpRequest
    const OriginalXHR = window.XMLHttpRequest;
    window.XMLHttpRequest = function() {{
        const xhr = new OriginalXHR();
        const originalOpen = xhr.open;
        const originalSend = xhr.send;

        let method = 'GET';
        let url = '';

        xhr.open = function(m, u, ...args) {{
            method = m.toUpperCase();
            url = u;
            return originalOpen.apply(this, [m, u, ...args]);
        }};

        xhr.send = function(body) {{
            let path;
            try {{
                path = new URL(url, window.location.origin).pathname;
            }} catch (e) {{
                path = url;
            }}

            const routeKey = `${{method}} ${{path}}`;

            if (STATIC_ROUTES[routeKey]) {{
                const route = STATIC_ROUTES[routeKey];

                // If route has a file reference, activate the embedded document
                if (route.file) {{
                    activateFile(route.file);
                }}

                setTimeout(() => {{
                    Object.defineProperty(xhr, 'status', {{ value: route.status_code, writable: false }});
                    Object.defineProperty(xhr, 'statusText', {{ value: 'OK', writable: false }});
                    Object.defineProperty(xhr, 'responseText', {{ value: JSON.stringify(route.response), writable: false }});
                    Object.defineProperty(xhr, 'response', {{ value: JSON.stringify(route.response), writable: false }});
                    Object.defineProperty(xhr, 'readyState', {{ value: 4, writable: false }});

                    if (xhr.onreadystatechange) xhr.onreadystatechange();
                    if (xhr.onload) xhr.onload();
                }}, 100 + Math.random() * 200);

                return;
            }}

            console.warn(`[Static Export] No mock for XHR: ${{routeKey}}`);
            return originalSend.apply(this, arguments);
        }};

        return xhr;
    }};

    console.log('[Static Export] Mock layer initialized with', Object.keys(STATIC_ROUTES).length, 'routes');

    // Auto-populate file inputs with embedded documents
    function autoPopulateFileInputs() {{
        if (EMBEDDED_DOCS.length === 0) return;

        // Find PDF documents
        const pdfDoc = EMBEDDED_DOCS.find(d => d.mime_type === 'application/pdf');
        if (!pdfDoc) return;

        // Create a File from the embedded document
        const binary = atob(pdfDoc.data);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) {{
            bytes[i] = binary.charCodeAt(i);
        }}
        const file = new File([bytes], pdfDoc.name, {{ type: pdfDoc.mime_type }});

        // Create a DataTransfer to set files on input
        const dataTransfer = new DataTransfer();
        dataTransfer.items.add(file);

        // Find file inputs that accept PDFs and populate them
        document.querySelectorAll('input[type="file"][accept=".pdf"]').forEach(input => {{
            input.files = dataTransfer.files;
            console.log('[Static Export] Auto-populated file input with:', pdfDoc.name);
        }});
    }}

    // Run after DOM is ready
    if (document.readyState === 'loading') {{
        document.addEventListener('DOMContentLoaded', autoPopulateFileInputs);
    }} else {{
        autoPopulateFileInputs();
    }}
}})();
"""

    # Build the HTML
    if "html" in frontend:
        # Use provided frontend HTML
        html_content = frontend["html"]

        # Inject mock script before </head> or at the start of <body>
        injection_point = "</head>"
        script_tag = f"<script>{mock_script}</script>"

        if injection_point in html_content:
            html_content = html_content.replace(
                injection_point,
                f"{script_tag}\n{injection_point}"
            )
        else:
            # Fallback: inject after <body>
            html_content = html_content.replace(
                "<body>",
                f"<body>\n{script_tag}"
            )

        # Inject additional CSS if provided
        if "css" in frontend and "<style>" not in frontend.get("css", ""):
            css_tag = f"<style>{frontend['css']}</style>"
            html_content = html_content.replace("</head>", f"{css_tag}\n</head>")

        # Inject additional JS if provided
        if "js" in frontend:
            js_tag = f"<script>{frontend['js']}</script>"
            html_content = html_content.replace("</body>", f"{js_tag}\n</body>")

        return html_content

    # Generate placeholder HTML if no frontend provided
    route_list = "\\n".join(
        f"  - {key}: {route.get('description', 'No description')}"
        for key, route in routes.items()
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title}</title>
    <script>{mock_script}</script>
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            max-width: 800px;
            margin: 50px auto;
            padding: 20px;
            background: #f5f5f5;
        }}
        .container {{
            background: white;
            padding: 30px;
            border-radius: 8px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
        }}
        h1 {{
            color: #333;
        }}
        .routes {{
            background: #f8f9fa;
            padding: 15px;
            border-radius: 4px;
            font-family: monospace;
            white-space: pre-wrap;
        }}
        .info {{
            color: #666;
            margin-bottom: 20px;
        }}
    </style>
</head>
<body>
    <div class="container">
        <h1>{title}</h1>
        <p class="info">This is a static export with {len(routes)} mocked API route(s).</p>
        <h2>Available Routes</h2>
        <div class="routes">{route_list if routes else "No routes configured"}</div>
        <p class="info" style="margin-top: 20px;">
            Open the browser console to see mock layer activity.
            Use <code>window.__STATIC_EXPORT__</code> to access route data.
        </p>
    </div>
</body>
</html>
"""


def export_to_html(
    app: FastAPI,
    output: str | Path,
    *,
    frontend: str | Path | None = None,
    documents: list[str | Path] | None = None,
    title: str = "Static Export",
) -> Path:
    """
    Export a FastAPI app to a self-contained HTML file.

    This is the main high-level function for exporting an app.

    Args:
        app: The FastAPI application instance.
        output: Path for the output HTML file.
        frontend: Optional path to frontend files (directory or HTML file).
        documents: Optional list of document paths to embed.
        title: Title for the generated HTML page.

    Returns:
        Path to the generated HTML file.
    """
    output = Path(output)

    # Collect routes with @static_response decorator AND referenced files
    routes, referenced_files = collect_static_routes(app)

    if not routes:
        import warnings
        warnings.warn(
            "No routes with @static_response decorator found. "
            "The generated HTML will have no mocked API responses."
        )

    # Load frontend files, or auto-capture HTML from the app
    if frontend:
        frontend_content = load_frontend(frontend)
    else:
        # Auto-capture HTML from the app's HTML-returning routes
        html_content = capture_html_from_app(app)
        frontend_content = {"html": html_content} if html_content else {}

    # Merge explicit docs with auto-detected file references
    all_doc_paths: list[str | Path] = list(documents or [])
    explicit_names = {Path(p).name for p in all_doc_paths}
    for file_ref in referenced_files:
        # Only add if not already explicitly provided
        if file_ref not in explicit_names:
            all_doc_paths.append(file_ref)

    # Embed documents
    embedded_docs = embed_documents(all_doc_paths)

    # Compute responses for routes with compute=True
    routes = compute_responses(app, routes, embedded_docs)

    # Generate HTML
    html = generate_html(routes, frontend_content, embedded_docs, title)

    # Write output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding="utf-8")

    return output
