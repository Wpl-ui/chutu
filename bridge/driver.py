"""GstarCAD ActiveX adapter. All calls belong to one COM apartment."""

import math
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import winreg
from contextlib import contextmanager

import pythoncom
import pywintypes
from win32com.client import VARIANT, dynamic
import win32api
import win32event

from . import geometry as g

PDF_DRIVER = "DWG To PDF.pc3"


class Stop(RuntimeError):
    """A user-actionable condition that must end the current operation."""


def progids():
    for name in ("Gcad.Application.26", "Gcad.Application", "GStarCAD.Application"):
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, name + "\\CLSID"):
                yield name
        except FileNotFoundError:
            continue


def connect(launch=False):
    installed = list(progids())
    if not installed:
        raise Stop("GstarCAD COM is not registered. Install and start GstarCAD on this Windows PC.")
    for name in installed:
        try:
            obj = pythoncom.GetActiveObject(pywintypes.IID(name))
        except pywintypes.com_error as exc:
            if exc.hresult != -2147221021:
                raise
            continue
        return dynamic.Dispatch(obj.QueryInterface(pythoncom.IID_IDispatch))
    if not launch:
        raise Stop("Start GstarCAD in the same Windows session and privilege level, then call cad_status.")
    start_application(installed[0])
    return wait_for_application()


def start_application(progid):
    """Start CAD from the desktop shell, not as a child that could be killed when the agent closes."""
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + "\\CLSID") as entry:
        clsid = winreg.QueryValue(entry, None)
    command = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, f"CLSID\\{clsid}\\LocalServer32")
    program = re.match(r'"?([A-Za-z]:\\[^"]*?\.exe)', command, re.IGNORECASE)
    if not program or not Path(program[1]).is_file():
        raise Stop("The registered GstarCAD program was not found. Ask the user to start GstarCAD.")
    explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
    subprocess.Popen([explorer, program[1]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def wait_for_application(seconds=40):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        time.sleep(1)
        try:
            app = connect()
            if app.GetAcadState().IsQuiescent:
                return app
        except (Stop, AttributeError, pywintypes.com_error):
            continue  # Not registered or still loading.
    raise Stop("GstarCAD is still starting or shows a dialog. Ask the user to check its window, then call "
               "cad_status. Do not start it again.")


@contextmanager
def exclusive():
    lock = win32event.CreateMutex(None, False, r"Local\ChutuGstarCADActiveDocument")
    result = win32event.WaitForSingleObject(lock, 0)
    try:
        if result == win32event.WAIT_ABANDONED:
            raise Stop("Another bridge stopped unexpectedly. Inspect the current drawing first.")
        if result != win32event.WAIT_OBJECT_0:
            raise Stop("Another Chutu client is using CAD. Wait and check cad_status.")
        yield
    finally:
        if result in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
            win32event.ReleaseMutex(lock)
        win32api.CloseHandle(lock)


def directory():
    base = Path(os.environ.get("CHUTU_HOME") or Path.home() / ".chutu").expanduser()
    if not base.is_absolute():
        raise Stop("CHUTU_HOME must be an absolute private directory.")
    return base.resolve()


def file_at(folder, name, suffix=".dwg", *, source=False):
    if (not name or name != name.strip() or len(name) > 140 or not name.isprintable()
            or "/" in name or "\\" in name or ":" in name or os.path.isreserved(name)
            or Path(name).suffix.lower() != suffix or not Path(name).stem.strip(" .")):
        raise Stop(f"Supply a plain {suffix} filename without a drive, path or reserved characters.")
    if folder.is_symlink() or folder.is_junction():
        raise Stop("Use an ordinary local input or drawings folder.")
    path = folder / name
    if path.is_symlink() or path.is_junction() or path.resolve().parent != folder.resolve():
        raise Stop("Links and redirected output names are not supported.")
    if source:
        if not path.is_file():
            raise Stop("Place the trusted drawing in the Chutu input folder first.")
    else:
        if path.exists():
            raise Stop("Name already in use. Pick a new output filename.")
        folder.mkdir(parents=True, exist_ok=True)
    return path


def vector(values):
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, list(values))


def point(p):
    return vector([p[0], p[1], 0.0])


def summary(obj):
    kind = obj.ObjectName
    result = dict(handle=obj.Handle, kind=kind, layer=obj.Layer)
    if kind == "AcDbLine":
        result.update(start=list(obj.StartPoint), end=list(obj.EndPoint), length=obj.Length)
    elif kind in ("AcDbCircle", "AcDbArc"):
        result.update(center=list(obj.Center), radius=obj.Radius)
        if kind == "AcDbArc":
            result.update(start_deg=math.degrees(obj.StartAngle), end_deg=math.degrees(obj.EndAngle))
    elif kind == "AcDbPolyline":
        result.update(coordinates=list(obj.Coordinates), closed=bool(obj.Closed))
    elif kind in ("AcDbText", "AcDbMText"):
        result.update(at=list(obj.InsertionPoint), text=obj.TextString[:512], height=obj.Height)
    elif kind in ("AcDbAlignedDimension", "AcDbRotatedDimension", "AcDbDiametricDimension",
                  "AcDbRadialDimension"):
        result.update(measurement=obj.Measurement, override=obj.TextOverride, at=list(obj.TextPosition))
    elif kind == "AcDbBlockReference":
        result.update(block=obj.Name, at=list(obj.InsertionPoint))
    return result


def create(space, item):
    if isinstance(item, g.Line):
        entity = space.AddLine(point(item.start), point(item.end))
    elif isinstance(item, g.Circle):
        entity = space.AddCircle(point(item.center), item.radius)
    elif isinstance(item, g.Arc):
        entity = space.AddArc(point(item.center), item.radius,
                              math.radians(item.start_deg % 360), math.radians(item.end_deg % 360))
    elif isinstance(item, g.Polyline):
        entity = space.AddLightWeightPolyline(vector(v for p in item.points for v in p))
        entity.Closed = item.closed
    elif isinstance(item, g.Text):
        entity = space.AddText(item.text, point(item.at), item.height)
        if item.angle_deg:
            entity.Rotation = math.radians(item.angle_deg)
    elif isinstance(item, (g.Dimension, g.Diameter)):
        start, end = point(item.start), point(item.end)
        if isinstance(item, g.Dimension):
            entity = space.AddDimAligned(start, end, point(item.at))
        else:
            entity = space.AddDimDiametric(start, end, item.leader)
        if item.height:
            entity.TextHeight = item.height
            entity.ArrowheadSize = item.height
            entity.TextGap = item.height * 0.4
        if item.override is not None:
            entity.TextOverride = item.override
    else:
        raise Stop("Unknown drawing primitive.")
    entity.Layer = item.layer
    return entity


def check_layer(layer):
    if layer.Lock or layer.Freeze or not layer.LayerOn:
        raise Stop("Requested layer is locked, frozen or hidden. Check layers before editing.")


def prepare_layers(doc, shapes):
    existing = {layer.Name.casefold(): layer for layer in doc.Layers}
    required = {s.layer.casefold(): s.layer for s in shapes}
    for key in required.keys() & existing.keys():
        check_layer(existing[key])
    check_layer(doc.ActiveLayer)
    for key in sorted(required.keys() - existing.keys()):
        doc.Layers.Add(required[key])


def key(app, doc):
    return (app.HWND, doc.HWND, doc.ModelSpace.ObjectID, doc.GetVariable("FINGERPRINTGUID"),
            doc.FullName or doc.Name)


def idle(doc):
    if doc.GetVariable("CMDACTIVE") or not doc.Application.GetAcadState().IsQuiescent:
        raise Stop("GstarCAD is busy. Finish the active command before continuing.")


def model(doc):
    if not doc.ActiveLayout.ModelType or doc.GetVariable("INSUNITS") != 4:
        raise Stop("This operation needs model space with INSUNITS=4 (millimeters).")


@contextmanager
def undo(doc):
    doc.StartUndoMark()
    try:
        yield
    finally:
        doc.EndUndoMark()


def protected(app):
    """Creating or opening a drawing can crash CAD, which would lose unsaved edits in every tab."""
    if any(doc.GetVariable("DBMOD") & 1 for doc in app.Documents):
        raise Stop("An open drawing has unsaved edits. Ask the user to save every open drawing first.")


class Session:
    def __init__(self, trace):
        self.trace = trace
        self.records = {}
        self.last_key = None
        self.read_token = None

    def identify(self, app, doc):
        info = key(app, doc)
        if info != self.last_key:
            self.last_key = info
            self.read_token = secrets.token_hex(12)
        owned = self.records.get(info)
        if owned and owned[0]._oleobj_ == doc._oleobj_:
            return owned[1], True
        return self.read_token, False

    def status(self, app):
        info = dict(connected=True, version=str(app.Version), documents=app.Documents.Count,
                    document="none", managed=False, folder=str(directory()), pointers=self.trace.status())
        if info["documents"]:
            doc = app.ActiveDocument
            token, owned = self.identify(app, doc)
            info.update(document=token, managed=owned, name=doc.Name, read_only=bool(doc.ReadOnly),
                        model_space=bool(doc.ActiveLayout.ModelType), units=doc.GetVariable("INSUNITS"),
                        unsaved=bool(doc.GetVariable("DBMOD") & 1), busy=bool(doc.GetVariable("CMDACTIVE")),
                        entities=doc.ModelSpace.Count)
        return info

    def current(self, app, token, *, write=False, require_model=True):
        if not app.Documents.Count:
            raise Stop("No active drawing. Call cad_status.")
        doc = app.ActiveDocument
        actual, owned = self.identify(app, doc)
        if token != actual:
            raise Stop("Active drawing changed or token expired. Call cad_status and inspect before retrying.")
        idle(doc)
        if write and (not owned or doc.ReadOnly):
            raise Stop("Edits require a new drawing or copy created by this MCP session.")
        if require_model:
            model(doc)
        return doc

    def switching(self, app, token):
        if app.Documents.Count:
            self.current(app, token, require_model=False)
            protected(app)
        elif token != "none":
            raise Stop("The drawing was closed. Call cad_status.")
        self.trace.clear()

    def adopt(self, app, doc):
        if not app.Documents.Count or key(app, app.ActiveDocument) != key(app, doc):
            raise Stop("CAD switched documents. No further actions were attempted.")
        self.records[key(app, doc)] = (doc, secrets.token_hex(12))
        return self.status(app)

    def new(self, app, token):
        self.switching(app, token)
        doc = app.Documents.Add()
        if (doc.GetVariable("DWGTITLED") or doc.FullName or doc.ReadOnly
                or key(app, doc) != key(app, app.ActiveDocument)):
            raise Stop("CAD did not activate a new untitled drawing. Inspect the window.")
        idle(doc)
        if doc.GetVariable("INSUNITS") != 4:
            if doc.ModelSpace.Count:
                raise Stop("The default template contains geometry in other units. Check the template.")
            doc.SetVariable("INSUNITS", VARIANT(pythoncom.VT_I2, 4))
        model(doc)
        return self.adopt(app, doc)

    def open_copy(self, app, token, source, output):
        self.switching(app, token)
        location = directory()
        original = file_at(location / "input", source, source=True)
        dest = file_at(location / "drawings", output)
        with original.open("rb") as src, dest.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        doc = app.Documents.Open(str(dest), False)
        if doc.ReadOnly or not dest.samefile(doc.FullName):
            raise Stop("The working copy was not activated as expected. Inspect CAD.")
        idle(doc)
        return self.adopt(app, doc)

    def draw(self, app, token, shapes):
        doc = self.current(app, token, write=True)
        start = doc.ModelSpace.Count
        handles = []
        self.trace.begin(app, doc)
        with undo(doc):
            prepare_layers(doc, shapes)
            for item in shapes:
                self.current(app, token, write=True)
                entity = create(doc.ModelSpace, item)
                handles.append(entity.Handle)
                self.trace.created(item)
        self.current(app, token, write=True)
        if doc.ModelSpace.Count != start + len(shapes):
            raise Stop("Unexpected number of new entities. Inspect the batch before continuing.")
        return dict(document=token, created=len(handles), handles=handles, total=doc.ModelSpace.Count)

    def edit(self, app, token, handle, change):
        doc = self.current(app, token, write=True)
        obj = doc.HandleToObject(handle)
        if obj.OwnerID != doc.ModelSpace.ObjectID or obj.Handle.casefold() != handle.casefold():
            raise Stop("Only model-space entities at the top level can be edited.")
        check_layer(doc.Layers.Item(obj.Layer))
        before = summary(obj)
        if isinstance(change, (g.ReplaceText, g.Height)) and before["kind"] != "AcDbText":
            raise Stop("Text edits require a single-line text entity.")
        if isinstance(change, g.Override) and "measurement" not in before:
            raise Stop("Dimension overrides require a supported dimension.")
        self.trace.begin(app, doc)
        with undo(doc):
            self.current(app, token, write=True)
            if isinstance(change, g.Move):
                obj.Move(point([0, 0]), point(change.delta))
            elif isinstance(change, g.ReplaceText):
                obj.TextString = change.text
            elif isinstance(change, g.Height):
                obj.Height = change.height
            elif isinstance(change, g.Override):
                obj.TextOverride = change.text or ""
            else:
                raise Stop("Unsupported edit.")
            obj.Update()
        after = summary(obj)
        self.trace.entity(after, review=False)
        return dict(document=token, before=before, after=after)

    def entities(self, app, token, offset, limit):
        doc = self.current(app, token, require_model=False)
        space = doc.ModelSpace
        count = space.Count
        end = min(offset + limit, count)
        self.trace.begin(app, doc)
        items = []
        for i in range(offset, end):
            row = summary(space.Item(i))
            items.append(row)
            self.trace.entity(row, review=True)
        self.current(app, token, require_model=False)
        return dict(document=token, total=count, items=items,
                    next_offset=end if end < count else None, scope="top-level model space only")

    def zoom(self, app, token):
        doc = self.current(app, token, write=True)
        self.trace.clear()
        app.ZoomExtents()
        return dict(document=token, entities=doc.ModelSpace.Count)

    def save(self, app, token, output):
        doc = self.current(app, token, write=True)
        destination = file_at(directory() / "drawings", output)
        previous = key(app, doc)
        doc.SaveAs(str(destination), 64)
        if (not destination.is_file() or not destination.samefile(doc.FullName)
                or doc.GetVariable("DBMOD") & 1):
            raise Stop("Save could not be verified. Inspect CAD and the output folder.")
        self.records.pop(previous, None)
        result = self.adopt(app, doc)
        result["output"] = destination.name
        result["bytes"] = destination.stat().st_size
        return result

    def close(self, app, token):
        doc = self.current(app, token, write=True, require_model=False)
        if not doc.FullName or doc.GetVariable("DBMOD") & 1:
            raise Stop("Only saved, unmodified managed drawings can be closed.")
        previous = key(app, doc)
        self.trace.clear()
        doc.Close(False)
        self.records.pop(previous, None)
        return dict(closed=True)

    def pdf(self, app, token, output, paper, landscape):
        doc = self.current(app, token, write=True)
        if not doc.FullName or doc.GetVariable("DBMOD") & 1 or not doc.ModelSpace.Count:
            raise Stop("Save the nonempty working drawing before plotting.")
        protected(app)
        if doc.GetVariable("BACKGROUNDPLOT") != 0:
            raise Stop("Foreground plotting is required. No system setting was changed.")
        folder = directory() / "drawings"
        dest = file_at(folder, output, ".pdf")
        original = Path(doc.FullName).resolve(strict=True)
        if original.parent != folder.resolve() or original.suffix.lower() != ".dwg":
            raise Stop("Plotting requires a managed DWG in drawings.")
        self.trace.clear()
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".dwg", delete_on_close=False) as tmp:
            with original.open("rb") as src:
                shutil.copyfileobj(src, tmp)
            tmp.close()
            copy = app.Documents.Open(tmp.name, True)
            if not Path(tmp.name).samefile(copy.FullName):
                raise Stop("Unexpected plot copy. Inspect the active drawing.")
            try:
                if not copy.ReadOnly:
                    raise Stop("The plot copy did not open read-only.")
                idle(copy)
                model(copy)
                layout = copy.ActiveLayout
                layout.RefreshPlotDeviceInfo()
                if PDF_DRIVER not in layout.GetPlotDeviceNames():
                    raise Stop("DWG To PDF.pc3 is unavailable.")
                layout.ConfigName = PDF_DRIVER
                layout.RefreshPlotDeviceInfo()
                choices = list(layout.GetCanonicalMediaNames())
                if paper not in choices:
                    named = sorted(choices, key=lambda name: name.startswith("User"))
                    raise Stop("Specify a listed canonical paper name: " + ", ".join(named[:50]))
                layout.CanonicalMediaName = paper
                layout.PaperUnits = 1
                w, h = layout.GetPaperSize()
                layout.PlotRotation = int((w > h) != landscape)
                layout.PlotType = 1
                layout.CenterPlot = True
                layout.UseStandardScale = True
                layout.StandardScale = 0
                if (key(app, copy) != key(app, app.ActiveDocument)
                        or layout.ConfigName != PDF_DRIVER or layout.CanonicalMediaName != paper):
                    raise Stop("Check the active plot copy, device and paper.")
                if not copy.Plot.PlotToFile(str(dest)):
                    raise Stop("CAD did not confirm PDF creation.")
            finally:
                copy.Close(False)
        with dest.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                raise Stop("Output is not a PDF.")
        return dict(file=dest.name, bytes=dest.stat().st_size, scale="fit to extents", paper=paper)
