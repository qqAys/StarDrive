from app.core.paths import STATIC_URL_PREFIX
from app.ui.theme.default import DefaultTheme


class LiqiTheme(DefaultTheme):
    brand_assets = f"{STATIC_URL_PREFIX}/themes/liqi"

    primary = "#6852E2"
    secondary = "#26638A"
    accent = "#963DA9"
    dark = "#211A4A"
    dark_background = "#15112E"
    background = "#F8F6FD"
    text_primary = "#211A42"
    text_secondary = "#514770"
    text_muted = "#68607F"
