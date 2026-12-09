"""Small HTML helpers for the GoProfit web pages."""

from __future__ import annotations

from dataclasses import dataclass

from bs4 import BeautifulSoup


@dataclass(frozen=True)
class FormInput:
    form_id: str | None
    element_id: str | None
    name: str | None
    type: str
    value: str


def soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def form_inputs(html: str) -> list[FormInput]:
    """Return every <input> in the page, with the id of its form."""
    result: list[FormInput] = []
    for tag in soup(html).find_all("input"):
        form = tag.find_parent("form")
        result.append(
            FormInput(
                form_id=form.get("id") if form else None,
                element_id=tag.get("id"),
                name=tag.get("name"),
                type=(tag.get("type") or "text").lower(),
                value=tag.get("value") or "",
            )
        )
    return result


def hidden_fields(html: str, form_id: str) -> dict[str, str]:
    """Return name -> value for the hidden inputs of one form."""
    return {
        field.name: field.value
        for field in form_inputs(html)
        if field.form_id == form_id and field.type == "hidden" and field.name
    }


def id_to_name(html: str, form_id: str) -> dict[str, str]:
    """Map element id -> field name for the inputs of one form."""
    return {
        field.element_id: field.name
        for field in form_inputs(html)
        if field.form_id == form_id and field.element_id and field.name
    }


def text(html_fragment: str) -> str:
    """Convert an HTML message to plain text."""
    return " ".join(soup(html_fragment).get_text(" ").split())
