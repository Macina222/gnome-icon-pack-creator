import os
import shutil
import logging
import xml.etree.ElementTree as ET
from pathlib import Path

from src.config import CONTEXTS, SUPPORTED_EXTENSIONS

logger = logging.getLogger(__name__)

class InvalidSVGError(ValueError):
    pass

class InvalidContextError(ValueError):
    pass

def validate_svg(filepath: str | Path) -> Path:
    logger.debug(f"validate_svg: filepath={filepath}")
    path = Path(filepath).expanduser().resolve()

    if not path.exists() or not path.is_file():
        logger.warning(f"validate_svg: file_not_found: {filepath}")
        raise FileNotFoundError(f"Plik nie istnieje: {path}")

    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        logger.warning(f"validate_svg: unsupported_extension: {path.suffix}")
        raise InvalidSVGError(f"Nieobsługiwane rozszerzenie pliku {path.suffix}")

    try:
        tree = ET.parse(str(path))
        root = tree.getroot()
    except ET.ParseError as e:
        logger.warning(f"validate_svg: invalid_xml: {path.name} -> {e}")
        raise InvalidSVGError(f"Nieprawidłowa składnia XML w pliku {path.name}: {e}") from e

    tag_name = root.tag.split("}")[-1] if "}" in root.tag else root.tag
    if tag_name.lower() != "svg":
        logger.warning(f"validate_svg: wrong_root_element: {path.name} -> <{tag_name}>")
        raise InvalidSVGError(
            f"Główny znacznik pliku {path.name} to '<{tag_name}>', oczekiwano '<svg>'."
        )

    # KLUCZOWE: bez tego `add_icon_to_theme` otrzyma None i wywoła TypeError w `shutil.copy2`.
    # Funkcja deklaruje `-> Path`, więc zawsze zwracamy poprawną ścieżkę po pomyślnym walidacji.
    return path

def icon_dest_path(project_dir: str | Path, context: str, icon_name: str) -> Path:
    """Zwraca ścieżkę scalable/<kontekst>/<nazwa>.svg w motywie (bez podążania za symlinkiem).

    Raises:
        InvalidContextError: Gdy kontekst nie należy do specyfikacji.
        ValueError: Gdy nazwa ikony jest pusta lub zawiera separator ścieżki.
    """
    if context not in CONTEXTS:
        logger.warning(f"icon_dest_path: invalid_context: {context}")
        raise InvalidContextError(
            f"Nieznany kontekst '{context}'. Dostępne: {', '.join(CONTEXTS.keys())}"
        )

    clean_name = icon_name.strip()
    if clean_name.lower().endswith(".svg"):
        clean_name = clean_name[:-4]
    if not clean_name or "/" in clean_name or "\\" in clean_name or clean_name in (".", ".."):
        raise ValueError(f"Nieprawidłowa nazwa ikony: {icon_name!r}")

    # Katalog rozwiązujemy, ale samego pliku nie: może to być symlink (alias)
    target_dir = (Path(project_dir) / "scalable" / context).resolve()
    return target_dir / f"{clean_name}.svg"


def _clear_dest(dest_path: Path) -> None:
    """Usuwa symlink z miejsca docelowego, aby zapis nie trafił do pliku, na który wskazuje."""
    if dest_path.is_symlink():
        dest_path.unlink()


def add_icon_to_theme(
    project_dir: str | Path,
    context: str,
    source_svg: str | Path,
    icon_name: str,
) -> Path:
    logger.debug(f"add_icon_to_theme: context={context} source={source_svg} name={icon_name}")
    dest_path = icon_dest_path(project_dir, context, icon_name)
    svg = validate_svg(source_svg)
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    if not dest_path.is_symlink() and svg == dest_path:
        return dest_path

    _clear_dest(dest_path)
    shutil.copy2(svg, dest_path)
    return dest_path


def add_alias_to_theme(
    project_dir: str | Path,
    context: str,
    icon_name: str,
    target: str | Path,
) -> Path:
    """Tworzy względny symlink scalable/<kontekst>/<nazwa>.svg wskazujący na plik `target` w motywie.

    Args:
        project_dir: Katalog motywu.
        context: Kontekst aliasu (może różnić się od kontekstu pliku docelowego).
        icon_name: Nazwa systemowa aliasu.
        target: Istniejący plik SVG w tym samym motywie.

    Returns:
        Ścieżka utworzonego symlinku.
    """
    logger.debug(f"add_alias_to_theme: context={context} name={icon_name} target={target}")
    dest_path = icon_dest_path(project_dir, context, icon_name)
    target_path = Path(target)
    if dest_path == target_path:
        return dest_path

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.is_symlink() or dest_path.exists():
        dest_path.unlink()
    dest_path.symlink_to(os.path.relpath(target_path, dest_path.parent))
    return dest_path
