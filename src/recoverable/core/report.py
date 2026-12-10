"""Pure rendering of the report page from the parsed `site-data.json` alone (AD-1, AD-10)."""

from __future__ import annotations

from jinja2 import DictLoader, Environment, StrictUndefined

TEMPLATE = "report.html.j2"


def render(site_data: dict, templates: dict[str, str]) -> str:
    """The report page HTML; every number and label is a field of `site_data`."""
    env = Environment(
        loader=DictLoader(templates),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=True,
    )
    return env.get_template(TEMPLATE).render(site=site_data)
