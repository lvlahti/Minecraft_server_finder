"""WorldGuard, WorldEdit, and mob administration in native Qt workspaces."""

from functools import partial
from uuid import uuid4

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QInputDialog, QLineEdit,
                              QMessageBox, QSpinBox, QVBoxLayout, QWidget)
from finder.enginehub import point_text, selection_points, worldedit, worldguard
from finder.operator_bridge import request_json
from .discovery import confirm_fields
from .widgets import Rows, Table, action, heading, toolbar


def names(item, section):
    return ", ".join(("Group " if member["kind"] == "group" else "") + member["label"]
                     for member in item.get(section, ()))


class WorldWorkspace(QWidget):
    def __init__(self, operator, title, capability="server_settings"):
        super().__init__()
        self.operator, self.capability = operator, capability
        self.root = QVBoxLayout(self)
        self.root.addWidget(heading(title))
        self.controls = toolbar(self.root)
        self.world = QComboBox()
        self.world.setAccessibleName("Minecraft world")
        self.controls.addWidget(self.world)
        self.info = heading("Connect to an authorized server.", "muted")
        self.root.addWidget(self.info)
        self.current_connection = None
        operator.changed.connect(self.connected)

    def connected(self):
        connection, roster = self.operator.connection, self.operator.roster
        if self.current_connection is connection:
            return
        self.current_connection = connection
        self.world.clear()
        if roster and getattr(roster, self.capability):
            for world in roster.worlds:
                self.world.addItem(world.name, world.uuid)
            self.info.setText("")
        else:
            self.info.setText("This workspace requires the corresponding capability on the connected Bridge.")
        self.reset()

    def reset(self):
        pass

    def target_world(self, uuid):
        if (index := self.world.findData(uuid)) >= 0:
            self.world.setCurrentIndex(index)


class Regions(WorldWorkspace):
    show_map = Signal(str, object)

    def __init__(self, operator):
        super().__init__(operator, "WorldGuard", "world_guard")
        self.offset = self.total = self.revision = 0
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search region ID")
        self.search.returnPressed.connect(self.refresh)
        self.controls.addWidget(self.search, 1)
        action(self.controls, "Search", self.refresh)
        self.model = Rows(("Region", "Owners", "Members", "Priority", "Parent"), lambda item, col:
                          (item["id"], names(item, "owners"), names(item, "members"), item["priority"], item.get("parent", ""))[col],
                          parent=self)
        self.table = Table(self.model)
        self.root.addWidget(self.table, 1)
        row = toolbar(self.root)
        action(row, "Create…", self.define)
        action(row, "Edit bounds…", lambda: self.current(self.define))
        action(row, "Edit options…", lambda: self.current(self.options))
        action(row, "Membership…", lambda: self.current(self.membership))
        action(row, "Edit flags…", self.flags)
        action(row, "Delete…", self.remove)
        row = toolbar(self.root)
        action(row, "Previous", lambda: self.change_page(-1))
        action(row, "Next", lambda: self.change_page(1))
        row.addStretch()
        action(row, "Show on map", lambda: self.current(self.locate))
        self.world.currentIndexChanged.connect(lambda _: self.refresh())
        self.connected()

    def reset(self):
        self.revision += 1
        self.offset = 0
        self.model.replace(())

    def request(self, label, action_name, receive=None, **params):
        world = self.world.currentData()
        if world:
            def finished(result):
                if self.world.currentData() == world:
                    (receive or self.refresh)(result)
            self.operator.run(label, lambda c: worldguard(c, world, action_name, **params), finished)

    def refresh(self, _arg=None):
        self.offset = 0
        self.load()

    def load(self):
        self.revision += 1
        revision = self.revision
        def done(data):
            if revision == self.revision:
                self.total = data["total"]
                self.model.replace(data["regions"])
                self.info.setText(f"{self.total:,} matching regions")
        self.request("Reading regions", "wg-list", done, offset=self.offset, search=self.search.text())

    def change_page(self, step):
        if 0 <= (offset := self.offset + 60 * step) < self.total:
            self.offset = offset
            self.load()

    def current(self, receiver, flags=False):
        chosen = self.table.selected()
        if chosen:
            self.request("Reading region", "wg-detail", receiver, id=chosen[0]["id"], flags=flags)

    def define(self, data=None):
        if not self.world.currentData():
            return
        region = data.get("region") if isinstance(data, dict) else None
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit region bounds" if region else "Create region")
        form = QFormLayout(dialog)
        id = QLineEdit(region["id"] if region else "")
        id.setReadOnly(region is not None)
        coords = QLineEdit(point_text(region.get("selection", ())) if region else "")
        low = QLineEdit(str(region.get("minY", 64) if region else 64))
        high = QLineEdit(str(region.get("maxY", 96) if region else 96))
        for label, field in (("Region ID", id), ("Points (X Z; X Z; …)", coords), ("Min Y", low), ("Max Y", high)):
            form.addRow(label, field)
        if not confirm_fields(dialog, form):
            return
        try:
            selection = {"points": selection_points(coords.text()), "minY": int(low.text()), "maxY": int(high.text())}
        except ValueError as error:
            self.info.setText(str(error))
            return
        self.request("Saving region bounds", "wg-redefine" if region else "wg-define", id=id.text(), **selection)

    def options(self, data):
        region = data["region"]
        dialog = QDialog(self)
        dialog.setWindowTitle(region["id"])
        form = QFormLayout(dialog)
        priority = QSpinBox()
        priority.setRange(-2_147_483_648, 2_147_483_647)
        priority.setValue(region["priority"])
        parent = QLineEdit(region.get("parent", ""))
        form.addRow("Priority", priority)
        form.addRow("Parent region", parent)
        if confirm_fields(dialog, form):
            self.request("Saving region options", "wg-options", id=region["id"], priority=priority.value(),
                         parent=parent.text().strip())

    def membership(self, data):
        region = data["region"]
        dialog = QDialog(self)
        dialog.setWindowTitle(region["id"])
        layout = QVBoxLayout(dialog)
        layout.addWidget(heading(f"Owners: {names(region, 'owners') or '—'}\nMembers: {names(region, 'members') or '—'}", "reading"))
        form = QFormLayout()
        layout.addLayout(form)
        role, kind, operation = QComboBox(), QComboBox(), QComboBox()
        role.addItems(("Member", "Owner"))
        kind.addItems(("name", "uuid", "group"))
        operation.addItems(("Add", "Remove"))
        contact = QLineEdit()
        for label, field in (("Role", role), ("Identifier type", kind), ("Name, UUID or group", contact), ("Action", operation)):
            form.addRow(label, field)
        if confirm_fields(dialog, form):
            self.request("Updating region membership", "wg-member", id=region["id"], owner=role.currentText() == "Owner",
                         kind=kind.currentText(), key=contact.text(), add=operation.currentText() == "Add")

    def flags(self):
        selected = self.table.selected()
        if not selected:
            return
        ids = [row["id"] for row in selected]
        self.request("Reading region flags", "wg-detail", lambda data: self.flag_dialog(ids, data),
                     id=ids[0], flags=True)

    def flag_dialog(self, ids, data):
        options = {row["name"]: row for row in data.get("flags", ())}
        if not options:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"WorldGuard flags · {len(ids)} region(s)")
        form = QFormLayout(dialog)
        name, value, group = QComboBox(), QComboBox(), QComboBox()
        name.addItems(options)
        inherited = heading("", "muted")
        target_groups = ("Keep current", "Default", "All", "Owners", "Members", "Nonowners", "Nonmembers", "None")
        group.addItems(target_groups)
        unset = QCheckBox()

        def display(_index=None):
            row = options[name.currentText()]
            value.clear()
            choices = row.get("choices")
            value.setEditable(not choices)
            if choices:
                value.addItems(choices)
            value.setCurrentText(row.get("value", ""))
            group.setCurrentIndex(0)
            group.setEnabled(row.get("groupSupported", False))
            inherited.setText(f"Inherited: {row.get('inherited', '—')}    Default: {row.get('default', '—')}")

        for label, widget in (("Flag", name), ("Value", value), ("Target group", group), ("Unset flag", unset), ("Defaults", inherited)):
            form.addRow(label, widget)
        name.currentIndexChanged.connect(display)
        display()
        if confirm_fields(dialog, form):
            fields = {"ids": ids, "flag": name.currentText(), "value": value.currentText(), "unset": unset.isChecked()}
            if group.isEnabled() and group.currentText() != "Keep current":
                fields["group"] = "" if group.currentText() == "Default" else group.currentText().lower()
            self.request("Saving region flag", "wg-flags", **fields)

    def remove(self):
        selected = self.table.selected()
        if len(selected) != 1:
            return
        id = selected[0]["id"]
        if QMessageBox.question(self, "Delete region", f"Delete {id} and detach its child regions?") == QMessageBox.Yes:
            self.request("Deleting region", "wg-delete", id=id)

    def locate(self, data):
        points = data["region"].get("points")
        if points:
            self.show_map.emit(self.world.currentData(), points)


class Mobs(WorldWorkspace):
    def __init__(self, operator):
        super().__init__(operator, "Mob management")
        action(self.controls, "Refresh", self.refresh)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search species or spawn category")
        self.controls.addWidget(self.search, 1)
        self.snapshot = ()
        self.model = Rows(("Category", "Mob", "Enabled", "Loaded", "Archived", "Overrides"), lambda row, c:
                          (row["category"], row["type"], "On" if row["enabled"] else "Off", row["loaded"], row["saved"],
                           row["overrides"])[c], parent=self)
        self.table = Table(self.model)
        self.root.addWidget(self.table, 1)
        row = toolbar(self.root)
        action(row, "Toggle selected mob…", self.toggle)
        action(row, "Attributes…", self.attributes)
        row.addStretch()
        self.search.textChanged.connect(self.filter)
        self.world.currentIndexChanged.connect(lambda _: self.refresh())
        self.connected()

    def reset(self):
        self.snapshot = ()
        self.filter()

    def request(self, label, action_name, done, **values):
        if world := self.world.currentData():
            self.operator.run(label, lambda c: request_json(c, "/v1/mobs", 256 * 1024,
                              {"action": action_name, "world": world, **values}),
                              lambda data: done(data) if world == self.world.currentData() else None)

    def refresh(self):
        self.request("Reading mob types", "mob-list", self.display)

    def display(self, data):
        self.snapshot = data["mobs"]
        self.info.setText(f"{len(self.snapshot)} species in this world")
        self.filter()

    def filter(self, *_):
        needle = self.search.text().casefold()
        self.model.replace(row for row in self.snapshot if needle in f"{row['type']} {row['category']}".casefold())

    def toggle(self):
        rows = self.table.selected()
        if len(rows) == 1:
            selected = rows[0]
            enabled = not selected["enabled"]
            label = "Restore archived mobs" if enabled else "Archive mobs and block new spawns"
            if QMessageBox.question(self, label, f"{label} for {selected['type']} in the selected world?") == QMessageBox.Yes:
                self.request(label, "mob-toggle", self.display, type=selected["type"], enabled=enabled)

    def attributes(self):
        rows = self.table.selected()
        if len(rows) != 1:
            return
        species = rows[0]["type"]
        self.request("Reading species attributes", "mob-attributes",
                     lambda data: self.edit_attribute(data, species), type=species)

    def edit_attribute(self, data, species):
        options = {row["id"]: row for row in data["attributes"]}
        name, accepted = QInputDialog.getItem(self, species, "Attribute", list(options), 0, False)
        if not accepted or name not in options:
            return
        row = options[name]
        current = row.get("override", row["default"])
        value, accepted = QInputDialog.getText(self, name, f"Value (default {row['default']:g}) or 'reset'", text=str(current))
        if not accepted:
            return
        if value.strip().lower() == "reset":
            self.request("Resetting mob attribute", "mob-attribute-reset", lambda _: self.refresh(), type=species, attribute=name)
        else:
            try:
                number = float(value)
                if not (-1e6 <= number <= 1e6):
                    raise ValueError
            except ValueError:
                self.info.setText("Enter a finite base value.")
                return
            self.request("Saving mob attribute", "mob-attribute-set", lambda _: self.refresh(),
                         type=species, attribute=name, value=number)
