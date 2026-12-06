"""Konfiguracja i stałe dla aplikacji"""

from pathlib import Path
from src import APP_NAME_SHORT, APP_AUTHOR

# Ścieżki katalogów ikon w systemie
DEFAULT_ICONS_DIR: Path = Path("~/.local/share/icons").expanduser()
SYSTEM_ICONS_DIR: Path = Path("/usr/share/icons")

# Obsługiwane rozszerzenia plików wektorowych
SUPPORTED_EXTENSIONS: tuple[str, ...] = (".svg",)

# Domyślne wartości konfiguracji motywu
DEFAULT_COMMENT: str = f"User made Icon Theme, generated using {APP_NAME_SHORT} by {APP_AUTHOR}"
DEFAULT_INHERITS: str = "hicolor,Adwaita"

# Słownik kontekstów specyfikacji ikon
# Klucz: nazwa katalogu roboczego
# Wartość: pole Context w pliku index.theme
CONTEXTS: dict[str, str] = {
    "actions": "Actions",
    "apps": "Applications",
    "categories": "Categories",
    "devices": "Devices",
    "mimetypes": "MimeTypes",
    "places": "Places",
    "status": "Status",
    "emblems": "Emblems",
    "ui": "UI",
    }