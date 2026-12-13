"""Plugin settings and registered AuthMe accounts in the Operator Panel."""

from concurrent.futures import Future, ThreadPoolExecutor
from math import isfinite
import tkinter as tk
from tkinter import ttk

from .minecraft_window import when_finished
from .operator_actions import ban_dialog, positive_integer
from .operator_bridge import (
    OFFLINE_PAGE_SIZE, BridgeConnection, BridgeError, OperatorRoster, OperatorWorld, ServerSettings, get_server_settings,
)
from .operator_jail import JailPolicyWindow, JailWindow
from .operator_luckperms_window import LuckPermsPanel
from .plugin_manager import PluginManager
from .operator_plugin_config import PluginConfigEditor
from .operator_ssh import SSHError
from .operator_timelimit import TimeLimitPanel
from .operator_tools import (
    AccountPage, AuthMeAccount, AuthMeSettings, EssentialsSettings, PluginOverview, authme_accounts, change_account,
    plugin_overview, update_plugin,
)
from .operator_world import EntityWindow, EssentialsLocationsWindow, add_scrollbars
from .player_status_window import PlayerStatusPanel

JAIL_DESTINATIONS = {"Previous location": "back", "Spawn": "spawn", "Stay in place": "off"}


from .operator_regions import WorldGuardPanel, point_text
from .operator_worldedit import WorldEditPanel


class PluginsPanel:
    def __init__(self, parent: ttk.Frame, io: ThreadPoolExecutor, connection: BridgeConnection,
                 roster: OperatorRoster, switch_server=lambda: None, show_map=None,
                 navigate=lambda *_args, **_kwargs: None, refresh_map=lambda: None) -> None:
        self.io, self.connection = io, connection
        self.roster = roster
        self.can_ban = roster.moderation
        self.can_time_ban = roster.extended_actions
        self.locations_window: EssentialsLocationsWindow | None = None
        self.entities_window: EntityWindow | None = None
        self.jail_window: JailWindow | None = None
        self.jail_policy: JailPolicyWindow | None = None
        self.luck_panel: LuckPermsPanel | None = None
        self.window = ttk.Frame(parent, padding=5)
        self.window.pack(fill="both", expand=True)
        self.status = tk.StringVar(self.window, value="Reading plugin settings…")
        self.query = tk.StringVar(self.window)
        self.page = tk.StringVar(self.window)
        self.offset = 0
        self.accounts: tuple[AuthMeAccount, ...] = ()
        self.account_total = 0
        self.busy = False
        self.search_timer: str | None = None
        self.account_timer: str | None = None
        self.overview: PluginOverview | None = None
        self.auth_fields: list[ttk.Widget] = []
        self.essentials_fields: list[ttk.Widget] = []

        bar = ttk.Frame(self.window)
        bar.pack(side="bottom", fill="x", pady=(6, 0))
        self.refresh_button = ttk.Button(bar, text="Refresh Plugins", command=self.refresh)
        self.refresh_button.pack(side="right")
        self.manager = None
        self.manager_button = ttk.Button(bar, text="Plugin Manager…", command=self.open_manager,
                                         state="normal" if roster.server_settings else "disabled")
        self.manager_button.pack(side="right", padx=(0, 6))
        self.config_button = ttk.Button(bar, text="Plugin Configuration…", command=self.open_configuration)
        self.config_button.pack(side="right", padx=(0, 6))
        self.config_dialog: tk.Toplevel | None = None
        ttk.Label(bar, textvariable=self.status, wraplength=480).pack(side="left", fill="x", expand=True)
        self.config_note = tk.StringVar(self.window)
        ttk.Label(self.window, textvariable=self.config_note, wraplength=620).pack(side="bottom", anchor="w")
        self.tabs = ttk.Notebook(self.window)
        self.tabs.pack(fill="both", expand=True)
        self.auth_tab = ttk.Frame(self.tabs, padding=7)
        self.essentials_tab = ttk.Frame(self.tabs, padding=7)
        self.luck_tab = ttk.Frame(self.tabs, padding=5)
        self.time_tab = ttk.Frame(self.tabs, padding=5)
        self.time_panel = TimeLimitPanel(self.time_tab, self)
        self.status_tab = ttk.Frame(self.tabs)
        self.player_status = PlayerStatusPanel(self.status_tab, io, connection, switch_server, show_map)
        self.player_status.pack(fill="both", expand=True)
        self.guard = WorldGuardPanel(self.tabs, io, connection, navigate, refresh_map)
        self.edit = WorldEditPanel(self.tabs, io, connection, navigate, self.define_region)
        self.skins = PluginConfigEditor(self.tabs, io, connection, "SkinsRestorer", featured=True)
        self.other_tab = ttk.Frame(self.tabs, padding=8)
        ttk.Label(self.other_tab, text="Installed plugin").pack(anchor="w")
        self.other_plugin = tk.StringVar(self.other_tab)
        self.other_box = ttk.Combobox(self.other_tab, textvariable=self.other_plugin, state="readonly")
        self.other_box.pack(anchor="w", pady=(5, 0))
        self.other_box.bind("<<ComboboxSelected>>", lambda _event: self.controls())
        ttk.Label(self.other_tab, text="Choose a plugin, then open Plugin Configuration.").pack(anchor="w", pady=(6, 0))
        self.config_targets = {
            str(self.auth_tab): ("AuthMe",),
            str(self.essentials_tab): ("Essentials", "EssentialsX"),
            str(self.luck_tab): ("LuckPerms",),
            str(self.time_tab): ("lvl-timelimit", "TimeLimit"),
            str(self.status_tab): ("lvl-PlayerStatus", "PlayerStatus"),
            str(self.guard): ("WorldGuard",),
            str(self.edit): ("WorldEdit", "FastAsyncWorldEdit"),
            str(self.skins): ("SkinsRestorer",),
        }
        self.tabs.bind("<<NotebookTabChanged>>", self.plugin_tab_changed)
        self.build_authme()
        self.build_essentials()
        self.update_roster(roster)
        self.window.bind("<Map>", self.on_map)

    def open_manager(self):
        if not self.roster.server_settings:
            return
        if self.manager is None or not self.manager.winfo_exists():
            self.manager = PluginManager(self)
        else:
            self.manager.lift()

    def build_authme(self) -> None:
        tabs = ttk.Notebook(self.auth_tab)
        tabs.pack(fill="both", expand=True)
        accounts_tab = ttk.Frame(tabs, padding=5)
        settings_tab = ttk.Frame(tabs, padding=5)
        tabs.add(accounts_tab, text="Accounts")
        tabs.add(settings_tab, text="Settings")
        options = ttk.Labelframe(settings_tab, text="Registration settings", padding=6)
        options.pack(fill="x")
        self.minimum, self.maximum, self.per_ip = (tk.StringVar(self.window) for _ in range(3))
        self.registration = tk.BooleanVar(self.window)
        for column, (label, value) in enumerate((("Min. password length", self.minimum),
                                                 ("Max. password length", self.maximum),
                                                 ("Registrations per IP", self.per_ip))):
            ttk.Label(options, text=label).grid(row=0, column=column, sticky="w", padx=(0, 8))
            entry = ttk.Entry(options, textvariable=value, width=10)
            entry.grid(row=1, column=column, sticky="w", pady=(3, 0), padx=(0, 8))
            self.auth_fields.append(entry)
        registration = ttk.Checkbutton(options, text="Allow registration", variable=self.registration)
        registration.grid(row=1, column=3, padx=(0, 8))
        limits = ttk.Labelframe(settings_tab, text="Login time limits", padding=6)
        limits.pack(fill="x", pady=(6, 0))
        self.login_timeout, self.register_timeout = tk.StringVar(self.window), tk.StringVar(self.window)
        self.login_label = ttk.Label(limits, text="Login timeout (seconds)")
        self.login_label.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.login_entry = ttk.Entry(limits, textvariable=self.login_timeout, width=10)
        self.login_entry.grid(row=0, column=1, sticky="w")
        ttk.Label(limits, text="Registration timeout (seconds)").grid(row=1, column=0, sticky="w", pady=(5, 0))
        self.register_entry = ttk.Entry(limits, textvariable=self.register_timeout, width=10)
        self.register_entry.grid(row=1, column=1, sticky="w", pady=(5, 0))
        apply = ttk.Button(settings_tab, text="Apply", command=self.save_authme)
        apply.pack(anchor="e", pady=(6, 0))
        self.auth_fields.extend((registration, apply))

        accounts = ttk.Frame(accounts_tab, padding=3)
        accounts.pack(fill="both", expand=True)
        accounts.columnconfigure(0, weight=1)
        accounts.rowconfigure(1, weight=1)
        find = ttk.Frame(accounts)
        find.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        ttk.Label(find, text="Search").pack(side="left", padx=(0, 5))
        self.search = ttk.Entry(find, textvariable=self.query)
        self.search.pack(side="left", fill="x", expand=True)
        self.query.trace_add("write", self.search_changed)
        self.table = ttk.Treeview(accounts, columns=("name", "uuid"), show="headings", selectmode="browse", height=6)
        self.table.heading("name", text="Username")
        self.table.heading("uuid", text="Player UUID")
        self.table.column("name", width=160, minwidth=90)
        self.table.column("uuid", width=270, minwidth=150)
        self.table.grid(row=1, column=0, sticky="nsew")
        add_scrollbars(accounts, self.table, 1)
        self.table.bind("<<TreeviewSelect>>", lambda _event: self.controls())
        buttons = ttk.Frame(accounts)
        buttons.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.unregister = ttk.Button(buttons, text="Unregister", command=self.unregister_selected)
        self.unregister.pack(side="left")
        self.ban = ttk.Button(buttons, text="Ban…", command=self.ban_selected)
        self.ban.pack(side="left", padx=(5, 0))
        self.next = ttk.Button(buttons, text="Next", command=lambda: self.move_page(1))
        self.next.pack(side="right")
        ttk.Label(buttons, textvariable=self.page, padding=(6, 0)).pack(side="right")
        self.previous = ttk.Button(buttons, text="Prev", command=lambda: self.move_page(-1))
        self.previous.pack(side="right")

    def build_essentials(self) -> None:
        options = ttk.Labelframe(self.essentials_tab, text="Jail", padding=8)
        options.pack(fill="x")
        self.jail_time = tk.BooleanVar(self.window)
        self.jail_release = tk.StringVar(self.window)
        self.teleport_delay = tk.StringVar(self.window)
        jail = ttk.Checkbutton(options, text="Count jail time only while the player is online", variable=self.jail_time)
        jail.pack(anchor="w")
        release = ttk.Frame(options)
        release.pack(fill="x", pady=(5, 0))
        ttk.Label(release, text="On release").pack(side="left", padx=(0, 6))
        self.release_box = ttk.Combobox(release, textvariable=self.jail_release, values=tuple(JAIL_DESTINATIONS),
                                        width=18, state="readonly")
        self.release_box.pack(side="left")
        self.jailed_button = ttk.Button(release, text="Jailed Players…", command=self.open_jailed)
        self.jailed_button.pack(side="left", padx=(6, 0))
        self.jail_rules_button = ttk.Button(release, text="Jail Permissions…", command=self.open_jail_rules)
        self.jail_rules_button.pack(side="left", padx=(6, 0))
        teleport = ttk.Labelframe(self.essentials_tab, text="Teleport", padding=8)
        teleport.pack(fill="x", pady=(6, 0))
        ttk.Label(teleport, text="Teleport delay (seconds)").pack(side="left", padx=(0, 6))
        delay = ttk.Entry(teleport, textvariable=self.teleport_delay, width=10)
        delay.pack(side="left")
        apply = ttk.Button(self.essentials_tab, text="Apply Settings", command=self.save_essentials)
        apply.pack(anchor="e", pady=(6, 0))
        self.essentials_fields.extend((jail, delay, apply))

        tools = ttk.Labelframe(self.essentials_tab, text="World tools", padding=8)
        tools.pack(fill="x", pady=(7, 0))
        self.warps_button = ttk.Button(tools, text="Warps & Jails…", command=self.open_locations)
        self.warps_button.pack(side="left", padx=(0, 10))
        ttk.Label(tools, text="World").pack(side="left", padx=(0, 5))
        self.world = tk.StringVar(self.window)
        self.world_box = ttk.Combobox(tools, textvariable=self.world, state="readonly", width=22)
        self.world_box.pack(side="left", fill="x", padx=(0, 5))
        self.entities_button = ttk.Button(tools, text="Entities…", command=self.open_entities)
        self.entities_button.pack(side="left")

    def update_roster(self, roster: OperatorRoster) -> None:
        self.roster = roster
        self.manager_button.configure(state="normal" if roster.server_settings else "disabled")
        self.time_panel.update_players()
        self.player_status.update_roster(roster)
        self.guard.update_roster(roster)
        self.edit.update_roster(roster)
        self.can_ban, self.can_time_ban = roster.moderation, roster.extended_actions
        worlds = tuple(world.name for world in roster.worlds)
        if self.world_box.cget("values") != worlds:
            self.world_box.configure(values=worlds)
        if self.world.get() not in worlds:
            self.world.set(worlds[0] if worlds else "")
        self.show_tabs()
        self.controls()

    def on_map(self, event: tk.Event) -> None:
        if event.widget is self.window and self.overview is None and not self.busy:
            self.refresh()

    def plugin_tab_changed(self, _event=None):
        self.controls()
        if self.tabs.select() == str(self.status_tab):
            self.player_status.activate()
        elif self.tabs.select() == str(self.guard):
            self.guard.refresh()
        elif self.tabs.select() == str(self.edit):
            self.edit.refresh()
        elif self.tabs.select() == str(self.skins) and not self.skins.loaded:
            self.skins.refresh()

    def refresh(self) -> None:
        if self.tabs.select() == str(self.skins):
            self.skins.refresh()
        elif self.tabs.select() == str(self.other_tab):
            self.show_tabs()
            self.status.set("Installed plugins refreshed.")
        elif self.tabs.select() == str(self.status_tab):
            self.player_status.refresh()
        elif self.tabs.select() == str(self.time_tab):
            self.time_panel.refresh()
        elif self.tabs.select() == str(self.guard):
            self.guard.refresh()
        elif self.tabs.select() == str(self.edit):
            self.edit.refresh()
        elif self.luck_panel and self.overview is not None and self.tabs.select() == str(self.luck_tab):
            self.luck_panel.refresh()
        elif self.roster.plugin_controls:
            self.start("Reading plugin settings…", plugin_overview, self.show_overview)
        else:
            self.show_overview(PluginOverview(False, None, None))

    def show_tabs(self) -> None:
        auth = bool(self.overview and self.overview.authme_accounts)
        essentials = self.roster.server_settings and (self.roster.essentials or self.roster.entity_controls)
        claimed = {self.plugin_name(name) for aliases in self.config_targets.values() for name in aliases}
        others = tuple(sorted((name for name in self.roster.config_plugins if self.plugin_name(name) not in claimed),
                              key=str.casefold))
        self.other_box.configure(values=others)
        if self.other_plugin.get() not in others:
            self.other_plugin.set(others[0] if others else "")
        skins = any(self.plugin_name(name) == "skinsrestorer" for name in self.roster.config_plugins)
        for tab, label, visible in ((self.auth_tab, "AuthMe", auth), (self.essentials_tab, "EssentialsX", essentials),
                                    (self.luck_tab, "LuckPerms", self.roster.luckperms_admin),
                                    (self.time_tab, "TimeLimit", self.roster.time_limit_admin),
                                    (self.status_tab, "PlayerStatus", self.roster.player_status),
                                    (self.guard, "WorldGuard", self.roster.world_guard),
                                    (self.edit, "WorldEdit", self.roster.world_edit),
                                    (self.skins, "SkinsRestorer", skins),
                                    (self.other_tab, "Other Plugins", bool(others))):
            if visible and str(tab) not in self.tabs.tabs():
                self.tabs.insert(0 if tab == self.auth_tab and self.tabs.tabs() else "end", tab, text=label)
            elif not visible and str(tab) in self.tabs.tabs():
                self.tabs.forget(tab)
        if self.roster.luckperms_admin and self.luck_panel is None:
            self.luck_panel = LuckPermsPanel(self.luck_tab, self.io, self.connection)

    @staticmethod
    def plugin_name(name):
        return "".join(char for char in name.casefold() if char.isalnum())

    def current_config_plugin(self):
        tab = self.tabs.select()
        if tab == str(self.other_tab):
            return self.other_plugin.get() or None
        targets = {self.plugin_name(name) for name in self.config_targets.get(tab, ())}
        return next((name for name in self.roster.config_plugins if self.plugin_name(name) in targets), None)

    def search_destinations(self, open_tab):
        def route(tab, action=lambda: None):
            open_tab()
            if str(tab) in self.tabs.tabs():
                self.tabs.select(tab)
                action()

        rows = [
            ("Warps & Jails", "warp jail وارپ زندان ساخت", self.essentials_tab, self.open_locations),
            ("TimeLimit · Weekly Access", "ساعت روز روزهای هفته زمان تایم schedule",
             self.time_tab, lambda: self.time_panel.load("schedule.yml")),
            ("TimeLimit · Player Balance", "وقت تایم باقی مانده باقیمانده quota", self.time_tab, self.time_panel.targets.focus_set),
        ]
        for tab, label in ((self.auth_tab, "AuthMe"), (self.luck_tab, "LuckPerms"), (self.status_tab, "PlayerStatus"),
                           (self.guard, "WorldGuard"), (self.edit, "WorldEdit"), (self.skins, "SkinsRestorer")):
            rows.append((label, "پلاگین تنظیمات افزونه", tab, lambda: None))
        result = [(label, aliases, lambda tab=tab, action=action: route(tab, action),
                   "" if str(tab) in self.tabs.tabs() else "Check that the plugin is installed and enabled in Bridge.")
                  for label, aliases, tab, action in rows]
        if not self.roster.essentials and str(self.essentials_tab) in self.tabs.tabs():
            label, aliases, action, _ = result[0]
            result[0] = (label, aliases, action, "Install and enable EssentialsX to manage warps and jails.")
        for plugin in self.roster.config_plugins:
            result.append((f"{plugin} · Plugin Configuration", "تنظیمات کانفیگ config",
                           lambda name=plugin: (open_tab(), self.open_configuration(name)), ""))
        return result

    def open_configuration(self, plugin=None):
        plugin = plugin or self.current_config_plugin()
        if not plugin:
            return
        if self.config_dialog is not None and self.config_dialog.winfo_exists():
            self.config_dialog.destroy()
        self.config_dialog = dialog = tk.Toplevel(self.window)
        dialog.title(f"Plugin Configuration — {plugin}")
        dialog.transient(self.window.winfo_toplevel())
        dialog.geometry("760x640")
        editor = PluginConfigEditor(dialog, self.io, self.connection, plugin)
        editor.pack(fill="both", expand=True)
        editor.refresh()

    def show_overview(self, overview: PluginOverview) -> None:
        self.overview = overview
        self.show_tabs()
        if overview.authme:
            self.minimum.set(str(overview.authme.minimum))
            self.maximum.set(str(overview.authme.maximum))
            self.per_ip.set(str(overview.authme.registrations_per_ip))
            self.registration.set(overview.authme.registration_enabled)
            self.login_timeout.set("" if overview.authme.login_timeout is None else str(overview.authme.login_timeout))
            self.register_timeout.set("" if overview.authme.register_timeout is None else str(overview.authme.register_timeout))
            self.login_label.configure(text="Login and registration timeout (seconds)"
                                       if overview.authme.login_timeout is not None and overview.authme.register_timeout is None
                                       else "Login timeout (seconds)")
        if overview.essentials:
            self.jail_time.set(overview.essentials.jail_online_time)
            self.teleport_delay.set(f"{overview.essentials.teleport_delay:g}")
            self.jail_release.set(next((label for label, value in JAIL_DESTINATIONS.items()
                                        if value == overview.essentials.jail_release), ""))
        if overview.authme_accounts:
            self.status.set("Live plugin settings." if overview.authme else "AuthMe settings file unavailable.")
            self.load_accounts()
        elif overview.essentials:
            self.status.set("Live EssentialsX settings.")
        elif self.roster.luckperms_admin or self.roster.time_limit_admin or self.roster.world_guard or self.roster.world_edit:
            self.status.set("")
        elif self.roster.entity_controls:
            self.status.set("World entity controls available.")
        else:
            self.status.set("No supported plugins available.")
        self.controls()

    def open_jailed(self) -> None:
        if not self.roster.jail_admin:
            return
        if self.jail_window and self.jail_window.window.winfo_exists():
            self.jail_window.window.lift()
        else:
            self.jail_window = JailWindow(self.window, self.io, self.connection)

    def open_jail_rules(self) -> None:
        if not self.roster.luckperms_admin:
            return
        if self.jail_policy and self.jail_policy.window.winfo_exists():
            self.jail_policy.window.lift()
        else:
            self.jail_policy = JailPolicyWindow(self.window, self.io, self.connection)

    def open_locations(self) -> None:
        if not (self.roster.essentials and self.roster.server_settings):
            return
        if self.locations_window and self.locations_window.window.winfo_exists():
            self.locations_window.window.lift()
            return
        self.start("Reading worlds…", get_server_settings, self.show_locations)

    def show_locations(self, settings: ServerSettings) -> None:
        worlds = tuple(OperatorWorld(world.uuid, world.name) for world in settings.worlds)
        initial = next((world.spawn for world in settings.worlds if world.name == self.world.get()), None)
        self.locations_window = EssentialsLocationsWindow(self.window, self.io, self.connection, worlds, initial)
        self.status.set("")

    def open_entities(self) -> None:
        world = next((entry for entry in self.roster.worlds if entry.name == self.world.get()), None)
        if not self.roster.entity_controls or world is None:
            return
        if self.entities_window and self.entities_window.window.winfo_exists():
            if self.entities_window.world.uuid == world.uuid:
                self.entities_window.window.lift()
                return
            self.entities_window.window.destroy()
        self.entities_window = EntityWindow(self.window, self.io, self.connection, world)

    def save_authme(self) -> None:
        settings = self.overview.authme if self.overview else None
        if settings is None:
            return
        try:
            minimum = positive_integer(self.minimum.get(), "minimum password length")
            maximum = positive_integer(self.maximum.get(), "maximum password length")
            per_ip = int(self.per_ip.get())
            login = int(self.login_timeout.get()) if settings.login_timeout is not None else None
            register = int(self.register_timeout.get()) if settings.register_timeout is not None else None
            if maximum < minimum or not 0 <= per_ip <= 2**31 - 1:
                raise ValueError
            if any(value is not None and not 0 <= value <= 2**31 - 1 for value in (login, register)):
                raise ValueError
        except ValueError:
            self.status.set("Enter valid password lengths, registration limits, and timeouts.")
            return
        self.save(AuthMeSettings(minimum, maximum, per_ip, self.registration.get(), login, register))

    def save_essentials(self) -> None:
        try:
            delay = float(self.teleport_delay.get())
            if not isfinite(delay) or not 0 <= delay <= 2**31 - 1:
                raise ValueError
        except ValueError:
            self.status.set("Enter a non-negative teleport delay.")
            return
        self.save(EssentialsSettings(self.jail_time.get(), delay, JAIL_DESTINATIONS.get(self.jail_release.get())))

    def save(self, settings: AuthMeSettings | EssentialsSettings) -> None:
        self.start("Saving settings…", update_plugin,
                   lambda _result: self.status.set("Configuration saved. Plugin reload requested."), settings)

    def search_changed(self, *_args) -> None:
        self.offset = 0
        self.show_accounts(AccountPage(0, 0, ()))
        if self.search_timer is not None:
            self.window.after_cancel(self.search_timer)
        self.search_timer = self.window.after(300, self.search_ready)

    def search_ready(self) -> None:
        self.search_timer = None
        if self.busy:
            self.search_timer = self.window.after(300, self.search_ready)
        else:
            self.load_accounts()

    def load_accounts(self, *, preserve_status: bool = False) -> None:
        if self.overview and self.overview.authme_accounts:
            query = self.query.get()
            self.start(None if preserve_status else "Reading registered accounts…", authme_accounts,
                       lambda result: self.finish_accounts(query, result, preserve_status), self.offset, query)

    def finish_accounts(self, query: str, result: AccountPage, preserve_status: bool) -> None:
        if query == self.query.get():
            self.show_accounts(result)
            if not preserve_status:
                self.status.set("Live plugin settings." if self.overview and self.overview.authme
                                else "AuthMe settings file unavailable.")

    def show_accounts(self, result: AccountPage) -> None:
        self.offset, self.account_total, self.accounts = result.offset, result.total, result.accounts
        self.table.delete(*self.table.get_children())
        for index, row in enumerate(result.accounts):
            self.table.insert("", "end", iid=str(index), values=(row.name, row.uuid or "No unique player UUID"))
        self.page.set(f"{result.offset + 1:,}–{result.offset + len(result.accounts):,} / {result.total:,}"
                      if result.total else "0 accounts")
        self.controls()

    def move_page(self, delta: int) -> None:
        self.offset += delta * OFFLINE_PAGE_SIZE
        self.load_accounts()

    def selected(self) -> AuthMeAccount | None:
        selected = self.table.selection()
        return self.accounts[int(selected[0])] if selected else None

    def controls(self) -> None:
        auth = self.overview and self.overview.authme_accounts
        account = self.selected()
        enabled = not self.busy
        config_plugin = self.current_config_plugin()
        self.config_button.configure(state="normal" if enabled and config_plugin else "disabled")
        self.config_note.set("" if config_plugin else
                             "Enable server-settings in Bridge to edit plugin files." if not self.roster.server_settings else
                             "No supported configuration file for this tab. Check the Bridge version and plugin settings.")
        auth_settings = self.overview.authme if self.overview else None
        essential_settings = self.overview.essentials if self.overview else None
        self.login_entry.configure(state="normal" if enabled and auth_settings
                                   and auth_settings.login_timeout is not None else "disabled")
        self.register_entry.configure(state="normal" if enabled and auth_settings
                                      and auth_settings.register_timeout is not None else "disabled")
        self.release_box.configure(state="readonly" if enabled and essential_settings
                                   and essential_settings.jail_release is not None else "disabled")
        self.jailed_button.configure(state="normal" if enabled and self.roster.jail_admin else "disabled")
        self.jail_rules_button.configure(state="normal" if enabled and self.roster.luckperms_admin
                                         and self.roster.essentials else "disabled")
        self.world_box.configure(state="readonly" if enabled and self.roster.worlds else "disabled")
        self.warps_button.configure(state="normal" if enabled and self.roster.server_settings
                                    and self.roster.essentials else "disabled")
        self.entities_button.configure(state="normal" if enabled and self.roster.entity_controls
                                       and self.roster.worlds else "disabled")
        for widgets, allowed in ((self.auth_fields, self.overview and self.overview.authme),
                                 (self.essentials_fields, self.overview and self.overview.essentials),
                                 ((self.refresh_button,), True), ((self.search,), auth),
                                 ((self.unregister,), auth and account),
                                 ((self.ban,), auth and account and account.uuid and self.can_ban),
                                 ((self.previous,), auth and self.offset > 0),
                                 ((self.next,), auth and self.offset + OFFLINE_PAGE_SIZE < self.account_total)):
            for widget in widgets:
                widget.configure(state="normal" if enabled and allowed else "disabled")

    def unregister_selected(self) -> None:
        if account := self.selected():
            self.start("Sending unregister request…", change_account,
                       lambda _result: self.account_changed("Unregister submitted."), account, "unregister-account")

    def ban_selected(self) -> None:
        account = self.selected()
        if account and account.uuid and self.can_ban and not self.busy:
            ban_dialog(self.window, account.name, self.can_time_ban,
                       lambda options: self.start("Sending ban…", change_account,
                                                  lambda _result: self.account_changed("Ban confirmed."),
                                                  account, "ban-account", options.get("reason", ""),
                                                  options.get("minutes")))

    def account_changed(self, message: str) -> None:
        self.status.set(message)
        if self.account_timer is not None:
            self.window.after_cancel(self.account_timer)
        self.account_timer = self.window.after(500, self.refresh_after_action)

    def refresh_after_action(self) -> None:
        self.account_timer = None
        self.load_accounts(preserve_status=True)

    def start(self, label, operation, receive, *args) -> bool:
        if self.busy:
            return False
        self.busy = True
        if label is not None:
            self.status.set(label)
        self.controls()
        task = self.io.submit(operation, self.connection, *args)
        when_finished(self.window, task, lambda done: self.finish(done, receive))
        return True

    def finish(self, task: Future, receive) -> None:
        self.busy = False
        try:
            receive(task.result())
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.controls()

    def define_region(self, world, selection) -> None:
        if not self.roster.world_guard:
            return
        self.guard.open(world, ())
        editor = self.guard.editor
        editor.points.set(point_text(selection["points"]))
        editor.low.set(str(selection["minY"]))
        editor.high.set(str(selection["maxY"]))

    def close(self) -> None:
        self.guard.close()
        for timer in (self.search_timer, self.account_timer):
            if timer is not None:
                self.window.after_cancel(timer)
        self.window.destroy()
