from nicegui import ui


def nav_button(
    text: str,
    *,
    icon: str | None = None,
    link: str,
    current_path: str,
):
    is_active = current_path.rstrip("/") == link.rstrip("/")

    with ui.link(target=link).classes("sd-nav-link") as button:
        button.props["aria-label"] = text
        if is_active:
            button.props["aria-current"] = "page"
        if icon:
            ui.icon(icon)
        ui.label(text)
    return button
