"""Register the course-link commands on the study CLI."""

from pathlib import Path
from typing import Annotated

import typer

from tum_mcp.course.relations.models import Purpose


def register(app: typer.Typer) -> None:
    @app.command()
    def context(
        project: Path,
        query: Annotated[str | None, typer.Argument()] = None,
        item: Annotated[str | None, typer.Option(help="Exact typed item reference.")] = None,
        concept: Annotated[
            str | None, typer.Option(help="Cheatsheet concept key in app/exam/.")
        ] = None,
        purpose: Annotated[Purpose, typer.Option()] = "study",
        limit: Annotated[int, typer.Option(min=1, max=30)] = 12,
        max_bytes: Annotated[int, typer.Option(min=2048, max=65536)] = 24000,
    ) -> None:
        """Read bounded source-backed relationships; never extracts, builds or writes."""
        from tum_mcp.course.relations.packet import encoded
        from tum_mcp.course.relations.query import context as get_context

        typer.echo(
            encoded(
                get_context(
                    project,
                    query,
                    item=item,
                    concept=concept,
                    purpose=purpose,
                    limit=limit,
                    max_bytes=max_bytes,
                )
            ).decode(),
            nl=False,
        )

    @app.command()
    def impact(
        project: Path,
        source: Annotated[str, typer.Option(help="Changed source key.")],
        limit: Annotated[int, typer.Option(min=1, max=30)] = 12,
        max_bytes: Annotated[int, typer.Option(min=2048, max=65536)] = 24000,
        cursor: Annotated[
            str | None, typer.Option(help="Continue with next_cursor from the same source.")
        ] = None,
    ) -> None:
        """Read direct dependents and possible review targets for one source."""
        from tum_mcp.course.relations.packet import encoded
        from tum_mcp.course.relations.query import impact as get_impact

        typer.echo(
            encoded(
                get_impact(project, source, limit=limit, max_bytes=max_bytes, cursor=cursor)
            ).decode(),
            nl=False,
        )
