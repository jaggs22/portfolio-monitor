"""Give an openpyxl-written workbook cached formula values, so previewers (iPhone Files, Mail, Quick Look, Google
Drive preview) show numbers instead of blanks. LibreOffice recalculates a copy; its values are written into the
original file's XML next to each formula, so formatting, comments and formulas stay exactly as openpyxl wrote them.

Optional: if LibreOffice is not installed the workbook is left as it is (Excel recalculates on open anyway)."""
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from xml.sax.saxutils import escape

PROFILE_XCU = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="ODFRecalcMode" oor:op="fuse"><value>0</value></prop></item>
</oor:items>"""

ERRORS = {"#DIV/0!", "#N/A", "#NAME?", "#NULL!", "#NUM!", "#REF!", "#VALUE!"}


def soffice():
    return shutil.which("soffice") or shutil.which("libreoffice")


def _lo_values(path, timeout):
    """Recalculate a copy with LibreOffice. Returns {sheet: {coord: value}} for formula cells, or None."""
    exe = soffice()
    if not exe:
        return None
    from openpyxl import load_workbook
    with tempfile.TemporaryDirectory() as tmp:
        prof = os.path.join(tmp, "profile")
        os.makedirs(os.path.join(prof, "user"))
        with open(os.path.join(prof, "user", "registrymodifications.xcu"), "w") as f:
            f.write(PROFILE_XCU)
        src = os.path.join(tmp, "in.xlsx")
        shutil.copy(path, src)
        outd = os.path.join(tmp, "out")
        os.makedirs(outd)
        subprocess.run([exe, f"-env:UserInstallation=file://{prof}", "--headless", "--norestore", "--convert-to", "xlsx", "--outdir", outd, src],
                       check=True, timeout=timeout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        res = os.path.join(outd, "in.xlsx")
        if not os.path.exists(res):
            return None
        formulas = load_workbook(path)
        values = load_workbook(res, data_only=True)
        out = {}
        for ws in formulas.worksheets:
            vs = values[ws.title]
            d = {}
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, str) and c.value.startswith("="):
                        d[c.coordinate] = vs[c.coordinate].value
            out[ws.title] = d
        return out


def _sheet_paths(z):
    wb = z.read("xl/workbook.xml").decode()
    rels = z.read("xl/_rels/workbook.xml.rels").decode()
    rid_to_target = dict(re.findall(r'<Relationship[^>]*Id="([^"]+)"[^>]*Target="([^"]+)"', rels))
    rid_to_target.update({b: a for a, b in re.findall(r'<Relationship[^>]*Target="([^"]+)"[^>]*Id="([^"]+)"', rels)})
    out = {}
    for name, rid in re.findall(r'<sheet[^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wb):
        t = rid_to_target[rid].lstrip("/")
        out[name.replace("&amp;", "&").replace("&apos;", "'")] = t if t.startswith("xl/") else "xl/" + t
    return out


CELL = re.compile(r'<c r="([A-Z]+[0-9]+)"([^>]*)>(<f>.*?</f>)(?:<v>.*?</v>|<v\s*/>)?</c>', re.S)


def _inject(xml, vals):
    def rep(m):
        coord, attrs, f = m.group(1), m.group(2), m.group(3)
        if coord not in vals:
            return m.group(0)
        v = vals[coord]
        attrs = re.sub(r'\s+t="[^"]*"', "", attrs)
        if v is None:
            return f'<c r="{coord}"{attrs}>{f}</c>'
        if isinstance(v, bool):
            return f'<c r="{coord}"{attrs} t="b">{f}<v>{int(v)}</v></c>'
        if isinstance(v, (int, float)):
            return f'<c r="{coord}"{attrs}>{f}<v>{repr(float(v)) if isinstance(v, float) else v}</v></c>'
        if hasattr(v, "toordinal"):  # dates come back as datetime; Excel serial
            import datetime as dt
            base = dt.datetime(1899, 12, 30)
            vv = v if isinstance(v, dt.datetime) else dt.datetime(v.year, v.month, v.day)
            return f'<c r="{coord}"{attrs}>{f}<v>{(vv - base).days + (vv - base).seconds / 86400}</v></c>'
        s = str(v)
        if s in ERRORS:
            return f'<c r="{coord}"{attrs} t="e">{f}<v>{s}</v></c>'
        return f'<c r="{coord}"{attrs} t="str">{f}<v>{escape(s)}</v></c>'
    return CELL.sub(rep, xml)


def recalc(path, timeout=120):
    """Write cached values into path. Returns {"status", "errors": [(sheet, cell, err)], "formulas": n} or None if no LibreOffice."""
    vals = _lo_values(path, timeout)
    if vals is None:
        return None
    errors, n = [], 0
    for sheet, d in vals.items():
        for coord, v in d.items():
            n += 1
            if isinstance(v, str) and v in ERRORS:
                errors.append((sheet, coord, v))
    tmp = path + ".tmp"
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        paths = _sheet_paths(zin)
        back = {v: k for k, v in paths.items()}
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename in back and back[item.filename] in vals:
                data = _inject(data.decode("utf-8"), vals[back[item.filename]]).encode("utf-8")
            if item.filename == "xl/workbook.xml":
                # tell Excel to recalculate fully on open anyway, so nothing stale survives an edit elsewhere
                s = data.decode()
                if "<calcPr" in s:
                    s = re.sub(r"<calcPr([^>]*)/>", lambda m: "<calcPr" + re.sub(r'\s+fullCalcOnLoad="[^"]*"', "", m.group(1)) + ' fullCalcOnLoad="1"/>', s)
                else:
                    s = s.replace("</workbook>", '<calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>')
                data = s.encode()
            zout.writestr(item, data)
    os.replace(tmp, path)
    return {"status": "errors_found" if errors else "success", "errors": errors, "formulas": n}
