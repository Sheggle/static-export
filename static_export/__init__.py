"""
Static Export Library for FastAPI

A library that enables exporting FastAPI applications as self-contained
HTML files with mocked API responses.

Usage:
    from static_export import static_response, export_to_html

    @app.get("/api/users")
    @static_response({"users": [{"id": 1, "name": "Alice"}]})
    async def get_users():
        return db.get_users()

    # Export to HTML
    export_to_html(app, "output.html", title="My App")

CLI:
    python -m static_export myapp:app --output demo.html
"""

from .decorator import static_response, File, Output
from .exporter import (
    collect_static_routes,
    compute_responses,
    embed_documents,
    export_to_html,
    generate_html,
    load_frontend,
)

__version__ = "0.1.0"

__all__ = [
    "static_response",
    "File",
    "Output",
    "export_to_html",
    "collect_static_routes",
    "compute_responses",
    "load_frontend",
    "embed_documents",
    "generate_html",
]
