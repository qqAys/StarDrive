from html import escape

from nicegui import app, ui

from app.config import settings
from app.core.paths import STATIC_DIR
from app.ui.theme.base import Theme
from app.ui.theme.default import DefaultTheme

_current_theme = DefaultTheme


def set_theme(theme: type[Theme]):
    global _current_theme
    _current_theme = theme

    app.colors(**theme_colors(theme))


def apply_page_theme() -> None:
    active_theme = theme()
    ui.colors(**theme_colors(active_theme))
    ui.dark_mode(None)

    assets = active_theme.brand_assets
    asset_prefix = assets or ""
    favicon_type = "svg" if assets else "png"
    favicon_mime = "image/svg+xml" if assets else "image/png"
    ui.add_head_html(
        f"""
<meta name="apple-mobile-web-app-title" content="{escape(settings.APP_NAME)}" />
<link rel="apple-touch-icon" sizes="180x180" href="{asset_prefix}/apple-touch-icon.png" />
<link rel="icon" type="{favicon_mime}" sizes="32x32" href="{asset_prefix}/favicon-32x32.{favicon_type}" />
<link rel="icon" type="{favicon_mime}" sizes="16x16" href="{asset_prefix}/favicon-16x16.{favicon_type}" />
<link rel="manifest" href="{asset_prefix}/site.webmanifest" />
"""
    )

    for sheet in ("tokens", "shell", "workspace", "transfers", "preview"):
        ui.add_css(STATIC_DIR / f"{sheet}.css")
    if assets:
        ui.add_head_html(f'<link rel="stylesheet" href="{assets}/theme.css" />')
    ui.add_css(
        f"""
:root {{
  --stardrive-page: {active_theme.background};
  --stardrive-text: {active_theme.text_primary};
  --sd-secondary: {active_theme.text_secondary};
  --sd-muted: {active_theme.text_muted};
}}
"""
    )


def theme_colors(theme: type[Theme]) -> dict[str, str]:
    theme_instance = theme()
    return dict(
        primary=theme_instance.primary,
        secondary=theme_instance.secondary,
        accent=theme_instance.accent,
        dark=theme_instance.dark,
        dark_page=theme_instance.dark_background,
        positive=theme_instance.positive,
        negative=theme_instance.negative,
        warning=theme_instance.warning,
        info=theme_instance.info,
    )


def theme() -> type[Theme]:
    return _current_theme
