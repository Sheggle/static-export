"""
Decorator for marking FastAPI endpoints with static response data.
"""

from dataclasses import dataclass
from typing import Any, Callable, TypeVar

F = TypeVar("F", bound=Callable[..., Any])


@dataclass
class File:
    """Reference an embedded document as input for computed routes."""
    name: str


@dataclass
class Output:
    """Reference output from another route for computed routes."""
    route: str
    field: str  # Which field from the response to use


def static_response(
    response: Any = None,
    *,
    compute: bool = False,
    inputs: dict[str, Any] | None = None,
    file: str | None = None,
    status_code: int = 200,
    description: str = "",
) -> Callable[[F], F]:
    """
    Mark a FastAPI endpoint with static response data for export.

    This decorator attaches metadata to the function without modifying
    its runtime behavior. The metadata is used by the exporter to generate
    mocked API responses in the static HTML output.

    Args:
        response: The static response data. Can be a dict, list, or a string
                  path to a JSON file (resolved at export time). Ignored if
                  compute=True.
        compute: If True, the route will be executed during export to compute
                 its response dynamically. Requires inputs to be specified.
        inputs: Dictionary mapping parameter names to input values. Values can be:
                - Literal values (strings, dicts, etc.)
                - File("name.pdf") to reference an embedded document
                - Output("/route", "field") to reference output from another route
        file: Optional name of an embedded document (from --docs) to make
              available when this route is matched. The document will be
              set as the active file in the static export context.
        status_code: HTTP status code for the mocked response. Defaults to 200.
        description: Optional description for documentation purposes.

    Returns:
        The original function with _static_export metadata attached.

    Example:
        @app.get("/api/users")
        @static_response({"users": [{"id": 1, "name": "Alice"}]})
        async def get_users():
            return db.get_users()

        @app.post("/api/upload")
        @static_response(compute=True, inputs={"file": File("project.pdf")})
        async def upload(file: UploadFile):
            return process_upload(file)

        @app.post("/api/parse")
        @static_response(
            compute=True,
            inputs={"document_id": Output("/upload", "document_id")}
        )
        async def parse(document_id: str):
            return do_parse(document_id)
    """

    def decorator(func: F) -> F:
        func._static_export = {  # type: ignore[attr-defined]
            "response": response,
            "compute": compute,
            "inputs": inputs,
            "file": file,
            "status_code": status_code,
            "description": description,
        }
        return func

    return decorator
