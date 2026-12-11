"""WorldEdit selection, verified Bridge previews, and clipboard tools."""

from uuid import uuid4

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QInputDialog,
                              QLineEdit, QMessageBox, QSpinBox)
from finder.enginehub import point_text, selection_points, worldedit
from .widgets import Rows, Table, action, heading, toolbar
from .world_tools import WorldWorkspace


class Edit(WorldWorkspace):
    show_map = Signal(str, object)

    def __init__(self, operator):
        super().__init__(operator, "WorldEdit", "world_edit")
        self.session = str(uuid4())
        self.plan = None
        self.revision = 0
        self.files = ()
        self.world.currentIndexChanged.connect(self.invalidate)
        action(self.controls, "Refresh", self.refresh)
        self.controls.addStretch()
        form = QFormLayout()
        self.root.addLayout(form)
        self.points = QLineEdit()
        self.low, self.high = QLineEdit("64"), QLineEdit("64")
        self.operation = QComboBox()
        self.operation.addItems(("Set", "Replace", "Walls", "Outline", "Stack", "Move", "Copy", "Cut", "Paste"))
        self.pattern, self.mask = QLineEdit("minecraft:stone"), QLineEdit()
        self.target = QLineEdit("0 64 0")
        self.offset = QLineEdit("1 0 0")
        self.repeat = QSpinBox()
        self.repeat.setRange(1, 24)
        self.air = QCheckBox()
        self.air.setChecked(True)
        for label, field in (("Operation", self.operation), ("Selection points (X Z; X Z; …)", self.points),
                             ("Minimum Y", self.low), ("Maximum Y", self.high),
                             ("Pattern", self.pattern), ("Mask", self.mask), ("Paste target X Y Z", self.target),
                             ("Stack / Move offset X Y Z", self.offset), ("Stack copies", self.repeat),
                             ("Ignore air while pasting", self.air)):
            form.addRow(label, field)
            if isinstance(field, QLineEdit):
                field.textChanged.connect(self.invalidate)
        self.operation.currentIndexChanged.connect(self.invalidate)
        self.repeat.valueChanged.connect(self.invalidate)
        self.air.toggled.connect(self.invalidate)

        row = toolbar(self.root)
        action(row, "Preview", self.preview)
        action(row, "Show preview on map", self.locate)
        self.apply_button = action(row, "Apply…", self.apply, name="primary")
        action(row, "Undo…", lambda: self.history("undo"))
        action(row, "Redo…", lambda: self.history("redo"))
        self.clip_status = heading("", "muted")
        self.root.addWidget(self.clip_status)
        self.model = Rows(("Schematic on server",), lambda item, _: str(item), parent=self)
        self.table = Table(self.model)
        self.root.addWidget(self.table, 1)
        row = toolbar(self.root)
        action(row, "Load", lambda: self.schematic("load"))
        action(row, "Save…", lambda: self.schematic("save"))
        action(row, "Delete…", lambda: self.schematic("delete"))
        action(row, "Rotate clipboard", lambda: self.request("we-transform", transform="rotate", turns=1))
        action(row, "Flip X", lambda: self.request("we-transform", transform="flip-x"))
        action(row, "Flip Z", lambda: self.request("we-transform", transform="flip-z"))
        self.connected()
        self.invalidate()

    def invalidate(self, *_):
        self.plan = None
        self.revision += 1
        if hasattr(self, "apply_button"):
            self.apply_button.setEnabled(False)

    def reset(self):
        self.session = str(uuid4())
        self.invalidate()
        self.model.replace(())
        self.clip_status.clear()

    def set_destination(self, world, x, z):
        self.target_world(world)
        previous = self.target.text().split()
        y = previous[1] if len(previous) == 3 else "64"
        self.target.setText(f"{x} {y} {z}")
        self.operation.setCurrentText("Paste")

    def use_area(self, world, points):
        self.target_world(world)
        self.points.setText(point_text(points))

    def request(self, action_name, receive=None, **params):
        world = self.world.currentData()
        session = self.session
        if world:
            if action_name in ("we-transform", "we-load"):
                self.invalidate()
            self.operator.run("WorldEdit", lambda c: worldedit(c, session, action_name, **params),
                              receive or self.update_info)

    def update_info(self, data):
        self.clip_status.setText(f"{'Clipboard ready' if data['clipboard'] else 'Clipboard empty'} · "
                                 f"{data['undo']} undo · {data['redo']} redo · {data['effectiveLimit']:,} block limit")
        if "schematics" in data:
            self.model.replace(data["schematics"])

    def refresh(self):
        self.request("we-schematics")

    def payload(self):
        world = self.world.currentData()
        if world is None:
            raise ValueError("Choose a world.")
        operation = self.operation.currentText().lower()
        body = {"world": world, "operation": operation, "mask": self.mask.text().strip()}
        if operation in {"set", "replace", "walls", "outline"}:
            body["pattern"] = self.pattern.text().strip()
        if operation != "paste":
            body.update(points=selection_points(self.points.text()), minY=int(self.low.text()), maxY=int(self.high.text()))
        if operation == "paste":
            x, y, z = map(int, self.target.text().split())
            body.update(x=x, y=y, z=z, ignoreAir=self.air.isChecked())
        elif operation in ("stack", "move"):
            dx, dy, dz = map(int, self.offset.text().split())
            body.update(dx=dx, dy=dy, dz=dz, count=self.repeat.value() if operation == "stack" else 1)
        return body

    def preview(self):
        try:
            params = self.payload()
        except ValueError as error:
            self.info.setText(str(error))
            return

        token = self.revision

        def shown(data):
            if token != self.revision:
                return
            try:
                if self.payload() != params:
                    return
            except ValueError:
                return
            self.plan = params, data
            low, high = data["minimum"], data["maximum"]
            self.info.setText(f"Up to {data['volume']:,} blocks · X {low['x']}–{high['x']} · Y {low['y']}–{high['y']} · Z {low['z']}–{high['z']}")
            self.apply_button.setEnabled(True)

        self.request("we-preview", shown, **params)

    def locate(self):
        if self.plan:
            params, data = self.plan
            low, high = data["minimum"], data["maximum"]
            self.show_map.emit(params["world"], [{"x": low["x"], "z": low["z"]}, {"x": high["x"] + 1, "z": high["z"] + 1}])

    def apply(self):
        if not self.plan:
            return
        params, data = self.plan
        label = params["operation"].title()
        if params["operation"] != "copy" and QMessageBox.question(
                self, label, f"{label} up to {data['volume']:,} blocks in {self.world.currentText()}?") != QMessageBox.Yes:
            return
        self.invalidate()

        def done(result):
            self.update_info(result)
            self.info.setText(f"{label} completed · {result['changed']:,} blocks changed.")
        self.request("we-apply", done, confirmed=True, **params)

    def history(self, action_name):
        if QMessageBox.question(self, action_name.title(), f"{action_name.title()} the last operation in this workspace?") == QMessageBox.Yes:
            self.invalidate()
            self.request("we-" + action_name)

    def schematic(self, action_name):
        if action_name == "save":
            name, accepted = QInputDialog.getText(self, "Save schematic", "Filename")
            if not accepted:
                return
        else:
            selected = self.table.selected()
            if not selected:
                return
            name = selected[0]
        if action_name == "delete" and QMessageBox.question(self, "Delete schematic", f"Delete {name} from the server?") != QMessageBox.Yes:
            return
        if name.strip():
            self.request("we-" + action_name, name=name)
