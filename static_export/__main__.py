"""
CLI entry point for static-export.

Usage:
    python -m static_export myapp.main:app --output demo.html
"""

import importlib
import sys
from pathlib import Path

import click

from .exporter import collect_static_routes, export_to_html


def load_app(app_path: str):
    """
    Load a FastAPI app from a module:attribute path.

    Args:
        app_path: Path in format 'module.path:attribute' (e.g., 'myapp.main:app')

    Returns:
        The FastAPI application instance.
    """
    if ":" not in app_path:
        raise click.BadParameter(
            f"Invalid app path: {app_path}. "
            "Expected format: 'module.path:attribute' (e.g., 'myapp.main:app')"
        )

    module_path, attr_name = app_path.rsplit(":", 1)

    # Add current directory to path if not present
    cwd = str(Path.cwd())
    if cwd not in sys.path:
        sys.path.insert(0, cwd)

    try:
        module = importlib.import_module(module_path)
    except ImportError as e:
        raise click.ClickException(f"Could not import module '{module_path}': {e}")

    try:
        app = getattr(module, attr_name)
    except AttributeError:
        raise click.ClickException(
            f"Module '{module_path}' has no attribute '{attr_name}'"
        )

    return app


@click.command()
@click.argument("app_path")
@click.option(
    "--output", "-o",
    default="static_export.html",
    help="Output HTML file path (default: static_export.html)"
)
@click.option(
    "--title", "-t",
    default="Static Export",
    help="Title for the generated HTML page"
)
@click.option(
    "--frontend", "-f",
    default=None,
    help="Path to frontend files (directory or single HTML file)"
)
@click.option(
    "--docs", "-d",
    multiple=True,
    help="Document files to embed (can be specified multiple times)"
)
@click.option(
    "--list-routes", "-l",
    is_flag=True,
    help="List routes with @static_response and exit"
)
def main(
    app_path: str,
    output: str,
    title: str,
    frontend: str | None,
    docs: tuple[str, ...],
    list_routes: bool,
):
    """
    Export a FastAPI app to a self-contained HTML file.

    APP_PATH should be in the format 'module.path:attribute', e.g.:

        python -m static_export myapp.main:app

    The app must have endpoints decorated with @static_response to include
    mocked API responses in the export.
    """
    # Load the app
    app = load_app(app_path)

    # Collect routes and referenced files
    routes, referenced_files = collect_static_routes(app)

    if list_routes:
        if not routes:
            click.echo("No routes with @static_response decorator found.")
        else:
            click.echo(f"Found {len(routes)} route(s) with @static_response:\n")
            for route_key, route_data in routes.items():
                desc = route_data.get("description") or "No description"
                status = route_data.get("status_code", 200)
                click.echo(f"  {route_key}")
                click.echo(f"    Status: {status}")
                click.echo(f"    Description: {desc}")
                click.echo()
        return

    # Export to HTML
    output_path = export_to_html(
        app,
        output,
        frontend=frontend,
        documents=list(docs) if docs else None,
        title=title,
    )

    routes_count = len(routes)
    if routes_count == 0:
        click.echo(
            f"Warning: No routes with @static_response found. "
            f"Generated HTML will have no mocked responses."
        )

    # Calculate total documents (explicit + auto-detected)
    explicit_doc_names = {Path(p).name for p in docs}
    auto_detected = referenced_files - explicit_doc_names
    total_docs = len(docs) + len(auto_detected)

    click.echo(f"Exported to: {output_path}")
    click.echo(f"  - {routes_count} mocked route(s)")
    if auto_detected:
        click.echo(f"  - {total_docs} embedded document(s) ({len(auto_detected)} auto-detected)")
    else:
        click.echo(f"  - {total_docs} embedded document(s)")


if __name__ == "__main__":
    main()
