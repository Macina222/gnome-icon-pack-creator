import tempfile
import unittest
from pathlib import Path

from src.config import CONTEXTS, DEFAULT_COMMENT, DEFAULT_INHERITS
from src.core.project import (
    InvalidThemeError,
    LoadedIcon,
    ProjectNotFoundError,
    ThemeProject,
    create_new_theme_project,
    load_theme_project,
    save_theme_project,
)


class TestProject(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_create_new_theme_project_structure(self):
        theme_path = create_new_theme_project("Nordic Dark", self.base_dir)

        self.assertTrue(theme_path.exists())
        self.assertEqual(theme_path.name, "Nordic-Dark")

        # Sprawdzenie obecności podkatalogów scalable/<context>
        for context in CONTEXTS:
            context_dir = theme_path / "scalable" / context
            self.assertTrue(context_dir.is_dir(), f"Brak katalogu {context_dir}")

        # Sprawdzenie pliku index.theme
        index_file = theme_path / "index.theme"
        self.assertTrue(index_file.is_file())
        content = index_file.read_text(encoding="utf-8")
        self.assertIn("[Icon Theme]", content)
        self.assertIn("Name=Nordic Dark", content)
        self.assertIn(f"Inherits={DEFAULT_INHERITS}", content)
        self.assertIn("[scalable/apps]", content)

    def test_create_theme_empty_name_validation(self):
        with self.assertRaises(ValueError):
            create_new_theme_project("", self.base_dir)

        with self.assertRaises(ValueError):
            create_new_theme_project("   ", self.base_dir)

    def test_create_theme_path_traversal_validation(self):
        with self.assertRaises(ValueError):
            create_new_theme_project("../../escape", self.base_dir)

        with self.assertRaises(ValueError):
            create_new_theme_project("nested/theme", self.base_dir)

    def test_load_theme_project_success(self):
        theme_path = create_new_theme_project("Solarized", self.base_dir)

        # Dodajmy przykładowy plik SVG do scalable/apps
        svg_file = theme_path / "scalable" / "apps" / "terminal.svg"
        svg_file.write_text("<svg></svg>", encoding="utf-8")

        project = load_theme_project(theme_path)
        self.assertEqual(project.name, "Solarized")
        self.assertEqual(project.comment, DEFAULT_COMMENT)
        self.assertEqual(len(project.icons), 1)
        self.assertEqual(project.icons[0].context, "apps")
        self.assertEqual(project.icons[0].icon_name, "terminal")
        self.assertEqual(project.icons[0].filepath, svg_file)

    def test_load_theme_project_not_found(self):
        with self.assertRaises(ProjectNotFoundError):
            load_theme_project(self.base_dir / "nonexistent-theme")

    def test_load_theme_project_missing_index_theme(self):
        dummy_dir = self.base_dir / "broken-theme"
        dummy_dir.mkdir()
        with self.assertRaises(InvalidThemeError):
            load_theme_project(dummy_dir)

    def test_save_theme_project_and_clean_orphans(self):
        source_svg = self.base_dir / "source.svg"
        source_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>', encoding="utf-8")

        theme_path = self.base_dir / "Custom-Theme"
        project = ThemeProject(
            path=theme_path,
            name="Custom Theme",
            comment="Opis testowy",
            inherits=DEFAULT_INHERITS,
            icons=[
                LoadedIcon(context="apps", icon_name="firefox", filepath=source_svg),
                LoadedIcon(context="places", icon_name="folder", filepath=source_svg),
            ],
        )

        saved_dir, count = save_theme_project(project, update_cache=False)
        self.assertEqual(saved_dir, theme_path)
        self.assertEqual(count, 2)
        self.assertTrue((theme_path / "scalable" / "apps" / "firefox.svg").is_file())
        self.assertTrue((theme_path / "scalable" / "places" / "folder.svg").is_file())

        # Ponowny zapis po usunięciu jednej ikony z listy (test SameFileError + clean_orphans)
        reloaded = load_theme_project(theme_path)
        reloaded.icons = [icon for icon in reloaded.icons if icon.icon_name == "firefox"]

        _, count_after = save_theme_project(reloaded, clean_orphans=True, update_cache=False)
        self.assertEqual(count_after, 1)
        self.assertTrue((theme_path / "scalable" / "apps" / "firefox.svg").is_file())
        self.assertFalse((theme_path / "scalable" / "places" / "folder.svg").exists())

    def _write_svg(self, path: Path, marker: str) -> Path:
        path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg"><!--{marker}--></svg>', encoding="utf-8")
        return path

    def test_save_theme_project_swapped_names_keep_both_icons(self):
        theme_path = self.base_dir / "Swap"
        project = ThemeProject(
            path=theme_path, name="Swap", comment="", inherits=DEFAULT_INHERITS,
            icons=[
                LoadedIcon("apps", "a", self._write_svg(self.base_dir / "a.svg", "A")),
                LoadedIcon("apps", "b", self._write_svg(self.base_dir / "b.svg", "B")),
            ],
        )
        save_theme_project(project, update_cache=False)

        # Zamiana nazw w wczytanym motywie: źródła leżą w katalogu motywu
        reloaded = load_theme_project(theme_path)
        reloaded.icons[0].icon_name, reloaded.icons[1].icon_name = "b", "a"
        save_theme_project(reloaded, update_cache=False)

        apps_dir = theme_path / "scalable" / "apps"
        self.assertIn("<!--B-->", (apps_dir / "a.svg").read_text(encoding="utf-8"))
        self.assertIn("<!--A-->", (apps_dir / "b.svg").read_text(encoding="utf-8"))

    def test_save_with_missing_source_changes_nothing(self):
        theme_path = self.base_dir / "Safe"
        project = ThemeProject(
            path=theme_path, name="Safe", comment="", inherits=DEFAULT_INHERITS,
            icons=[LoadedIcon("apps", "a", self._write_svg(self.base_dir / "a.svg", "A"))],
        )
        save_theme_project(project, update_cache=False)
        index_before = (theme_path / "index.theme").read_text(encoding="utf-8")

        # Druga ikona wskazuje na usunięty plik: zapis ma się przerwać przed jakąkolwiek zmianą
        reloaded = load_theme_project(theme_path)
        reloaded.comment = "zmieniony"
        reloaded.icons = [
            LoadedIcon("places", "b", self._write_svg(self.base_dir / "b.svg", "B")),
            LoadedIcon("apps", "c", self.base_dir / "missing.svg"),
        ]
        with self.assertRaisesRegex(FileNotFoundError, "missing.svg"):
            save_theme_project(reloaded, update_cache=False)

        self.assertEqual((theme_path / "index.theme").read_text(encoding="utf-8"), index_before)
        self.assertTrue((theme_path / "scalable" / "apps" / "a.svg").is_file())
        self.assertFalse((theme_path / "scalable" / "places" / "b.svg").exists())

    def _save_with_aliases(self) -> Path:
        """Motyw z jednym plikiem użytym trzykrotnie (w tym w innym kontekście) i jedną zwykłą ikoną."""
        shared = self._write_svg(self.base_dir / "shared.svg", "SHARED")
        theme_path = self.base_dir / "Aliases"
        project = ThemeProject(
            path=theme_path, name="Aliases", comment="", inherits=DEFAULT_INHERITS,
            icons=[
                LoadedIcon("apps", "org.gnome.Nautilus", shared),
                LoadedIcon("apps", "system-file-manager", shared),
                LoadedIcon("places", "folder", shared),
                LoadedIcon("apps", "other", self._write_svg(self.base_dir / "other.svg", "OTHER")),
            ],
        )
        _, count = save_theme_project(project, update_cache=False)
        self.assertEqual(count, 4)
        return theme_path

    def test_save_shared_source_creates_relative_symlinks(self):
        theme_path = self._save_with_aliases()
        apps_dir = theme_path / "scalable" / "apps"
        primary = apps_dir / "org.gnome.Nautilus.svg"

        self.assertTrue(primary.is_file())
        self.assertFalse(primary.is_symlink())
        self.assertFalse((apps_dir / "other.svg").is_symlink())

        same_ctx = apps_dir / "system-file-manager.svg"
        cross_ctx = theme_path / "scalable" / "places" / "folder.svg"
        self.assertTrue(same_ctx.is_symlink())
        self.assertEqual(str(same_ctx.readlink()), "org.gnome.Nautilus.svg")
        self.assertTrue(cross_ctx.is_symlink())
        self.assertEqual(str(cross_ctx.readlink()), "../apps/org.gnome.Nautilus.svg")
        self.assertIn("<!--SHARED-->", cross_ctx.read_text(encoding="utf-8"))

    def test_resave_loaded_aliases_keeps_structure(self):
        theme_path = self._save_with_aliases()
        reloaded = load_theme_project(theme_path)
        self.assertEqual(len(reloaded.icons), 4)

        _, count = save_theme_project(reloaded, update_cache=False)
        self.assertEqual(count, 4)

        apps_dir = theme_path / "scalable" / "apps"
        links = sorted(p.name for p in theme_path.glob("scalable/*/*.svg") if p.is_symlink())
        self.assertEqual(len(links), 2)
        real = [p for p in theme_path.glob("scalable/*/*.svg") if not p.is_symlink()]
        self.assertEqual(len(real), 2)
        self.assertIn("<!--SHARED-->", (apps_dir / "system-file-manager.svg").read_text(encoding="utf-8"))

    def test_removing_primary_promotes_alias_to_regular_file(self):
        theme_path = self._save_with_aliases()
        reloaded = load_theme_project(theme_path)
        reloaded.icons = [i for i in reloaded.icons if i.icon_name != "org.gnome.Nautilus"]
        save_theme_project(reloaded, update_cache=False)

        self.assertFalse((theme_path / "scalable" / "apps" / "org.gnome.Nautilus.svg").exists())
        folder = theme_path / "scalable" / "places" / "folder.svg"
        manager = theme_path / "scalable" / "apps" / "system-file-manager.svg"
        # Grupa zachowuje kolejność listy (konteksty wczytywane alfabetycznie): apps przed places
        self.assertFalse(manager.is_symlink())
        self.assertTrue(folder.is_symlink())
        self.assertIn("<!--SHARED-->", folder.read_text(encoding="utf-8"))

    def test_replacing_alias_with_own_file_does_not_touch_primary(self):
        theme_path = self._save_with_aliases()
        reloaded = load_theme_project(theme_path)
        for icon in reloaded.icons:
            if icon.icon_name == "folder":
                icon.filepath = self._write_svg(self.base_dir / "folder.svg", "FOLDER")
        save_theme_project(reloaded, update_cache=False)

        folder = theme_path / "scalable" / "places" / "folder.svg"
        primary = theme_path / "scalable" / "apps" / "org.gnome.Nautilus.svg"
        self.assertFalse(folder.is_symlink())
        self.assertIn("<!--FOLDER-->", folder.read_text(encoding="utf-8"))
        self.assertIn("<!--SHARED-->", primary.read_text(encoding="utf-8"))

    def test_load_skips_broken_symlinks(self):
        theme_path = create_new_theme_project("Broken", self.base_dir)
        (theme_path / "scalable" / "apps" / "dangling.svg").symlink_to("missing.svg")
        self.assertEqual(load_theme_project(theme_path).icons, [])

    def test_save_rejects_icon_name_with_path_separator(self):
        project = ThemeProject(
            path=self.base_dir / "Bad", name="Bad", comment="", inherits=DEFAULT_INHERITS,
            icons=[LoadedIcon("apps", "../escape", self._write_svg(self.base_dir / "a.svg", "A"))],
        )
        with self.assertRaises(ValueError):
            save_theme_project(project, update_cache=False)
        self.assertFalse((self.base_dir / "Bad").exists())

    def test_save_keeps_foreign_dirs_and_index_entries(self):
        theme_path = self.base_dir / "Foreign"
        icon = self._write_svg(self.base_dir / "a.svg", "A")
        save_theme_project(
            ThemeProject(theme_path, "Foreign", "", DEFAULT_INHERITS, [LoadedIcon("apps", "a", icon)]),
            update_cache=False,
        )
        # Motyw z katalogami, których aplikacja nie obsługuje (jak pobrany z internetu)
        (theme_path / "scalable" / "emotes").mkdir()
        emote = self._write_svg(theme_path / "scalable" / "emotes" / "smile.svg", "SMILE")
        (theme_path / "48x48" / "apps").mkdir(parents=True)
        index = theme_path / "index.theme"
        index.write_text(
            index.read_text(encoding="utf-8").replace("Directories=", "Directories=48x48/apps,scalable/emotes,")
            + "Example=folder\n\n[48x48/apps]\nSize=48\nContext=Applications\nType=Fixed\n",
            encoding="utf-8",
        )

        save_theme_project(load_theme_project(theme_path), update_cache=False)

        self.assertTrue(emote.is_file())
        content = index.read_text(encoding="utf-8")
        self.assertTrue(content.startswith("[Icon Theme]"))
        self.assertIn("Directories=48x48/apps,scalable/emotes,scalable/actions", content)
        self.assertIn("[48x48/apps]", content)
        self.assertIn("Example=folder", content)

    def test_percent_sign_in_comment_saves_and_loads(self):
        theme_path = self.base_dir / "Percent"
        project = ThemeProject(
            theme_path, "Percent", "100% custom", DEFAULT_INHERITS,
            [LoadedIcon("apps", "a", self._write_svg(self.base_dir / "a.svg", "A"))],
        )
        save_theme_project(project, update_cache=False)
        self.assertEqual(load_theme_project(theme_path).comment, "100% custom")

    def test_save_loaded_theme_writes_to_its_own_dir(self):
        # Katalog "my-icons" z Name=My Icons nie może trafić do nowego katalogu "My-Icons"
        theme_path = self.base_dir / "my-icons"
        project = ThemeProject(
            path=theme_path, name="my-icons", comment="", inherits=DEFAULT_INHERITS,
            icons=[LoadedIcon("apps", "a", self._write_svg(self.base_dir / "a.svg", "A"))],
        )
        save_theme_project(project, update_cache=False)

        reloaded = load_theme_project(theme_path)
        reloaded.name = "My Icons"
        saved_dir, _ = save_theme_project(reloaded, update_cache=False)

        self.assertEqual(saved_dir, theme_path.resolve())
        self.assertFalse((self.base_dir / "My-Icons").exists())
        self.assertEqual(load_theme_project(theme_path).name, "My Icons")
        self.assertTrue((theme_path / "scalable" / "apps" / "a.svg").is_file())


if __name__ == "__main__":
    unittest.main()
