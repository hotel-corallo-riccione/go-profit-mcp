"""Small HTML helpers for the GoProfit web pages."""

from __future__ import annotations

from dataclasses import dataclass

from bs4 import BeautifulSoup, Tag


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


SKIP_INPUT_TYPES = {"submit", "button", "image", "reset", "file"}


def selected_option(select: Tag) -> Tag | None:
    """The option that the browser shows: the last `selected` one, else the first one
    that is not disabled."""
    options = select.find_all("option")
    chosen = [option for option in options if option.has_attr("selected")]
    if chosen:
        return chosen[-1]
    enabled = [option for option in options if not option.has_attr("disabled")]
    return enabled[0] if enabled else None


def option_value(option: Tag) -> str:
    value = option.get("value")
    return value if value is not None else option.get_text()


def serialize_form(form: Tag) -> list[tuple[str, str]]:
    """Name and value of each field, like `new FormData(form)` in the browser.

    Not sent: fields without a name, disabled fields, buttons, unchecked checkboxes and
    radios, and a select whose shown option is disabled.
    """
    fields: list[tuple[str, str]] = []
    for element in form.find_all(["input", "select", "textarea"]):
        name = element.get("name")
        if not name or element.has_attr("disabled"):
            continue
        if element.name == "input":
            kind = (element.get("type") or "text").lower()
            if kind in SKIP_INPUT_TYPES:
                continue
            if kind in ("checkbox", "radio"):
                if element.has_attr("checked"):
                    fields.append((name, element.get("value", "on")))
                continue
            fields.append((name, element.get("value", "")))
        elif element.name == "select":
            if element.has_attr("multiple"):
                for option in element.find_all("option"):
                    if option.has_attr("selected") and not option.has_attr("disabled"):
                        fields.append((name, option_value(option)))
                continue
            option = selected_option(element)
            if option is not None and not option.has_attr("disabled"):
                fields.append((name, option_value(option)))
        else:
            fields.append((name, element.get_text()))
    return fields


def field_names(form: Tag) -> list[str]:
    """Names of all fields of a form, in page order (also the fields not sent now)."""
    names: list[str] = []
    for element in form.find_all(["input", "select", "textarea"]):
        name = element.get("name")
        if name and name not in names:
            names.append(name)
    return names


def text(html_fragment: str) -> str:
    """Convert an HTML message to plain text."""
    return " ".join(soup(html_fragment).get_text(" ").split())
