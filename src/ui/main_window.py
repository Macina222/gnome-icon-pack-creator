import sys
import logging
import threading
from pathlib import Path
import gi

gi.require_version('Gtk', '4.0')
from gi.repository import Gtk, Gio, GLib

project_root = Path(__file__).resolve().parent.parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from src import __version__, APP_NAME_FULL, APP_AUTHOR, APP_ID, APP_NAME_SHORT
from src.core.svg_handler import InvalidSVGError, validate_svg
from src.config import (
    CONTEXTS,
    DEFAULT_COMMENT,
    DEFAULT_ICONS_DIR,
    DEFAULT_INHERITS,
)
from src.core.project import (
    InvalidThemeError,
    LoadedIcon,
    ProjectNotFoundError,
    ThemeProject,
    load_theme_project,
    save_theme_project,
)
from src.i18n import get_language, set_language, t
from src.core.scanner import build_suggestions, scan_available_themes
from src.ui.icon_browser_dialog import IconBrowserDialog

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


class IconRow(Gtk.ListBoxRow):
    """Reprezentuje wiersz mapowania: Ikona systemowa -> Nowa ikona SVG."""

    def __init__(
        self,
        filepath: str,
        suggestions_map: dict[str, list[str]],
        initial_context: str | None = None,
        initial_name: str | None = None,
        *args,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.filepath = str(filepath)
        # Klucz grupowania aliasów: symlink wczytany z motywu rozwiązuje się do oryginalnego pliku
        self.source_key: Path = Path(filepath).resolve()
        self.filename = self.source_key.name
        self.suggestions_map = suggestions_map
        self._pending_initial_name = initial_name
        self.order_index: int = 0
        self.shared_count: int = 1

        row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row_box.set_margin_top(8)
        row_box.set_margin_bottom(8)
        row_box.set_margin_start(10)
        row_box.set_margin_end(10)

        # --- LEWA STRONA: IKONA SYSTEMOWA (CEL) ---
        # Lupa przeglądarki ikon
        self.btn_browse = Gtk.Button(icon_name="system-search-symbolic")
        self.btn_browse.add_css_class("flat")
        self.btn_browse.set_valign(Gtk.Align.CENTER)
        self.btn_browse.connect("clicked", self._on_browse_clicked)
        row_box.append(self.btn_browse)

        # 1. Wybór kontekstu (apps, status, places...)
        context_keys = list(self.suggestions_map.keys())
        self.context_dropdown = Gtk.DropDown(model=Gtk.StringList.new(context_keys))
        self.context_dropdown.set_valign(Gtk.Align.CENTER)
        self.context_dropdown.connect("notify::selected-item", self.on_context_changed)
        row_box.append(self.context_dropdown)

        # 2. Wyszukiwalny dropdown nazwy ikony systemowej
        expression = Gtk.PropertyExpression.new(Gtk.StringObject, None, "string")
        self.name_dropdown = Gtk.DropDown()
        self.name_dropdown.set_expression(expression)
        self.name_dropdown.set_hexpand(True)
        self.name_dropdown.set_enable_search(True)
        self.name_dropdown.set_valign(Gtk.Align.CENTER)
        self.name_dropdown.connect("notify::selected-item", self.on_name_changed)
        row_box.append(self.name_dropdown)

        # 4. Miniatura obecnej ikony z systemu
        self.target_preview = Gtk.Image.new_from_icon_name("image-missing")
        self.target_preview.set_pixel_size(48)
        row_box.append(self.target_preview)

        # --- ŚRODEK: STRZAŁKA ZASTĄPIENIA ---
        arrow = Gtk.Image.new_from_icon_name("go-next-symbolic")
        arrow.add_css_class("dim-label")
        row_box.append(arrow)

        # --- PRAWA STRONA: NOWA IKONA (Z PLIKU SVG) ---
        # 5. Miniatura nowego pliku SVG z dysku
        self.input_preview = Gtk.Image.new_from_file(self.filepath)
        self.input_preview.set_pixel_size(48)
        row_box.append(self.input_preview)

        # 6. Nazwa dodanego pliku SVG
        self.filename_label = Gtk.Label(
            label=f"<b>{GLib.markup_escape_text(self.filename)}</b>",
            use_markup=True,
        )
        self.filename_label.set_halign(Gtk.Align.START)
        self.filename_label.set_width_chars(18)
        self.filename_label.set_max_width_chars(18)
        self.filename_label.set_ellipsize(3)  # Pango.EllipsizeMode.END
        row_box.append(self.filename_label)

        # 7. Znaczek: plik SVG współdzielony z innymi mapowaniami (aliasy)
        self.alias_badge = Gtk.Image.new_from_icon_name("insert-link-symbolic")
        self.alias_badge.add_css_class("dim-label")
        self.alias_badge.set_visible(False)
        row_box.append(self.alias_badge)

        # 8. Przycisk dodania aliasu (kolejnej nazwy systemowej dla tego samego pliku)
        self.btn_alias = Gtk.Button(icon_name="edit-copy-symbolic")
        self.btn_alias.add_css_class("flat")
        self.btn_alias.set_valign(Gtk.Align.CENTER)
        row_box.append(self.btn_alias)

        # 9. Przycisk usuwania wiersza
        self.btn_remove = Gtk.Button(icon_name="user-trash-symbolic")
        self.btn_remove.add_css_class("destructive-action")
        self.btn_remove.add_css_class("flat")
        self.btn_remove.set_valign(Gtk.Align.CENTER)
        row_box.append(self.btn_remove)

        self.set_child(row_box)
        self.retranslate()

        # Inicjalizacja kontekstu (wczytanego z projektu lub domyślnego pierwszego)
        logger.debug(
            f"IconRow init filepath={filepath} initial_context={initial_context} "
            f"initial_name={initial_name} contexts={context_keys}"
        )
        if initial_context and initial_context in context_keys:
            context_idx = context_keys.index(initial_context)
            if context_idx == 0:
                # Indeks 0 jest już wybrany domyślnie przez GTK4 — sygnał nie zostanie wyemitowany
                self.on_context_changed(self.context_dropdown, None)
            else:
                self.context_dropdown.set_selected(context_idx)
        else:
            self.on_context_changed(self.context_dropdown, None)

    def retranslate(self) -> None:
        """Aktualizuje podpowiedzi wiersza po zmianie języka."""
        self.context_dropdown.set_tooltip_text(t("row.context.tooltip"))
        self.name_dropdown.set_tooltip_text(t("row.name.tooltip"))
        self.target_preview.set_tooltip_text(t("row.target_preview.tooltip"))
        self.input_preview.set_tooltip_text(t("row.input_preview.tooltip"))
        self.filename_label.set_tooltip_text(t("row.filename.tooltip", filepath=self.filepath))
        self.btn_remove.set_tooltip_text(t("row.remove.tooltip"))
        self.btn_browse.set_tooltip_text(t("row.browse.tooltip"))
        self.btn_alias.set_tooltip_text(t("row.alias.tooltip"))
        self.alias_badge.set_tooltip_text(t("row.alias_badge.tooltip", count=self.shared_count))

    def set_shared_count(self, count: int) -> None:
        """Ustawia liczbę mapowań korzystających z tego samego pliku SVG i odświeża znaczek."""
        self.shared_count = count
        self.alias_badge.set_visible(count > 1)
        self.alias_badge.set_tooltip_text(t("row.alias_badge.tooltip", count=count))

    @classmethod
    def from_loaded_icon(
        cls,
        icon: LoadedIcon,
        suggestions_map: dict[str, list[str]],
    ) -> "IconRow":
        """Tworzy wiersz GUI bezpośrednio z obiektu domenowego LoadedIcon."""
        return cls(
            filepath=str(icon.filepath),
            suggestions_map=suggestions_map,
            initial_context=icon.context,
            initial_name=icon.icon_name,
        )

    def to_loaded_icon(self) -> LoadedIcon:
        """Serializuje aktualny stan widżetów wiersza do obiektu LoadedIcon."""
        return LoadedIcon(
            context=self.get_selected_context(),
            icon_name=self.get_selected_name(),
            filepath=Path(self.filepath),
        )

    def update_suggestions_map(self, suggestions_map: dict[str, list[str]]) -> None:
        """Odświeża listy podpowiedzi (np. po zakończeniu skanowania w tle) z zachowaniem wyboru."""
        current_context = self.get_selected_context()
        current_name = self.get_selected_name()

        self.suggestions_map = suggestions_map
        self._pending_initial_name = current_name or None

        context_keys = list(self.suggestions_map.keys())
        self.context_dropdown.set_model(Gtk.StringList.new(context_keys))

        if current_context and current_context in context_keys:
            context_idx = context_keys.index(current_context)
            if context_idx == 0:
                self.on_context_changed(self.context_dropdown, None)
            else:
                self.context_dropdown.set_selected(context_idx)
        else:
            self.on_context_changed(self.context_dropdown, None)

    def on_context_changed(self, dropdown: Gtk.DropDown, pspec) -> None:
        """Podmienia model podpowiedzi po zmianie kontekstu i zaznacza docelową nazwę."""
        selected_item = dropdown.get_selected_item()
        if not selected_item:
            return

        context = selected_item.get_string()
        new_suggestions = list(self.suggestions_map.get(context, []))

        target_name = self._pending_initial_name
        self._pending_initial_name = None

        if target_name and target_name not in new_suggestions:
            new_suggestions.insert(0, target_name)

        logger.debug(
            f"IconRow context changed: {context} suggestions_count={len(new_suggestions)} "
            f"target_name={target_name}"
        )
        self.name_dropdown.set_model(Gtk.StringList.new(new_suggestions))

        if target_name and target_name in new_suggestions:
            name_idx = new_suggestions.index(target_name)
            if name_idx != 0:
                self.name_dropdown.set_selected(name_idx)
            else:
                self.on_name_changed(self.name_dropdown, None)
        else:
            self.on_name_changed(self.name_dropdown, None)

        self.changed()

    def on_name_changed(self, dropdown: Gtk.DropDown, pspec) -> None:
        """Odświeża miniaturę ikony systemowej na podstawie wybranej nazwy."""
        selected_item = dropdown.get_selected_item()
        if selected_item:
            icon_name = selected_item.get_string()
            logger.debug(f"IconRow name changed: {icon_name}")
            self.target_preview.set_from_icon_name(icon_name)
        else:
            logger.debug("IconRow name changed: none")
            self.target_preview.set_from_icon_name("image-missing")

        self.changed()

    def get_selected_context(self) -> str:
        item = self.context_dropdown.get_selected_item()
        return item.get_string() if item else ""

    def get_selected_name(self) -> str:
        item = self.name_dropdown.get_selected_item()
        return item.get_string() if item else ""

    def _on_browse_clicked(self, button: Gtk.Button) -> None:
        """Otwiera okno przeglądarki ikon z bieżącym kontekstem."""
        root_window = self.get_root()
        dialog = IconBrowserDialog(
            parent=root_window,
            suggestions_map=self.suggestions_map,
            initial_context=self.get_selected_context(),
            on_icon_selected=self.set_icon_selection,
        )
        dialog.present()

    def set_icon_selection(self, context: str, icon_name: str) -> None:
        """Ustawia kontekst i nazwę ikony wybraną z okna przeglądarki."""
        context_keys = list(self.suggestions_map.keys())
        if context in context_keys:
            self._pending_initial_name = icon_name
            context_idx = context_keys.index(context)
            if self.context_dropdown.get_selected() == context_idx:
                # Jeśli kontekst jest ten sam, wymuszamy zaznaczenie nazwy
                self.on_context_changed(self.context_dropdown, None)
            else:
                self.context_dropdown.set_selected(context_idx)


class MainWindow(Gtk.ApplicationWindow):
    """Klasa głównego okna aplikacji"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.set_default_size(1200, 800)
        self.set_resizable(True)

        self.suggestions_map: dict[str, list[str]] = {ctx: [] for ctx in CONTEXTS}
        self._available_themes: list[str] = []
        self._current_project_dir: Path | None = None
        self._updating_inherits_ui: bool = False
        self._next_icon_order_index: int = 0
        self._scanning_dialog: Gtk.Window | None = None
        self._ui_ready: bool = False

        self._setup_header_bar()
        self._setup_layout()

        self._ui_ready = True
        self.retranslate()

        # Wyświetlamy modalne okienko oczekiwania i uruchamiamy skaner w tle
        self._show_scanning_dialog()
        self._start_database_load_thread()

    def _show_scanning_dialog(self) -> None:
        """Tworzy i wyświetla okno skanera ikon"""
        dialog = Gtk.Window(
            transient_for=self,
            modal=True,
            resizable=False,
            deletable=False,
        )
        dialog.set_title(t("scan.title"))
        dialog.set_default_size(320, 120)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(24)
        box.set_margin_bottom(24)
        box.set_margin_start(32)
        box.set_margin_end(32)
        box.set_valign(Gtk.Align.CENTER)
        box.set_halign(Gtk.Align.CENTER)

        spinner = Gtk.Spinner()
        spinner.set_size_request(32, 32)
        spinner.start()
        box.append(spinner)

        label = Gtk.Label(label=f"<b>{GLib.markup_escape_text(t('scan.heading'))}</b>",
                          use_markup=True)
        box.append(label)

        sub_label = Gtk.Label(label=t("scan.sublabel"))
        sub_label.add_css_class("dim-label")
        box.append(sub_label)

        dialog.set_child(box)
        self._scanning_dialog = dialog
        dialog.present()

    def _close_scanning_dialog(self) -> None:
        """Bezpiecznie zamyka okno skanowania, jeśli jest otwarte"""
        if self._scanning_dialog is not None:
            self._scanning_dialog.destroy()
            self._scanning_dialog = None

    def _start_database_load_thread(self) -> None:
        """Uruchamia wątek pracujący w tle, zapobiegając zamrożeniu okna (freezing)."""
        thread = threading.Thread(target=self._load_database_worker, daemon=True)
        thread.start()

    def _load_database_worker(self) -> None:
        """Praca wykonywana w tle (POZA głównym wątkiem GTK)."""
        logger.debug("thread_database_scan_begin")
        try:
            new_map = build_suggestions()
            available_themes = scan_available_themes()
        except Exception as err:
            logger.exception(f"thread_database_scan_failed: {err}")
            GLib.idle_add(self._on_database_load_failed, str(err))
            return

        GLib.idle_add(self._on_database_loaded, new_map, available_themes)

    def _on_database_loaded(
        self,
        new_map: dict[str, list[str]],
        available_themes: list[str],
    ) -> bool:
        """Odbiera dane z wątku i aktualizuje interfejs (WYKONYWANE W GŁÓWNYM WĄTKU)."""
        self.suggestions_map = new_map
        self._available_themes = available_themes
        self._populate_inherits_dropdown(available_themes)

        row = self.icons_listbox.get_first_child()
        while row is not None:
            if isinstance(row, IconRow):
                row.update_suggestions_map(new_map)
            row = row.get_next_sibling()

        self._close_scanning_dialog()
        logger.debug("thread_database_scan_success")
        return GLib.SOURCE_REMOVE

    def _on_database_load_failed(self, error: str) -> bool:
        """Zamyka okno oczekiwania w razie awarii skanera, aby nie zablokować aplikacji."""
        self._close_scanning_dialog()
        logger.error(f"Nie udało się zbudować bazy ikon: {error}")
        self._show_alert(t("alert.scan_error.title"), t("alert.scan_error.detail", err=error))
        return GLib.SOURCE_REMOVE

    def _setup_header_bar(self) -> None:
        """Tworzy natywny pasek tytułowy GNOME"""
        header_bar = Gtk.HeaderBar()
        self.set_titlebar(header_bar)

        self.about_btn = Gtk.Button(icon_name="dialog-information-symbolic")
        self.about_btn.add_css_class("flat")
        self.about_btn.connect("clicked", self.on_about_clicked)
        header_bar.pack_start(self.about_btn)

        # Przełącznik języka PL | EN
        self.lang_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.lang_box.add_css_class("linked")

        self.btn_lang_pl = Gtk.ToggleButton(label="PL")
        self.btn_lang_en = Gtk.ToggleButton(label="EN")
        self.btn_lang_en.set_group(self.btn_lang_pl)

        current_lang = get_language()
        self.btn_lang_pl.set_active(current_lang == "pl")
        self.btn_lang_en.set_active(current_lang == "en")

        self.btn_lang_pl.connect("toggled", self._on_language_toggled, "pl")
        self.btn_lang_en.connect("toggled", self._on_language_toggled, "en")

        self.lang_box.append(self.btn_lang_pl)
        self.lang_box.append(self.btn_lang_en)
        header_bar.pack_start(self.lang_box)

        self.build_btn = Gtk.Button()
        self.build_btn.add_css_class("suggested-action")
        self.build_btn.connect("clicked", self.on_button_clicked)
        header_bar.pack_end(self.build_btn)

    def _setup_layout(self) -> None:
        main_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        main_box.set_margin_top(20)
        main_box.set_margin_bottom(20)
        main_box.set_margin_start(20)
        main_box.set_margin_end(20)
        self.set_child(main_box)

        # 1. LEWY PANEL (Ustawienia motywu)
        left_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15)
        left_panel.set_size_request(300, -1)

        # Przyciski zarządzania projektem
        project_actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.btn_new_theme = Gtk.Button()
        self.btn_new_theme.set_hexpand(True)
        self.btn_new_theme.connect("clicked", self.on_new_theme_clicked)

        self.btn_load_theme = Gtk.Button()
        self.btn_load_theme.set_hexpand(True)
        self.btn_load_theme.connect("clicked", self.on_load_theme_clicked)

        project_actions_box.append(self.btn_new_theme)
        project_actions_box.append(self.btn_load_theme)
        left_panel.append(project_actions_box)

        self.settings_title = Gtk.Label(use_markup=True)
        self.settings_title.set_halign(Gtk.Align.START)
        left_panel.append(self.settings_title)

        # Pola formularza
        self.name_label = Gtk.Label(halign=Gtk.Align.START)
        self.theme_name_entry = Gtk.Entry()

        self.comment_label = Gtk.Label(halign=Gtk.Align.START)
        self.theme_comment_entry = Gtk.Entry()

        left_panel.append(self.name_label)
        left_panel.append(self.theme_name_entry)
        left_panel.append(self.comment_label)
        left_panel.append(self.theme_comment_entry)

        self.inherits_label = Gtk.Label(halign=Gtk.Align.START)
        inherits_expression = Gtk.PropertyExpression.new(Gtk.StringObject, None, "string")
        self.inherits_dropdown = Gtk.DropDown()
        self.inherits_dropdown.set_expression(inherits_expression)
        self.inherits_dropdown.set_enable_search(True)
        self.inherits_dropdown.connect("notify::selected-item", self._on_inherits_dropdown_changed)

        self.theme_inherits_entry = Gtk.Entry()
        self.theme_inherits_entry.set_text(DEFAULT_INHERITS)
        self.theme_inherits_entry.connect("changed", self._on_inherits_entry_changed)

        left_panel.append(self.inherits_label)
        left_panel.append(self.inherits_dropdown)
        left_panel.append(self.theme_inherits_entry)

        main_box.append(left_panel)

        # Separator wizualny
        separator = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        main_box.append(separator)

        # 2. PRAWY PANEL (Lista ikon)
        right_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        right_panel.set_hexpand(True)

        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.icons_title = Gtk.Label(use_markup=True)
        self.icons_title.set_hexpand(True)
        self.icons_title.set_halign(Gtk.Align.START)

        self.add_icon_btn = Gtk.Button()
        self.add_icon_btn.connect("clicked", self.on_add_svg_clicked)

        header_box.append(self.icons_title)
        header_box.append(self.add_icon_btn)
        right_panel.append(header_box)

        # Pasek narzędziowy (wyszukiwarka + sortowanie)
        toolbar_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        self.icons_search_entry = Gtk.SearchEntry()
        self.icons_search_entry.set_hexpand(True)
        self.icons_search_entry.connect("search-changed", self._on_icons_search_changed)
        toolbar_box.append(self.icons_search_entry)

        self.sort_dropdown = Gtk.DropDown()
        self.sort_dropdown.connect("notify::selected", self._on_sort_selected_changed)
        toolbar_box.append(self.sort_dropdown)

        right_panel.append(toolbar_box)

        # Scrollowana lista dodanych ikon
        scrolled_window = Gtk.ScrolledWindow()
        scrolled_window.set_vexpand(True)
        scrolled_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self.icons_listbox = Gtk.ListBox()
        self.icons_listbox.set_selection_mode(Gtk.SelectionMode.NONE)

        self.icons_listbox.set_filter_func(self._filter_icons)
        self.icons_listbox.set_sort_func(self._sort_icons)

        self.placeholder_label = Gtk.Label()
        self.placeholder_label.set_justify(Gtk.Justification.CENTER)
        self.placeholder_label.add_css_class("dim-label")
        self.icons_listbox.set_placeholder(self.placeholder_label)

        scrolled_window.set_child(self.icons_listbox)
        right_panel.append(scrolled_window)
        main_box.append(right_panel)

    def _on_icons_search_changed(self, entry: Gtk.SearchEntry):
        """Wywoływane przy wpisywaniu tekstu w wyszukiwarce"""
        self.icons_listbox.invalidate_filter()

    def _on_sort_selected_changed(self, dropdown: Gtk.DropDown, pspec):
        """Wywolywane przy zmianie opcji w menu sortowania, wymusza ponowne sortowanie wierszy"""
        self.icons_listbox.invalidate_sort()

    def _filter_icons(self, row: Gtk.ListBoxRow, *args) -> bool:
        """Sprawdza, czy dany wiersz spełnia kryteria wpisane w polu wyszukiwania"""
        if not isinstance(row, IconRow):
            return True
        query = self.icons_search_entry.get_text().strip().lower()
        if not query:
            return True

        target_name = row.get_selected_name().lower()
        context = row.get_selected_context().lower()
        filename = row.filename.lower()

        return query in target_name or query in context or query in filename

    def _sort_icons(self, row1: Gtk.ListBoxRow, row2: Gtk.ListBoxRow, *args) -> int:
        """Sortuje ikony według wybranego filtra"""
        if not isinstance(row1, IconRow) or not isinstance(row2, IconRow):
            return 0

        sort_mode = self.sort_dropdown.get_selected()

        # 0: domyślna kolejność dodania
        if sort_mode == 0:
            if row1.order_index < row2.order_index:
                return -1
            elif row1.order_index > row2.order_index:
                return 1
            return 0

        # 1: nazwa docelowa (A-Z)
        elif sort_mode == 1:
            val1 = row1.get_selected_name().lower()
            val2 = row2.get_selected_name().lower()

        # 2: Nazwa docelowa (Z-A)
        elif sort_mode == 2:
            val1 = row2.get_selected_name().lower()
            val2 = row1.get_selected_name().lower()

        # 3: Kontekst, a w ramach kontekstu nazwa ikony
        elif sort_mode == 3:
            ctx1 = row1.get_selected_context().lower()
            ctx2 = row2.get_selected_context().lower()
            if ctx1 != ctx2:
                return -1 if ctx1 < ctx2 else 1
            val1 = row1.get_selected_name().lower()
            val2 = row2.get_selected_name().lower()

        # 4: Nazwa pliku SVG (A-Z)
        elif sort_mode == 4:
            val1 = row1.filename.lower()
            val2 = row2.filename.lower()

        else:
            return 0

        if val1 < val2:
            return -1
        elif val1 > val2:
            return 1
        return 0

    def _on_language_toggled(self, button: Gtk.ToggleButton, lang: str) -> None:
        """Reaguje na przełączenie języka w pasku górnym i odświeża całe UI."""
        if not button.get_active():
            GLib.idle_add(self._ensure_one_language_active)
            return
        if not self._ui_ready or get_language() == lang:
            return
        set_language(lang)
        self.retranslate()

    def _ensure_one_language_active(self) -> bool:
        """Zapobiega odznaczeniu obu przycisków języka w grupie."""
        if not self.btn_lang_pl.get_active() and not self.btn_lang_en.get_active():
            if get_language() == "pl":
                self.btn_lang_pl.set_active(True)
            else:
                self.btn_lang_en.set_active(True)
        return GLib.SOURCE_REMOVE

    def retranslate(self) -> None:
        """Aktualizuje wszystkie etykiety, placeholdery i podpowiedzi po zmianie języka."""
        self.set_title(t("window.title"))
        self.about_btn.set_tooltip_text(t("header.about.tooltip"))
        self.lang_box.set_tooltip_text(t("header.lang.tooltip"))
        self.build_btn.set_label(t("header.build.label"))
        self.build_btn.set_tooltip_text(t("header.build.tooltip"))

        self.btn_new_theme.set_label(t("project.new.label"))
        self.btn_new_theme.set_tooltip_text(t("project.new.tooltip"))
        self.btn_load_theme.set_label(t("project.load.label"))
        self.btn_load_theme.set_tooltip_text(t("project.load.tooltip"))

        self.settings_title.set_markup(
            f"<b>{GLib.markup_escape_text(t('settings.title'))}</b>"
        )
        self.name_label.set_text(t("settings.name.label"))
        self.theme_name_entry.set_placeholder_text(t("settings.name.placeholder"))
        self.theme_name_entry.set_tooltip_text(t("settings.name.tooltip"))

        self.comment_label.set_text(t("settings.comment.label"))
        self.theme_comment_entry.set_placeholder_text(t("settings.comment.placeholder"))
        self.theme_comment_entry.set_tooltip_text(t("settings.comment.tooltip"))

        self.inherits_label.set_text(t("settings.inherits.label"))
        self.inherits_dropdown.set_tooltip_text(t("settings.inherits.dropdown_tooltip"))
        self.theme_inherits_entry.set_placeholder_text(t("settings.inherits.placeholder"))
        self.theme_inherits_entry.set_tooltip_text(t("settings.inherits.tooltip"))

        self.icons_title.set_markup(
            f"<b>{GLib.markup_escape_text(t('icons.title'))}</b>"
        )
        self.add_icon_btn.set_label(t("icons.add.label"))
        self.add_icon_btn.set_tooltip_text(t("icons.add.tooltip"))
        self.placeholder_label.set_text(t("icons.placeholder"))

        self.icons_search_entry.set_placeholder_text(t("icons.search.placeholder"))
        self.icons_search_entry.set_tooltip_text(t("icons.search.tooltip"))
        self.sort_dropdown.set_tooltip_text(t("icons.sort.tooltip"))

        current_sort_idx = self.sort_dropdown.get_selected()
        sort_labels = [
            t("icons.sort.default"),
            t("icons.sort.name_asc"),
            t("icons.sort.name_desc"),
            t("icons.sort.context"),
            t("icons.sort.filename_asc"),
        ]
        self.sort_dropdown.set_model(Gtk.StringList.new(sort_labels))
        if current_sort_idx != Gtk.INVALID_LIST_POSITION:
            self.sort_dropdown.set_selected(current_sort_idx)
        else:
            self.sort_dropdown.set_selected(0)

        row = self.icons_listbox.get_first_child()
        while row is not None:
            if isinstance(row, IconRow):
                row.retranslate()
            row = row.get_next_sibling()

        # --- Obsługa zdarzeń ---

    def on_new_theme_clicked(self, button: Gtk.Button) -> None:
        logger.debug("cleanup_new_theme_clicked")
        self._current_project_dir = None
        self.theme_name_entry.set_text("")
        self.theme_comment_entry.set_text("")
        self.theme_inherits_entry.set_text(DEFAULT_INHERITS)
        self._clear_icons_list()

    def _clear_icons_list(self):
        """Usuwa wszystkie wiersze ikon po prawej stronie"""
        self._next_icon_order_index = 0
        while (child := self.icons_listbox.get_first_child()) is not None:
            self.icons_listbox.remove(child)

    def on_load_theme_clicked(self, button: Gtk.Button) -> None:
        logger.debug("file_manager_load_theme_clicked")
        dialog = Gtk.FileDialog()
        dialog.set_title(t("dialog.load.title"))
        initial_dir = (
            self._current_project_dir.parent
            if self._current_project_dir is not None
            else DEFAULT_ICONS_DIR
        )
        dialog.set_initial_folder(Gio.File.new_for_path(str(initial_dir)))
        dialog.select_folder(self, None, self._on_theme_folder_selected)

    def _on_theme_folder_selected(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        """Otwiera wybrany folder i ładuje projekt do interfejsu"""
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return # Anulowanie wyboru, zamknięcie okna

        folder_path = folder.get_path()
        if not folder_path:
            return

        try:
            project = load_theme_project(folder_path)
        except (ProjectNotFoundError, InvalidThemeError) as err:
            self._show_alert(
                t("dialog.load.error.title"),
                t("dialog.load.error.detail", err=err),
            )
            return

        # Uzupełnienie formularza w lewym oknie
        self._current_project_dir = project.path
        self.theme_name_entry.set_text(project.name)
        self.theme_comment_entry.set_text(project.comment)
        self.theme_inherits_entry.set_text(project.inherits)

        # Wyczyszczenie listy svg w prawym oknie
        self._clear_icons_list()

        # Odtworzenie listy IconRow dla ikon z projektu
        for icon in project.icons:
            self._append_row(IconRow.from_loaded_icon(icon, self.suggestions_map))
        self._refresh_alias_badges()

    def _append_row(self, row: IconRow, after: IconRow | None = None) -> None:
        """Dodaje wiersz do listy; z `after` wstawia go bezpośrednio pod wskazanym wierszem."""
        if after is None:
            row.order_index = self._next_icon_order_index
        else:
            # Przesunięcie kolejnych wierszy, aby nowy trafił tuż pod `after` przy sortowaniu domyślnym
            child = self.icons_listbox.get_first_child()
            while child is not None:
                if isinstance(child, IconRow) and child.order_index > after.order_index:
                    child.order_index += 1
                child = child.get_next_sibling()
            row.order_index = after.order_index + 1
        self._next_icon_order_index += 1

        row.btn_remove.connect("clicked", lambda btn, r=row: self._remove_row(r))
        row.btn_alias.connect("clicked", lambda btn, r=row: self._on_add_alias_clicked(r))
        self.icons_listbox.append(row)
        if after is not None:
            self.icons_listbox.invalidate_sort()

    def _remove_row(self, row: IconRow) -> None:
        self.icons_listbox.remove(row)
        self._refresh_alias_badges()

    def _on_add_alias_clicked(self, source_row: IconRow) -> None:
        """Tworzy wiersz z tym samym plikiem SVG i od razu otwiera przeglądarkę, by wybrać nazwę aliasu."""
        logger.debug(f"add_alias_clicked: source={source_row.filepath}")
        alias_row = IconRow(
            filepath=source_row.filepath,
            suggestions_map=self.suggestions_map,
            initial_context=source_row.get_selected_context(),
        )
        self._append_row(alias_row, after=source_row)
        self._refresh_alias_badges()
        alias_row._on_browse_clicked(alias_row.btn_browse)

    def _refresh_alias_badges(self) -> None:
        """Oznacza wiersze, których plik SVG jest współdzielony (zostaną zapisane jako symlinki)."""
        rows: list[IconRow] = []
        child = self.icons_listbox.get_first_child()
        while child is not None:
            if isinstance(child, IconRow):
                rows.append(child)
            child = child.get_next_sibling()

        counts: dict[Path, int] = {}
        for row in rows:
            counts[row.source_key] = counts.get(row.source_key, 0) + 1
        for row in rows:
            row.set_shared_count(counts[row.source_key])


    def on_about_clicked(self, button: Gtk.Button) -> None:
        """Akcja po kliknięciu przycisku 'i' (O programie)."""
        about_dialog = Gtk.AboutDialog()
        about_dialog.set_transient_for(self)
        about_dialog.set_modal(True)
        about_dialog.set_program_name(APP_NAME_FULL)
        about_dialog.set_version(__version__)
        about_dialog.set_comments(t("about.comments"))
        about_dialog.set_authors([APP_AUTHOR])
        about_dialog.set_logo_icon_name("applications-graphics-symbolic")
        about_dialog.present()

    def _show_alert(self, title: str, detail: str) -> None:
        """Wyświetla natywne okno komunikatu"""
        dialog = Gtk.AlertDialog(
            message=title,
            detail=detail,
        )
        dialog.set_buttons(["OK"])
        dialog.show(self)

    def _collect_project_from_ui(self) -> tuple[ThemeProject, list[str], list[str]]:
        """Zbiera dane z lewego formularza oraz listy wierszy do obiektu ThemeProject.

        Returns:
            Krotka (ThemeProject, lista_duplikatów, lista_niekompletnych_wierszy).
        """
        name = self.theme_name_entry.get_text().strip()
        comment = self.theme_comment_entry.get_text().strip() or DEFAULT_COMMENT
        slug = name.replace(" ", "-")

        icons: list[LoadedIcon] = []
        seen_targets: set[tuple[str, str]] = set()
        duplicates: list[str] = []
        incomplete_files: list[str] = []
        inherits = self.theme_inherits_entry.get_text().strip() or DEFAULT_INHERITS
        # Wczytany lub już zbudowany motyw zapisujemy zawsze do jego katalogu, nowy — do katalogu z nazwy
        path = self._current_project_dir or DEFAULT_ICONS_DIR / slug

        row = self.icons_listbox.get_first_child()
        while row is not None:
            if isinstance(row, IconRow):
                loaded_icon = row.to_loaded_icon()
                if not loaded_icon.context or not loaded_icon.icon_name:
                    incomplete_files.append(loaded_icon.filepath.name)
                else:
                    target_key = (loaded_icon.context, loaded_icon.icon_name)
                    if target_key in seen_targets:
                        duplicates.append(f"{loaded_icon.context}/{loaded_icon.icon_name}")
                    else:
                        seen_targets.add(target_key)
                    icons.append(loaded_icon)
            row = row.get_next_sibling()

        project = ThemeProject(
            path=path,
            name=name,
            comment=comment,
            inherits=inherits,
            icons=icons,
        )
        return project, duplicates, incomplete_files


    def on_button_clicked(self, button: Gtk.Button) -> None:
        """Akcja po kliknięciu 'Zbuduj motyw': waliduje dane i kompiluje motyw na dysku."""
        logger.debug("build_theme_clicked_begin")
        project, duplicates, incomplete_files = self._collect_project_from_ui()

        if not project.name:
            self._show_alert(
                t("alert.no_name.title"),
                t("alert.no_name.detail"),
            )
            return

        if not project.icons and not incomplete_files:
            self._show_alert(
                t("alert.empty_list.title"),
                t("alert.empty_list.detail"),
            )
            return

        if incomplete_files:
            self._show_alert(
                t("alert.incomplete.title"),
                t("alert.incomplete.detail", files="\n• ".join(incomplete_files)),
            )
            return

        if duplicates:
            unique_duplicates = list(dict.fromkeys(duplicates))
            self._show_alert(
                t("alert.duplicates.title"),
                t("alert.duplicates.detail", duplicates="\n• ".join(unique_duplicates)),
            )
            return

        # Nowy motyw nie może nadpisać istniejącego katalogu (zapis usuwa z niego obce pliki SVG)
        if self._current_project_dir is None and project.path.exists():
            self._show_alert(
                t("alert.theme_exists.title"),
                t("alert.theme_exists.detail", path=project.path),
            )
            return

        try:
            project_dir, saved_count = save_theme_project(project)
        except Exception as err:
            logger.exception("build_theme_failed")
            self._show_alert(
                t("alert.build_error.title"),
                t("alert.build_error.detail", err=err),
            )
            return

        self._current_project_dir = project_dir
        logger.debug(f"build_theme_success: dir={project_dir} count={saved_count}")
        self._show_alert(
            t("alert.build_success.title"),
            t(
                "alert.build_success.detail",
                name=project.name,
                count=saved_count,
                path=project_dir,
            ),
        )

    def on_add_svg_clicked(self, button: Gtk.Button) -> None:
        """Akcja po kliknięciu 'Dodaj SVG'."""
        logger.debug("add_svg_button_clicked")

        dialog = Gtk.FileDialog()
        dialog.set_title(t("dialog.add_svg.title"))

        svg_filter = Gtk.FileFilter()
        svg_filter.set_name(t("dialog.add_svg.filter"))
        svg_filter.add_mime_type("image/svg+xml")
        svg_filter.add_pattern("*.svg")

        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(svg_filter)

        dialog.set_filters(filters)
        dialog.set_default_filter(svg_filter)
        dialog.open_multiple(self, None, self._on_files_selected)

    def _on_files_selected(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        """Callback odbierający listę wybranych plików po zamknięciu okna dialogowego."""
        try:
            files = dialog.open_multiple_finish(result)
        except GLib.Error:
            return

        for i in range(files.get_n_items()):
            gfile = files.get_item(i)
            filepath = gfile.get_path()
            if filepath:
                self._add_svg_row(filepath)

    def _add_svg_row(self, filepath: str) -> None:
        try:
            valid_path = validate_svg(filepath)
        except (FileNotFoundError, InvalidSVGError) as e:
            logger.debug(f"invalid_file_skipped: {e}")
            return

        self._append_row(IconRow(filepath=str(valid_path), suggestions_map=self.suggestions_map))
        self._refresh_alias_badges()

    def _populate_inherits_dropdown(self, themes: list[str]) -> None:
        self._updating_inherits_ui = True
        try:
            self.inherits_dropdown.set_model(Gtk.StringList.new(themes))
            self._sync_inherits_dropdown_from_entry()
        finally:
            self._updating_inherits_ui = False

    def _sync_inherits_dropdown_from_entry(self) -> None:
        if not self._available_themes:
            return
        raw_value = self.theme_inherits_entry.get_text().strip()
        primary_theme = raw_value.split(",")[0].strip() if raw_value else ""
        if primary_theme in self._available_themes:
            idx = self._available_themes.index(primary_theme)
            if self.inherits_dropdown.get_selected() != idx:
                self.inherits_dropdown.set_selected(idx)

    def _on_inherits_dropdown_changed(self, dropdown: Gtk.DropDown, pspec) -> None:
        if self._updating_inherits_ui:
            return
        selected_item = dropdown.get_selected_item()
        if not selected_item:
            return
        self._updating_inherits_ui = True
        try:
            self.theme_inherits_entry.set_text(selected_item.get_string())
        finally:
            self._updating_inherits_ui = False

    def _on_inherits_entry_changed(self, entry: Gtk.Entry) -> None:
        if self._updating_inherits_ui:
            return
        self._updating_inherits_ui = True
        try:
            self._sync_inherits_dropdown_from_entry()
        finally:
            self._updating_inherits_ui = False

class IconBuilderApp(Gtk.Application):
    """Klasa aplikacji zarządzająca cyklem życia."""

    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.FLAGS_NONE)

    def do_activate(self):
        win = self.props.active_window
        if not win:
            win = MainWindow(application=self)
        win.present()

def main() -> int:
    """Główny punkt wejścia aplikacji GTK 4."""
    app = IconBuilderApp()
    return app.run(sys.argv)

if __name__ == "__main__":
    sys.exit(main())