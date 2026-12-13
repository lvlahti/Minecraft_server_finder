from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

from finder.plugin_updates import Release, stage, inspect_server, version


def jar(v):
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("plugin.yml", f"name: lvl_CustomItems\nmain: io.github.lvlahti.customitems.CustomItems\nversion: '{v}'\napi-version: '26.3'\n")
        archive.writestr("io/github/lvlahti/customitems/CustomItems.class",b"test")
    return stream.getvalue()


class Local:
    def __init__(self, root):
        self.file = lambda p: root / p.lstrip("/")
    def normalize(self, folder):
        return folder
    def lstat(self, p):
        return self.file(p).lstat()
    def mkdir(self, p, mode):
        self.file(p).mkdir()
    def listdir_attr(self, p):
        for item in self.file(p).iterdir():
            yield SimpleNamespace(filename=item.name,st_mode=item.stat().st_mode,st_size=item.stat().st_size)
    @contextmanager
    def open(self, p, mode):
        with self.file(p).open("xb" if mode=="wx" else mode) as f:
            f.prefetch = lambda *a, **k: None
            f.set_pipelined = lambda b: None
            yield f
    def rename(self, src, dst):
        self.file(src).rename(self.file(dst))
    def remove(self, p):
        self.file(p).unlink()


class Updates(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fs = Local(Path(tmp.name))
        self.fs.file("/plugins").mkdir()
        self.fs.file("/bukkit.yml").write_text("settings:\n  update-folder: update\n")
        self.name = "lvl_CustomItems.jar"
        self.live = self.fs.file("/plugins/"+self.name)
        self.old = jar("0.1.0")
        self.live.write_bytes(self.old)
        new = jar("0.2.0")
        self.release = Release("lvl_CustomItems","0.2.0",new,sha256(new).hexdigest(),"",False)

    def test_stage(self):
        root, found = inspect_server(self.fs,"/plugins")
        args = (self.fs, root, *found["lvl_CustomItems"], self.release)
        stage(*args)
        self.assertEqual(self.live.read_bytes(), self.old)
        self.assertEqual(self.fs.file("/plugins/update/"+self.name).read_bytes(),self.release.data)
        self.assertEqual(next(self.fs.file("/finder-plugin-backups").glob("*.bak")).read_bytes(),self.old)
        with self.assertRaises(ValueError):
            stage(*args)

    def test_reject(self):
        for r in (replace(self.release,digest="bad"),replace(self.release,version="0.0.1")):
            with self.assertRaises(ValueError):
                stage(self.fs,"/plugins",self.name,"0.1.0",r)
        self.assertFalse(self.fs.file("/plugins/update/"+self.name).exists())
        self.assertGreater(version("0.1.0-finder.10"), version("0.1.0-finder.4"))

    def test_other_folder(self):
        self.fs.file("/bukkit.yml").write_text("settings:\n  update-folder: custom\n")
        with self.assertRaises(ValueError):
            inspect_server(self.fs,"/plugins")

