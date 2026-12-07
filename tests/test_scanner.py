import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.config import CONTEXTS
from src.core.scanner import (
    build_suggestions,
    scan_available_themes,
    scan_installed_apps,
    scan_system_icons,
)


class TestScanner(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_path = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_scan_installed_apps_mocked(self):
        app_dir = self.base_path / "applications"
        app_dir.mkdir()

        # Plik 1: Standardowa ikona
        desktop1 = app_dir / "app1.desktop"
        desktop1.write_text(
            "[Desktop Entry]\n"
            "Name=Calculator\n"
            "Exec=calc\n"
            "Icon=org.gnome.Calculator\n"
            "Type=Application\n",
            encoding="utf-8",
        )

        # Plik 2: Ikona z bezwzględną ścieżką (pomijana zgodnie ze specyfikacją)
        desktop2 = app_dir / "app2.desktop"
        desktop2.write_text(
            "[Desktop Entry]\n"
            "Name=App 2\n"
            "Icon=/opt/app/icon.png\n",
            encoding="utf-8",
        )

        # Plik 3: Brak linii Icon
        desktop3 = app_dir / "app3.desktop"
        desktop3.write_text(
            "[Desktop Entry]\n"
            "Name=App 3\n",
            encoding="utf-8",
        )

        result = scan_installed_apps(desktop_dirs=[app_dir])
        self.assertIn("org.gnome.Calculator", result)
        self.assertNotIn("/opt/app/icon.png", result)
        self.assertEqual(len(result), 1)

    def test_scan_installed_apps_skips_broken_symlink(self):
        app_dir = self.base_path / "applications"
        app_dir.mkdir()
        # Np. pozostałość po odinstalowanym Flatpaku
        (app_dir / "gone.desktop").symlink_to(self.base_path / "missing.desktop")
        (app_dir / "ok.desktop").write_text("[Desktop Entry]\nIcon=firefox\n", encoding="utf-8")

        self.assertEqual(scan_installed_apps(desktop_dirs=[app_dir]), {"firefox"})

    @patch("src.core.scanner.scan_system_icons")
    @patch("src.core.scanner.scan_installed_apps")
    def test_build_suggestions_sorts_and_takes_apps_from_desktop_files(self, mock_apps, mock_system):
        mock_apps.return_value = {"org.gnome.Terminal", "firefox"}
        mock_system.return_value = {"apps": {"ignored"}, "places": {"folder-videos", "folder"}}

        result = build_suggestions("Papirus")

        mock_system.assert_called_once_with("Papirus")
        self.assertEqual(set(result), set(CONTEXTS))
        self.assertEqual(result["apps"], ["firefox", "org.gnome.Terminal"])
        self.assertEqual(result["places"], ["folder", "folder-videos"])
        self.assertEqual(result["status"], [])

    def test_scan_installed_apps_uses_xdg_dirs(self):
        # Domyślne katalogi pochodzą z XDG_DATA_HOME i XDG_DATA_DIRS (np. eksport Flatpak)
        home, flatpak = self.base_path / "home", self.base_path / "flatpak"
        for root, icon in ((home, "user.app"), (flatpak, "org.example.Flatpak")):
            (root / "applications").mkdir(parents=True)
            (root / "applications" / "x.desktop").write_text(f"[Desktop Entry]\nIcon={icon}\n", encoding="utf-8")

        env = {"XDG_DATA_HOME": str(home), "XDG_DATA_DIRS": str(flatpak)}
        with patch.dict(os.environ, env):
            self.assertEqual(scan_installed_apps(), {"user.app", "org.example.Flatpak"})

    def test_scan_system_icons_mocked(self):
        theme_dir = self.base_path / "CustomTheme"
        (theme_dir / "scalable" / "places").mkdir(parents=True)
        (theme_dir / "48x48" / "status").mkdir(parents=True)

        (theme_dir / "scalable" / "places" / "folder-documents.svg").write_text("<svg/>")
        (theme_dir / "48x48" / "status" / "battery-full.png").write_text("png")

        icons = scan_system_icons("CustomTheme", base_icons_dir=self.base_path)
        self.assertIn("folder-documents", icons["places"])
        self.assertIn("battery-full", icons["status"])
        self.assertNotIn("apps", icons)

    def test_scan_system_icons_nonexistent(self):
        icons = scan_system_icons("NonExistentTheme", base_icons_dir=self.base_path)
        self.assertIsInstance(icons, dict)
        self.assertNotIn("apps", icons)
        self.assertEqual(icons["places"], set())

    def test_scan_available_themes(self):
        papirus = self.base_path / "Papirus-Dark"
        papirus.mkdir()
        (papirus / "index.theme").write_text(
            "[Icon Theme]\nName=Papirus Dark\nDirectories=48x48/apps\n",
            encoding="utf-8",
        )

        adwaita = self.base_path / "Adwaita"
        adwaita.mkdir()
        (adwaita / "index.theme").write_text(
            "[Icon Theme]\nName=Adwaita\nDirectories=scalable/apps\n",
            encoding="utf-8",
        )

        cursors_only = self.base_path / "Bibata-Cursors"
        (cursors_only / "cursors").mkdir(parents=True)
        (cursors_only / "index.theme").write_text(
            "[Icon Theme]\nName=Bibata Cursors\n",
            encoding="utf-8",
        )

        (self.base_path / "not-a-theme").mkdir()

        broken = self.base_path / "BrokenTheme"
        broken.mkdir()
        (broken / "index.theme").write_text("invalid-ini-without-section", encoding="utf-8")

        result = scan_available_themes(icons_dirs=[self.base_path, self.base_path / "missing"])
        self.assertEqual(result, ["Adwaita", "Papirus-Dark"])

if __name__ == "__main__":
    unittest.main()
