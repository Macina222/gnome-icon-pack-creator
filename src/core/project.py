import configparser
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from dataclasses import dataclass, field
from src.config import (
    CONTEXTS,
    DEFAULT_COMMENT,
    DEFAULT_ICONS_DIR,
    DEFAULT_INHERITS,
)
from src.core.svg_handler import (
    InvalidContextError,
    add_alias_to_theme,
    add_icon_to_theme,
    icon_dest_path,
    validate_svg,
)

logger = logging.getLogger(__name__)

class ProjectNotFoundError(FileNotFoundError):
    pass

class InvalidThemeError(ValueError):
    pass

@dataclass
class LoadedIcon:
    """Pojedyncza ikona SVG odczytana z istniejącego motywu."""
    context: str
    icon_name: str
    filepath: Path

@dataclass
class ThemeProject:
    """Pełne dane wczytanego projektu motywu ikon."""
    path: Path
    name: str
    comment: str
    inherits: str
    icons: list[LoadedIcon] = field(default_factory=list)

def _resolve_theme_dir(name: str, base_dir: str | Path) -> tuple[Path, Path]:
    """Waliduje nazwę motywu i zwraca bezpieczną ścieżkę bazową oraz katalog motywu."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Nazwa motywu nie może być pusta.")

    theme_slug = clean_name.replace(" ", "-")
    if "/" in theme_slug or "\\" in theme_slug or ".." in theme_slug:
        raise ValueError(f"Nieprawidłowa nazwa motywu: {name}")

    base_path = Path(base_dir).expanduser().resolve()
    theme_dir = (base_path / theme_slug).resolve()

    if not theme_dir.is_relative_to(base_path) or theme_dir == base_path:
        raise ValueError(f"Ścieżka motywu wykracza poza katalog bazowy: {theme_dir}")

    return base_path, theme_dir

def create_new_theme_project(
    name: str,
    output_dir: str | Path = DEFAULT_ICONS_DIR,
    comment: str = DEFAULT_COMMENT,
    inherits: str = DEFAULT_INHERITS,
) -> Path:
    _, theme_dir = _resolve_theme_dir(name, output_dir)
    _write_theme_files(theme_dir, name, comment, inherits)
    return theme_dir

def _write_theme_files(theme_dir: Path, name: str, comment: str, inherits: str) -> None:
    """Tworzy katalogi scalable/<kontekst> i zapisuje index.theme w podanym katalogu.

    Istniejący index.theme jest aktualizowany, a nie zastępowany: obce katalogi (np. 48x48/apps,
    scalable/emotes), ich sekcje i dodatkowe klucze zostają nietknięte.
    """
    # Tworzenie podkatalogów
    for context in CONTEXTS:
        (theme_dir / "scalable" / context).mkdir(parents=True, exist_ok=True)

    theme_file = theme_dir / "index.theme"
    config = _new_config()
    try:
        config.read(theme_file, encoding="utf-8")
    except configparser.Error as err:
        logger.warning(f"_write_theme_files: unreadable {theme_file}, writing a fresh one: {err}")
        config = _new_config()
    if "Icon Theme" not in config:
        config = _new_config()  # sekcja [Icon Theme] musi być pierwsza w pliku
        config["Icon Theme"] = {}

    theme_section = config["Icon Theme"]
    existing_dirs = [d.strip() for d in theme_section.get("Directories", "").split(",") if d.strip()]
    our_dirs = [f"scalable/{context}" for context in CONTEXTS]
    theme_section["Name"] = name.strip()
    theme_section["Comment"] = comment
    theme_section["Inherits"] = inherits
    theme_section["Directories"] = ",".join(dict.fromkeys(existing_dirs + our_dirs))

    for ctx, context_name in CONTEXTS.items():
        section_name = f"scalable/{ctx}"
        if section_name in config:
            continue  # nie nadpisujemy ustawień rozmiaru z istniejącego motywu
        config[section_name] = {
            "Context": context_name,
            "Size": "48",
            "MinSize": "8",
            "MaxSize": "512",
            "Type": "Scalable",
        }

    with open(theme_file, "w", encoding="utf-8") as f:
        config.write(f, space_around_delimiters=False)


def _new_config() -> configparser.ConfigParser:
    """ConfigParser dla index.theme: bez interpolacji (znak % w opisie) i z zachowaniem wielkości liter."""
    config = configparser.ConfigParser(interpolation=None)
    config.optionxform = str
    return config

def load_theme_project(theme_dir: str | Path) -> ThemeProject:
    """Wczytuje istniejący motyw ikon z dysku wraz z listą plików SVG.

    Args:
        theme_dir: Ścieżka do głównego katalogu motywu (zawierającego index.theme).

    Returns:
        ThemeProject: Obiekt z metadanymi motywu oraz listą znalezionych ikon.

    Raises:
        ProjectNotFoundError: Gdy wskazany katalog nie istnieje.
        InvalidThemeError: Gdy brakuje pliku index.theme lub ma on błędną składnię.
    """

    project_dir = Path(theme_dir).expanduser().resolve()

    # Walidacja ścieżki katalogu
    if not project_dir.exists() or not project_dir.is_dir():
        raise ProjectNotFoundError(f"Projekt {theme_dir} nie istnieje")

    index_file = project_dir / "index.theme"
    if not index_file.is_file():
        raise InvalidThemeError(f"Projekt {theme_dir} nie posiada pliku index.theme")

    # Parsowanie pliku index.theme
    config = _new_config()

    try:
        config.read(index_file, encoding="utf-8")
    except configparser.Error as e:
        raise InvalidThemeError(f"Błąd czytania pliku index.theme: {index_file}: {e}") from e

    if "Icon Theme" not in config:
        raise InvalidThemeError(f"Plik {index_file} nie zawiera sekcji [Icon Theme]")

    theme_section = config["Icon Theme"]
    name = theme_section.get("Name", project_dir.name).strip()
    comment = theme_section.get("Comment", DEFAULT_COMMENT).strip()
    inherits = theme_section.get("Inherits", DEFAULT_INHERITS).strip()

    # Skanowanie katalogów scalable
    loaded_icons: list[LoadedIcon] = []

    for context in CONTEXTS:
        context_dir = project_dir / "scalable" / context
        if not context_dir.is_dir():
            continue

        for svg in sorted(context_dir.glob("*.svg")):
            # Alias (symlink) wczytujemy jak zwykłą ikonę: rozwiązuje się do tego samego pliku co oryginał,
            # więc przy zapisie wróci do tej samej grupy. Zerwane dowiązania pomijamy.
            if not svg.exists():
                logger.warning(f"load_theme_project: skipping broken symlink {svg}")
                continue
            loaded_icons.append(
                LoadedIcon(
                    context=context,
                    icon_name=svg.stem,
                    filepath=svg,
                )
            )

    return ThemeProject(
        path=project_dir,
        name=name,
        comment=comment,
        inherits=inherits,
        icons=loaded_icons,
    )

def save_theme_project(
        project: ThemeProject,
        clean_orphans: bool = True,
        update_cache: bool = True,
) -> tuple[Path, int]:
    """Buduje lub aktualizuje motyw ikon na dysku na podstawie obiektu ThemeProject.

    Mapowania wskazujące na ten sam plik źródłowy tworzą grupę: pierwsze z nich (w kolejności listy)
    zapisywane jest jako zwykły plik, pozostałe jako względne dowiązania symboliczne (aliasy).

    Args:
        project: Obiekt projektu z metadanymi oraz listą mapowań LoadedIcon.
        clean_orphans: Jeśli True, usuwa z katalogu scalable/ pliki .svg nieobecne w projekcie.
        update_cache: Jeśli True, wywołuje gtk-update-icon-cache dla katalogu motywu.

    Returns:
        Krotka (ścieżka_katalogu_motywu, liczba_zapisanych_ikon).
    """
    # Istniejący katalog (wczytany motyw) ma pierwszeństwo: jego nazwa nie musi pasować do Name=
    if project.path.is_dir():
        project_dir = project.path.resolve()
    else:
        _, project_dir = _resolve_theme_dir(project.name, project.path.parent)

    expected_files: set[Path] = set()
    saved_count = 0

    with tempfile.TemporaryDirectory() as staging:
        # Najpierw walidacja wszystkich źródeł: błąd w jednym pliku nie może zostawić motywu w połowie zapisu.
        # Pliki z wnętrza motywu kopiujemy na bok, bo inna ikona może je nadpisać przed odczytem
        # (np. zamiana nazw a <-> b)
        # Grupowanie po rozwiązanej ścieżce źródła: alias wczytany z motywu rozwiązuje się do oryginału.
        groups: dict[Path, list[LoadedIcon]] = {}
        for icon in project.icons:
            if not icon.context or not icon.icon_name:
                continue
            if icon.context not in CONTEXTS:
                raise InvalidContextError(f"Nieznany kontekst '{icon.context}' dla ikony {icon.icon_name}")
            icon_dest_path(project_dir, icon.context, icon.icon_name)  # walidacja nazwy przed zapisem
            groups.setdefault(validate_svg(icon.filepath), []).append(icon)

        to_write: list[tuple[Path, list[LoadedIcon]]] = []
        for index, (source, icons) in enumerate(groups.items()):
            if source.is_relative_to(project_dir):
                staged = Path(staging) / f"{index}.svg"
                shutil.copy2(source, staged)
                source = staged
            to_write.append((source, icons))

        _write_theme_files(project_dir, project.name, project.comment, project.inherits)

        for source, (primary, *aliases) in to_write:
            primary_path = add_icon_to_theme(
                project_dir=project_dir,
                context=primary.context,
                source_svg=source,
                icon_name=primary.icon_name,
            )
            expected_files.add(primary_path)
            saved_count += 1

            for alias in aliases:
                alias_path = add_alias_to_theme(
                    project_dir=project_dir,
                    context=alias.context,
                    icon_name=alias.icon_name,
                    target=primary_path,
                )
                expected_files.add(alias_path)
                saved_count += 1

    if clean_orphans:
        scalable_dir = project_dir / "scalable"
        if scalable_dir.is_dir():
            # Tylko konteksty obsługiwane przez aplikację: pliki w innych katalogach nie były wczytane,
            # więc ich brak w projekcie nie oznacza, że użytkownik je usunął.
            for existing_svg in (p for ctx in CONTEXTS for p in (scalable_dir / ctx).glob("*.svg")):
                # Bez resolve(): alias musi być porównany jako symlink, nie jako plik, na który wskazuje
                if existing_svg not in expected_files:
                    logger.debug(f"save_theme_project: removing orphan svg={existing_svg}")
                    existing_svg.unlink()

    if update_cache:
        try:
            subprocess.run(
                ["gtk-update-icon-cache", "-f", "-t", str(project_dir)],
                check=True,
                capture_output=True,
                text=True,
            )
            logger.debug(f"save_theme_project: icon cache updated for {project_dir}")
        except FileNotFoundError:
            logger.warning("gtk-update-icon-cache nie jest zainstalowane w systemie — pomijam.")
        except subprocess.CalledProcessError as err:
            logger.warning(f"gtk-update-icon-cache zakończyło się błędem: {err.stderr.strip()}")

    return project_dir, saved_count