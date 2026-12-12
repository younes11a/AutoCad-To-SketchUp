#!/usr/bin/env python3
"""CAD to 3D for SketchUp: desktop app. Open a DWG/DXF, set layer heights, export .dae/.obj.

Run:  python cad_to_3d_app.py
Needs ONE DWG converter installed (not needed if you open a .dxf):
  - LibreDWG       (command: dwg2dxf)           https://www.gnu.org/software/libredwg/
  - ODA File Converter (command: ODAFileConverter) https://www.opendesign.com/guestfiles/oda_file_converter
No Python packages required.
"""
import math, os, shutil, subprocess, sys, tempfile

UNITS = {"mm": 0.001, "cm": 0.01, "m": 1.0, "in": 0.0254, "ft": 0.3048}
# sensible (default height, wall thickness, max wall thickness) per drawing unit
UNIT_DEFAULTS = {"mm": (3000, 200, 600), "cm": (300, 20, 60), "m": (3, 0.2, 0.6),
                 "in": (118, 8, 24), "ft": (10, 0.67, 2)}


# ---------- step 1: DWG -> DXF ----------
def dwg_to_dxf(dwg, out_dir):
    dxf = os.path.join(out_dir, os.path.splitext(os.path.basename(dwg))[0] + ".dxf")
    tool = shutil.which("dwg2dxf")
    if tool:
        subprocess.run([tool, "-y", "-o", dxf, dwg], check=True)
        return dxf
    tool = shutil.which("ODAFileConverter") or next((p for p in [
        r"C:\Program Files\ODA\ODAFileConverter\ODAFileConverter.exe",
        "/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter"] if os.path.exists(p)), None)
    if tool:
        src = tempfile.mkdtemp()
        shutil.copy(dwg, src)
        # args: input dir, output dir, version, format (DXF = ASCII), recurse, audit
        subprocess.run([tool, src, out_dir, "ACAD2018", "DXF", "0", "1"], check=True)
        if os.path.exists(dxf):
            return dxf
    sys.exit("No DWG converter found. Install LibreDWG (dwg2dxf) or ODA File Converter, "
             "or convert the file to DXF yourself and open the .dxf.")


# ---------- step 2: read DXF ----------
def parse_dxf(path):
    with open(path, "r", errors="ignore") as f:
        lines = [l.strip() for l in f.read().splitlines()]
    ents, cur, in_ent, vtx, prev_sec = [], None, False, False, False
    for i in range(0, len(lines) - 1, 2):
        try:
            c = int(lines[i])
        except ValueError:
            continue
        v = lines[i + 1]
        if c == 2 and prev_sec:
            in_ent, prev_sec = (v == "ENTITIES"), False
            continue
        prev_sec = False
        if c == 0:
            if v == "SECTION": prev_sec, cur = True, None; continue
            if v == "ENDSEC": in_ent, cur = False, None; continue
            if not in_ent: continue
            if v == "VERTEX": vtx = True; continue
            if v == "SEQEND": vtx, cur = False, None; continue
            vtx = False
            cur = {"t": v, "layer": "0", "pts": [], "closed": False, "r": 0.0, "ps": False} \
                if v in ("LINE", "LWPOLYLINE", "POLYLINE", "CIRCLE") else None
            if cur: ents.append(cur)
            continue
        if cur is None: continue
        try: n = float(v)
        except ValueError: n = 0.0
        if c == 8:
            if not vtx: cur["layer"] = v
        elif c == 67: cur["ps"] = bool(int(n))            # paper-space entity
        elif c == 70 and cur["t"] in ("LWPOLYLINE", "POLYLINE"):
            if not vtx: cur["closed"] = bool(int(n) & 1)  # vertex flags must not overwrite the header flag
        elif c == 40 and cur["t"] == "CIRCLE": cur["r"] = n
        elif c in (10, 11):
            if cur["t"] == "POLYLINE" and not vtx: continue
            cur["pts"].append([n, 0.0])
        elif c in (20, 21) and cur["pts"]: cur["pts"][-1][1] = n
    return [e for e in ents if not e["ps"]]


# ---------- step 3: build geometry ----------
def area(p): return sum(p[i][0]*p[(i+1) % len(p)][1] - p[(i+1) % len(p)][0]*p[i][1] for i in range(len(p))) / 2
def cross(a, b, c): return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
def in_tri(p, a, b, c): return cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0

def clean(poly, eps=1e-6):
    """Remove consecutive duplicate points and a repeated closing point."""
    out = []
    for p in poly:
        if not out or abs(p[0]-out[-1][0]) > eps or abs(p[1]-out[-1][1]) > eps:
            out.append(p)
    while len(out) > 1 and abs(out[0][0]-out[-1][0]) <= eps and abs(out[0][1]-out[-1][1]) <= eps:
        out.pop()
    return out

def seg_dist(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    l2 = dx*dx + dy*dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((p[0]-a[0])*dx + (p[1]-a[1])*dy) / l2))
    return math.hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dy)

def inside(p, poly):
    r, n, j = False, len(poly), len(poly) - 1
    for i in range(n):
        if (poly[i][1] > p[1]) != (poly[j][1] > p[1]) and \
           p[0] < (poly[j][0]-poly[i][0]) * (p[1]-poly[i][1]) / (poly[j][1]-poly[i][1]) + poly[i][0]:
            r = not r
        j = i
    return r

def near_poly(p, poly, tol):
    """True if the point is inside the polygon or within tol of its edge."""
    return inside(p, poly) or any(seg_dist(p, poly[i], poly[(i+1) % len(poly)]) <= tol for i in range(len(poly)))

def drop_contained(polys):
    """Drop duplicate polygons and polygons lying entirely inside a bigger one,
    so overlapping copies of the same wall are only built once."""
    if len(polys) > 3000: return polys
    kept, boxes = [], []
    for p in sorted(polys, key=lambda q: -abs(area(q))):
        xs, ys = [q[0] for q in p], [q[1] for q in p]
        bb = (min(xs), min(ys), max(xs), max(ys))
        hit = False
        for k, b in zip(kept, boxes):
            tol = 1e-6 * max(b[2]-b[0], b[3]-b[1], 1e-9)
            if bb[0] >= b[0]-tol and bb[1] >= b[1]-tol and bb[2] <= b[2]+tol and bb[3] <= b[3]+tol \
               and all(near_poly(q, k, tol) for q in p):
                hit = True; break
        if not hit:
            kept.append(p); boxes.append(bb)
    return kept

def ear_clip(p):
    idx, out, guard = list(range(len(p))), [], 0
    while len(idx) > 3 and guard < 10000:
        guard += 1
        n, found = len(idx), False
        for i in range(n):
            a, b, c = idx[i-1], idx[i], idx[(i+1) % n]
            if cross(p[a], p[b], p[c]) <= 0: continue
            if any(in_tri(p[j], p[a], p[b], p[c]) for j in idx if j not in (a, b, c)): continue
            out.append((a, b, c)); idx.pop(i); found = True; break
        if not found: break
    if len(idx) == 3: out.append(tuple(idx))
    return out

def extrude(poly, z0, h, tris):
    p = clean(poly)
    if len(p) < 3: return
    if area(p) < 0: p.reverse()
    z1 = z0 + h
    for a, b, c in ear_clip(p):
        tris.append(((*p[a], z1), (*p[b], z1), (*p[c], z1)))
        tris.append(((*p[c], z0), (*p[b], z0), (*p[a], z0)))
    for i in range(len(p)):
        a, b = p[i], p[(i+1) % len(p)]
        tris.append(((*a, z0), (*b, z0), (*b, z1)))
        tris.append(((*a, z0), (*b, z1), (*a, z1)))

def seg_rect(a, b, t):
    dx, dy = b[0]-a[0], b[1]-a[1]
    l = math.hypot(dx, dy)
    if l < 1e-9: return None
    nx, ny = -dy/l*t/2, dx/l*t/2
    return [[a[0]+nx, a[1]+ny], [b[0]+nx, b[1]+ny], [b[0]-nx, b[1]-ny], [a[0]-nx, a[1]-ny]]

def _norm_seg(a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    l = math.hypot(dx, dy)
    if l < 1e-6: return None
    ux, uy = dx/l, dy/l
    if ux < -1e-9 or (abs(ux) <= 1e-9 and uy < 0):
        a, b, ux, uy = b, a, -ux, -uy
    return [a, b, ux, uy, l]

def wall_pairs(segs, maxgap, mingap=0.0, maxang=30.0):
    """Merge parallel line pairs into wall polygons (gap between mingap and maxgap). Partial overlaps are split and
    the leftover pieces go back into the pool. Returns (polygons, unpaired segments)."""
    work, seen = [], set()
    for a, b in segs:
        key = tuple(sorted([(round(a[0], 3), round(a[1], 3)), (round(b[0], 3), round(b[1], 3))]))
        if key in seen: continue
        seen.add(key)
        s = _norm_seg(a, b)
        if s: work.append(s)

    sin_max = math.sin(math.radians(max(0.0, min(80.0, maxang))))
    polys, rest = [], []
    while work:
        s = work.pop()
        a, _, ux, uy, l = s
        nx, ny = -uy, ux
        best, bd = None, 1e18
        for k, t in enumerate(work):
            if abs(ux*t[3] - uy*t[2]) > max(sin_max, 0.005): continue    # angle between lines too big
            p1 = (t[0][0]-a[0])*ux + (t[0][1]-a[1])*uy
            p2 = (t[1][0]-a[0])*ux + (t[1][1]-a[1])*uy
            if abs(p2 - p1) < 1e-9: continue
            q1 = (t[0][0]-a[0])*nx + (t[0][1]-a[1])*ny
            q2 = (t[1][0]-a[0])*nx + (t[1][1]-a[1])*ny
            lo, hi = max(0.0, min(p1, p2)), min(l, max(p1, p2))
            if hi - lo < 0.3 * min(l, t[4]): continue
            # distance between the two lines at both ends of the overlap
            dl = q1 + (q2 - q1) * (lo - p1) / (p2 - p1)
            dh = q1 + (q2 - q1) * (hi - p1) / (p2 - p1)
            if dl * dh <= 0: continue                                     # lines cross each other
            if min(abs(dl), abs(dh)) < max(1e-6, mingap * 0.999) or max(abs(dl), abs(dh)) > maxgap: continue
            avg = (abs(dl) + abs(dh)) / 2
            if avg >= bd: continue
            best, bd = (k, t, lo, hi, p1, p2), avg
        if not best:
            rest.append((s[0], s[1])); continue

        k, t, lo, hi, p1, p2 = best
        work.pop(k)
        A = [a[0]+ux*lo, a[1]+uy*lo]
        B = [a[0]+ux*hi, a[1]+uy*hi]

        def on_t(x):   # point on t at projection x along s
            f = (x - p1) / (p2 - p1)
            return [t[0][0] + (t[1][0]-t[0][0])*f, t[0][1] + (t[1][1]-t[0][1])*f]
        polys.append([A, B, on_t(hi), on_t(lo)])

        def push(p, q):
            n = _norm_seg(p, q)
            if n and n[4] > 1e-3: work.append(n)
        # remainders of s
        if lo > 1e-6: push(a, A)
        if hi < l - 1e-6: push(B, s[1])
        # remainders of t (point on t at projection x)
        tlo, thi = (p1, p2) if p1 <= p2 else (p2, p1)
        t_start, t_end = (t[0], t[1]) if p1 <= p2 else (t[1], t[0])
        if lo > tlo + 1e-6: push(t_start, on_t(lo))
        if hi < thi - 1e-6: push(on_t(hi), t_end)
    return polys, rest


def build(ents, heights, elevs, default_h, mingap, skip, maxgap=600, maxang=30.0):
    # Group by (height, base Z), not by layer, so the two faces of a wall pair up
    # even when they are drawn on different layers that share the same height.
    solids, segs = {}, {}
    for e in ents:
        if e["layer"] in skip: continue
        h = heights.get(e["layer"], default_h)
        z = elevs.get(e["layer"], 0.0)
        if h <= 0: continue
        key = (h, z)
        if e["t"] == "CIRCLE" and e["pts"] and e["r"] > 0:
            cx, cy = e["pts"][0]
            solids.setdefault(key, []).append(
                [[cx + e["r"]*math.cos(k/32*2*math.pi), cy + e["r"]*math.sin(k/32*2*math.pi)] for k in range(32)])
        elif len(e["pts"]) >= 3 and e["closed"]:
            p = clean(e["pts"])
            if len(p) >= 3: solids.setdefault(key, []).append(p)
        else:
            segs.setdefault(key, []).extend(zip(e["pts"], e["pts"][1:]))

    tris = []
    for key in set(solids) | set(segs):
        h, z = key
        polys = list(solids.get(key, []))
        walls, _ = wall_pairs(segs.get(key, []), maxgap, mingap, maxang)   # single lines are NOT walls
        polys += walls
        for p in drop_contained(polys):
            extrude(p, z, h, tris)
    return tris


# ---------- step 4: write files ----------
def write_obj(path, tris, k):
    with open(path, "w") as f:
        f.write("# meters, Z up\n")
        for t in tris:
            for p in t: f.write("v %.5f %.5f %.5f\n" % (p[0]*k, p[1]*k, p[2]*k))
        for i in range(1, len(tris)*3, 3): f.write("f %d %d %d\n" % (i, i+1, i+2))

def write_dae(path, tris, k):
    flat = [c*k for t in tris for p in t for c in p]
    n = len(flat)//3
    with open(path, "w") as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n'
                '<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">\n'
                '<asset><created>2026-01-01T00:00:00Z</created><modified>2026-01-01T00:00:00Z</modified>'
                '<unit name="meter" meter="1"/><up_axis>Z_UP</up_axis></asset>\n'
                '<library_geometries><geometry id="g" name="CAD_Model"><mesh><source id="pos">'
                f'<float_array id="pa" count="{len(flat)}">' + " ".join("%.5f" % v for v in flat) + '</float_array>'
                f'<technique_common><accessor source="#pa" count="{n}" stride="3"><param name="X" type="float"/>'
                '<param name="Y" type="float"/><param name="Z" type="float"/></accessor></technique_common></source>'
                '<vertices id="v"><input semantic="POSITION" source="#pos"/></vertices>'
                f'<triangles count="{n//3}"><input semantic="VERTEX" source="#v" offset="0"/><p>'
                + " ".join(map(str, range(n)))
                + '</p></triangles></mesh></geometry></library_geometries>\n'
                '<library_visual_scenes><visual_scene id="s"><node id="n" name="CAD_Model">'
                '<instance_geometry url="#g"/></node></visual_scene></library_visual_scenes>\n'
                '<scene><instance_visual_scene url="#s"/></scene></COLLADA>')


import tkinter as tk
from tkinter import ttk, filedialog, messagebox


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CAD to 3D for SketchUp")
        self.geometry("1320x640")
        self.ents, self.rows, self.tris = [], {}, []
        self.rz, self.rx, self.last = 0.8, 0.9, None
        self.path = None

        top = ttk.Frame(self); top.pack(fill="x", padx=10, pady=8)
        ttk.Button(top, text="Open DWG / DXF...", command=self.open).pack(side="left")
        self.units = tk.StringVar(value="mm")
        self.dh = tk.StringVar(value="3000")
        self.th = tk.StringVar(value="200")
        self.mg = tk.StringVar(value="600")
        self.ang = tk.StringVar(value="30")
        for text, var, w in (("Units", self.units, 5), ("Default height", self.dh, 8),
                             ("Min wall thickness", self.th, 8), ("Max wall thickness", self.mg, 8), ("Max angle (deg)", self.ang, 5)):
            ttk.Label(top, text="   " + text).pack(side="left")
            if text == "Units":
                cb = ttk.Combobox(top, textvariable=var, values=list(UNITS), width=w, state="readonly")
                cb.pack(side="left")
                cb.bind("<<ComboboxSelected>>", self.units_changed)
            else:
                ttk.Entry(top, textvariable=var, width=w).pack(side="left")

        mid = ttk.Frame(self); mid.pack(fill="both", expand=True, padx=10)
        left = ttk.LabelFrame(mid, text="Layers"); left.pack(side="left", fill="y")
        self.grid = ttk.Frame(left); self.grid.pack(padx=8, pady=6, anchor="n")
        for c, t in enumerate(("Build", "Layer", "Shapes", "Base Z", "Height")):
            ttk.Label(self.grid, text=t, font=("", 9, "bold")).grid(row=0, column=c, padx=4, sticky="w")
        ttk.Button(left, text="Update preview", command=self.rebuild).pack(pady=(0, 8))

        self.cv = tk.Canvas(mid, bg="#f4f4f2", highlightthickness=1, highlightbackground="#bbb")
        self.cv.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self.cv.bind("<Button-1>", lambda e: setattr(self, "last", (e.x, e.y)))
        self.cv.bind("<B1-Motion>", self.drag)
        self.cv.bind("<Configure>", lambda e: self.draw())

        bot = ttk.Frame(self); bot.pack(fill="x", padx=10, pady=8)
        self.btn = ttk.Button(bot, text="Export for SketchUp (.dae + .obj)...", command=self.export, state="disabled")
        self.btn.pack(side="left")
        self.status = tk.StringVar(value="Open a .dwg or .dxf file to begin. Drag the preview to rotate.")
        ttk.Label(bot, textvariable=self.status).pack(side="left", padx=12)

    def num(self, v, d=0.0):
        try: return float(v.get())
        except ValueError: return d

    def units_changed(self, _=None):
        """Reset height / thickness defaults so they make sense for the chosen drawing units."""
        h, t, m = UNIT_DEFAULTS[self.units.get()]
        self.dh.set(str(h)); self.th.set(str(t)); self.mg.set(str(m))
        for on, z, hv in self.rows.values():
            hv.set(str(h))
        self.rebuild()

    def open(self):
        p = filedialog.askopenfilename(filetypes=[("CAD drawings", "*.dwg *.dxf"), ("All files", "*.*")])
        if not p: return
        self.status.set("Reading..."); self.update_idletasks()
        try:
            dxf = p
            if p.lower().endswith(".dwg"):
                dxf = dwg_to_dxf(p, tempfile.mkdtemp())
            self.ents = parse_dxf(dxf)
        except SystemExit as e:
            messagebox.showerror("DWG converter needed", str(e)); self.status.set("Not loaded."); return
        except Exception as e:
            messagebox.showerror("Could not read file", str(e)); self.status.set("Not loaded."); return
        if not self.ents:
            messagebox.showwarning("Nothing found", "No lines, polylines or circles found. For DXF files, use ASCII DXF.")
            self.status.set("Nothing found."); return
        self.path = p
        for w in self.grid.winfo_children():
            if int(w.grid_info()["row"]) > 0: w.destroy()
        self.rows, counts = {}, {}
        for e in self.ents: counts[e["layer"]] = counts.get(e["layer"], 0) + 1
        for r, (name, n) in enumerate(sorted(counts.items()), start=1):
            on, z, h = tk.BooleanVar(value=True), tk.StringVar(value="0"), tk.StringVar(value=self.dh.get())
            self.rows[name] = (on, z, h)
            ttk.Checkbutton(self.grid, variable=on).grid(row=r, column=0)
            ttk.Label(self.grid, text=name).grid(row=r, column=1, sticky="w", padx=4)
            ttk.Label(self.grid, text=str(n)).grid(row=r, column=2)
            ttk.Entry(self.grid, textvariable=z, width=7).grid(row=r, column=3, padx=2)
            ttk.Entry(self.grid, textvariable=h, width=7).grid(row=r, column=4, padx=2)
        self.rebuild()

    def rebuild(self):
        if not self.ents: return
        heights = {n: self.num(r[2]) for n, r in self.rows.items()}
        elevs = {n: self.num(r[1]) for n, r in self.rows.items()}
        skip = {n for n, r in self.rows.items() if not r[0].get()}
        self.tris = build(self.ents, heights, elevs, self.num(self.dh, 3000), self.num(self.th, 200),
                          skip, self.num(self.mg, 600), self.num(self.ang, 30))
        self.btn.config(state="normal" if self.tris else "disabled")
        self.status.set(f"{len(self.tris)} triangles. Drag to rotate." if self.tris else "Nothing to build (all layers off?)")
        self.draw()

    def drag(self, e):
        if not self.last: return
        self.rz += (e.x - self.last[0]) * 0.01
        self.rx = max(0.05, min(1.55, self.rx + (e.y - self.last[1]) * 0.01))
        self.last = (e.x, e.y); self.draw()

    def draw(self):
        cv = self.cv; cv.delete("all")
        if not self.tris: return
        W, H = cv.winfo_width(), cv.winfo_height()
        pts = [p for t in self.tris for p in t]
        mn = [min(p[k] for p in pts) for k in range(3)]; mx = [max(p[k] for p in pts) for k in range(3)]
        c = [(mn[k] + mx[k]) / 2 for k in range(3)]
        s = min(W, H) * 0.8 / (max(mx[k] - mn[k] for k in range(3)) or 1)
        cz, sz, cx, sx = math.cos(self.rz), math.sin(self.rz), math.cos(self.rx), math.sin(self.rx)
        def pj(p):
            x, y, z = p[0] - c[0], p[1] - c[1], p[2] - c[2]
            x1, y1 = x * cz - y * sz, x * sz + y * cz
            return W / 2 + x1 * s, H / 2 - (-y1 * sx + z * cx) * s, y1 * cx + z * sx
        step = max(1, len(self.tris) // 12000)
        polys = []
        for t in self.tris[::step]:
            q = [pj(p) for p in t]
            u = [t[1][i] - t[0][i] for i in range(3)]; v = [t[2][i] - t[0][i] for i in range(3)]
            n = (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])
            nl = math.sqrt(sum(a*a for a in n)) or 1
            lit = abs((n[0]*0.3 - n[1]*0.4 + n[2]*0.85) / nl)
            polys.append(((q[0][2] + q[1][2] + q[2][2]) / 3, q, lit))
        polys.sort(key=lambda a: a[0])
        for _, q, lit in polys:
            b = int(110 + lit * 120)
            cv.create_polygon(q[0][0], q[0][1], q[1][0], q[1][1], q[2][0], q[2][1],
                              fill="#%02x%02x%02x" % (int(b*.55), int(b*.95), int(b*.8)), outline="#4a6b60", width=0.5)

    def export(self):
        base = os.path.splitext(self.path)[0]
        out = filedialog.asksaveasfilename(defaultextension=".dae", initialfile=os.path.basename(base) + ".dae",
                                           filetypes=[("COLLADA (SketchUp)", "*.dae")])
        if not out: return
        k = UNITS[self.units.get()]
        write_dae(out, self.tris, k)
        write_obj(os.path.splitext(out)[0] + ".obj", self.tris, k)
        messagebox.showinfo("Exported", "Saved .dae and .obj.\n\nIn SketchUp: File > Import > choose the .dae, then File > Save As to get a .skp.")


if __name__ == "__main__":
    App().mainloop()#!/usr/bin/env python3
"""CAD to 3D for SketchUp: desktop app. Open a DWG/DXF, set layer heights, export .dae/.obj.

Run:  python cad_to_3d_app.py
Needs ONE DWG converter installed (not needed if you open a .dxf):
  - LibreDWG       (command: dwg2dxf)           https://www.gnu.org/software/libredwg/
  - ODA File Converter (command: ODAFileConverter) https://www.opendesign.com/guestfiles/oda_file_converter
No Python packages required.
"""
import math, os, shutil, subprocess, sys, tempfile

UNITS = {"mm": 0.001, "cm": 0.01, "m": 1.0, "in": 0.0254, "ft": 0.3048}
# sensible (default height, wall thickness, max wall thickness) per drawing unit
UNIT_DEFAULTS = {"mm": (3000, 200, 600), "cm": (300, 20, 60), "m": (3, 0.2, 0.6),
                 "in": (118, 8, 24), "ft": (10, 0.67, 2)}


# ---------- step 1: DWG -> DXF ----------
def dwg_to_dxf(dwg, out_dir):
    dxf = os.path.join(out_dir, os.path.splitext(os.path.basename(dwg))[0] + ".dxf")
    tool = shutil.which("dwg2dxf")
    if tool:
        subprocess.run([tool, "-y", "-o", dxf, dwg], check=True)
        return dxf
    tool = shutil.which("ODAFileConverter") or next((p for p in [
        r"C:\Program Files\ODA\ODAFileConverter\ODAFileConverter.exe",
        "/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter"] if os.path.exists(p)), None)
    if tool:
        src = tempfile.mkdtemp()
        shutil.copy(dwg, src)
        # args: input dir, output dir, version, format (DXF = ASCII), recurse, audit
        subprocess.run([tool, src, out_dir, "ACAD2018", "DXF", "0", "1"], check=True)
        if os.path.exists(dxf):
            return dxf
    sys.exit("No DWG converter found. Install LibreDWG (dwg2dxf) or ODA File Converter, "
             "or convert the file to DXF yourself and open the .dxf.")


# ---------- step 2: read DXF ----------
def parse_dxf(path):
    with open(path, "r", errors="ignore") as f:
        lines = [l.strip() for l in f.read().splitlines()]
    ents, cur, in_ent, vtx, prev_sec = [], None, False, False, False
    for i in range(0, len(lines) - 1, 2):
        try:
            c = int(lines[i])
        except ValueError:
            continue
        v = lines[i + 1]
        if c == 2 and prev_sec:
            in_ent, prev_sec = (v == "ENTITIES"), False
            continue
        prev_sec = False
        if c == 0:
            if v == "SECTION": prev_sec, cur = True, None; continue
            if v == "ENDSEC": in_ent, cur = False, None; continue
            if not in_ent: continue
            if v == "VERTEX": vtx = True; continue
            if v == "SEQEND": vtx, cur = False, None; continue
            vtx = False
            cur = {"t": v, "layer": "0", "pts": [], "closed": False, "r": 0.0, "ps": False} \
                if v in ("LINE", "LWPOLYLINE", "POLYLINE", "CIRCLE") else None
            if cur: ents.append(cur)
            continue
        if cur is None: continue
        try: n = float(v)
        except ValueError: n = 0.0
        if c == 8:
            if not vtx: cur["layer"] = v
        elif c == 67: cur["ps"] = bool(int(n))            # paper-space entity
        elif c == 70 and cur["t"] in ("LWPOLYLINE", "POLYLINE"):
            if not vtx: cur["closed"] = bool(int(n) & 1)  # vertex flags must not overwrite the header flag
        elif c == 40 and cur["t"] == "CIRCLE": cur["r"] = n
        elif c in (10, 11):
            if cur["t"] == "POLYLINE" and not vtx: continue
            cur["pts"].append([n, 0.0])
        elif c in (20, 21) and cur["pts"]: cur["pts"][-1][1] = n
    return [e for e in ents if not e["ps"]]


# ---------- step 3: build geometry ----------
def area(p): return sum(p[i][0]*p[(i+1) % len(p)][1] - p[(i+1) % len(p)][0]*p[i][1] for i in range(len(p))) / 2
def cross(a, b, c): return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
def in_tri(p, a, b, c): return cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0

def clean(poly, eps=1e-6):
    """Remove consecutive duplicate points and a repeated closing point."""
    out = []
    for p in poly:
        if not out or abs(p[0]-out[-1][0]) > eps or abs(p[1]-out[-1][1]) > eps:
            out.append(p)
    while len(out) > 1 and abs(out[0][0]-out[-1][0]) <= eps and abs(out[0][1]-out[-1][1]) <= eps:
        out.pop()
    return out

def seg_dist(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    l2 = dx*dx + dy*dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((p[0]-a[0])*dx + (p[1]-a[1])*dy) / l2))
    return math.hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dy)

def inside(p, poly):
    r, n, j = False, len(poly), len(poly) - 1
    for i in range(n):
        if (poly[i][1] > p[1]) != (poly[j][1] > p[1]) and \
           p[0] < (poly[j][0]-poly[i][0]) * (p[1]-poly[i][1]) / (poly[j][1]-poly[i][1]) + poly[i][0]:
            r = not r
        j = i
    return r

def near_poly(p, poly, tol):
    """True if the point is inside the polygon or within tol of its edge."""
    return inside(p, poly) or any(seg_dist(p, poly[i], poly[(i+1) % len(poly)]) <= tol for i in range(len(poly)))

def drop_contained(polys):
    """Drop duplicate polygons and polygons lying entirely inside a bigger one,
    so overlapping copies of the same wall are only built once."""
    if len(polys) > 3000: return polys
    kept, boxes = [], []
    for p in sorted(polys, key=lambda q: -abs(area(q))):
        xs, ys = [q[0] for q in p], [q[1] for q in p]
        bb = (min(xs), min(ys), max(xs), max(ys))
        hit = False
        for k, b in zip(kept, boxes):
            tol = 1e-6 * max(b[2]-b[0], b[3]-b[1], 1e-9)
            if bb[0] >= b[0]-tol and bb[1] >= b[1]-tol and bb[2] <= b[2]+tol and bb[3] <= b[3]+tol \
               and all(near_poly(q, k, tol) for q in p):
                hit = True; break
        if not hit:
            kept.append(p); boxes.append(bb)
    return kept

def ear_clip(p):
    idx, out, guard = list(range(len(p))), [], 0
    while len(idx) > 3 and guard < 10000:
        guard += 1
        n, found = len(idx), False
        for i in range(n):
            a, b, c = idx[i-1], idx[i], idx[(i+1) % n]
            if cross(p[a], p[b], p[c]) <= 0: continue
            if any(in_tri(p[j], p[a], p[b], p[c]) for j in idx if j not in (a, b, c)): continue
            out.append((a, b, c)); idx.pop(i); found = True; break
        if not found: break
    if len(idx) == 3: out.append(tuple(idx))
    return out

def extrude(poly, z0, h, tris):
    p = clean(poly)
    if len(p) < 3: return
    if area(p) < 0: p.reverse()
    z1 = z0 + h
    for a, b, c in ear_clip(p):
        tris.append(((*p[a], z1), (*p[b], z1), (*p[c], z1)))
        tris.append(((*p[c], z0), (*p[b], z0), (*p[a], z0)))
    for i in range(len(p)):
        a, b = p[i], p[(i+1) % len(p)]
        tris.append(((*a, z0), (*b, z0), (*b, z1)))
        tris.append(((*a, z0), (*b, z1), (*a, z1)))

def seg_rect(a, b, t):
    dx, dy = b[0]-a[0], b[1]-a[1]
    l = math.hypot(dx, dy)
    if l < 1e-9: return None
    nx, ny = -dy/l*t/2, dx/l*t/2
    return [[a[0]+nx, a[1]+ny], [b[0]+nx, b[1]+ny], [b[0]-nx, b[1]-ny], [a[0]-nx, a[1]-ny]]

def _norm_seg(a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    l = math.hypot(dx, dy)
    if l < 1e-6: return None
    ux, uy = dx/l, dy/l
    if ux < -1e-9 or (abs(ux) <= 1e-9 and uy < 0):
        a, b, ux, uy = b, a, -ux, -uy
    return [a, b, ux, uy, l]

def wall_pairs(segs, maxgap, mingap=0.0, maxang=30.0):
    """Merge parallel line pairs into wall polygons (gap between mingap and maxgap). Partial overlaps are split and
    the leftover pieces go back into the pool. Returns (polygons, unpaired segments)."""
    work, seen = [], set()
    for a, b in segs:
        key = tuple(sorted([(round(a[0], 3), round(a[1], 3)), (round(b[0], 3), round(b[1], 3))]))
        if key in seen: continue
        seen.add(key)
        s = _norm_seg(a, b)
        if s: work.append(s)

    sin_max = math.sin(math.radians(max(0.0, min(80.0, maxang))))
    polys, rest = [], []
    while work:
        s = work.pop()
        a, _, ux, uy, l = s
        nx, ny = -uy, ux
        best, bd = None, 1e18
        for k, t in enumerate(work):
            if abs(ux*t[3] - uy*t[2]) > max(sin_max, 0.005): continue    # angle between lines too big
            p1 = (t[0][0]-a[0])*ux + (t[0][1]-a[1])*uy
            p2 = (t[1][0]-a[0])*ux + (t[1][1]-a[1])*uy
            if abs(p2 - p1) < 1e-9: continue
            q1 = (t[0][0]-a[0])*nx + (t[0][1]-a[1])*ny
            q2 = (t[1][0]-a[0])*nx + (t[1][1]-a[1])*ny
            lo, hi = max(0.0, min(p1, p2)), min(l, max(p1, p2))
            if hi - lo < 0.3 * min(l, t[4]): continue
            # distance between the two lines at both ends of the overlap
            dl = q1 + (q2 - q1) * (lo - p1) / (p2 - p1)
            dh = q1 + (q2 - q1) * (hi - p1) / (p2 - p1)
            if dl * dh <= 0: continue                                     # lines cross each other
            if min(abs(dl), abs(dh)) < max(1e-6, mingap * 0.999) or max(abs(dl), abs(dh)) > maxgap: continue
            avg = (abs(dl) + abs(dh)) / 2
            if avg >= bd: continue
            best, bd = (k, t, lo, hi, p1, p2), avg
        if not best:
            rest.append((s[0], s[1])); continue

        k, t, lo, hi, p1, p2 = best
        work.pop(k)
        A = [a[0]+ux*lo, a[1]+uy*lo]
        B = [a[0]+ux*hi, a[1]+uy*hi]

        def on_t(x):   # point on t at projection x along s
            f = (x - p1) / (p2 - p1)
            return [t[0][0] + (t[1][0]-t[0][0])*f, t[0][1] + (t[1][1]-t[0][1])*f]
        polys.append([A, B, on_t(hi), on_t(lo)])

        def push(p, q):
            n = _norm_seg(p, q)
            if n and n[4] > 1e-3: work.append(n)
        # remainders of s
        if lo > 1e-6: push(a, A)
        if hi < l - 1e-6: push(B, s[1])
        # remainders of t (point on t at projection x)
        tlo, thi = (p1, p2) if p1 <= p2 else (p2, p1)
        t_start, t_end = (t[0], t[1]) if p1 <= p2 else (t[1], t[0])
        if lo > tlo + 1e-6: push(t_start, on_t(lo))
        if hi < thi - 1e-6: push(on_t(hi), t_end)
    return polys, rest


def build(ents, heights, elevs, default_h, mingap, skip, maxgap=600, maxang=30.0):
    # Group by (height, base Z), not by layer, so the two faces of a wall pair up
    # even when they are drawn on different layers that share the same height.
    solids, segs = {}, {}
    for e in ents:
        if e["layer"] in skip: continue
        h = heights.get(e["layer"], default_h)
        z = elevs.get(e["layer"], 0.0)
        if h <= 0: continue
        key = (h, z)
        if e["t"] == "CIRCLE" and e["pts"] and e["r"] > 0:
            cx, cy = e["pts"][0]
            solids.setdefault(key, []).append(
                [[cx + e["r"]*math.cos(k/32*2*math.pi), cy + e["r"]*math.sin(k/32*2*math.pi)] for k in range(32)])
        elif len(e["pts"]) >= 3 and e["closed"]:
            p = clean(e["pts"])
            if len(p) >= 3: solids.setdefault(key, []).append(p)
        else:
            segs.setdefault(key, []).extend(zip(e["pts"], e["pts"][1:]))

    tris = []
    for key in set(solids) | set(segs):
        h, z = key
        polys = list(solids.get(key, []))
        walls, _ = wall_pairs(segs.get(key, []), maxgap, mingap, maxang)   # single lines are NOT walls
        polys += walls
        for p in drop_contained(polys):
            extrude(p, z, h, tris)
    return tris


# ---------- step 4: write files ----------
def write_obj(path, tris, k):
    with open(path, "w") as f:
        f.write("# meters, Z up\n")
        for t in tris:
            for p in t: f.write("v %.5f %.5f %.5f\n" % (p[0]*k, p[1]*k, p[2]*k))
        for i in range(1, len(tris)*3, 3): f.write("f %d %d %d\n" % (i, i+1, i+2))

def write_dae(path, tris, k):
    flat = [c*k for t in tris for p in t for c in p]
    n = len(flat)//3
    with open(path, "w") as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n'
                '<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">\n'
                '<asset><created>2026-01-01T00:00:00Z</created><modified>2026-01-01T00:00:00Z</modified>'
                '<unit name="meter" meter="1"/><up_axis>Z_UP</up_axis></asset>\n'
                '<library_geometries><geometry id="g" name="CAD_Model"><mesh><source id="pos">'
                f'<float_array id="pa" count="{len(flat)}">' + " ".join("%.5f" % v for v in flat) + '</float_array>'
                f'<technique_common><accessor source="#pa" count="{n}" stride="3"><param name="X" type="float"/>'
                '<param name="Y" type="float"/><param name="Z" type="float"/></accessor></technique_common></source>'
                '<vertices id="v"><input semantic="POSITION" source="#pos"/></vertices>'
                f'<triangles count="{n//3}"><input semantic="VERTEX" source="#v" offset="0"/><p>'
                + " ".join(map(str, range(n)))
                + '</p></triangles></mesh></geometry></library_geometries>\n'
                '<library_visual_scenes><visual_scene id="s"><node id="n" name="CAD_Model">'
                '<instance_geometry url="#g"/></node></visual_scene></library_visual_scenes>\n'
                '<scene><instance_visual_scene url="#s"/></scene></COLLADA>')


import tkinter as tk
from tkinter import ttk, filedialog, messagebox


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CAD to 3D for SketchUp")
        self.geometry("1320x640")
        self.ents, self.rows, self.tris = [], {}, []
        self.rz, self.rx, self.last = 0.8, 0.9, None
        self.path = None

        top = ttk.Frame(self); top.pack(fill="x", padx=10, pady=8)
        ttk.Button(top, text="Open DWG / DXF...", command=self.open).pack(side="left")
        self.units = tk.StringVar(value="mm")
        self.dh = tk.StringVar(value="3000")
        self.th = tk.StringVar(value="200")
        self.mg = tk.StringVar(value="600")
        self.ang = tk.StringVar(value="30")
        for text, var, w in (("Units", self.units, 5), ("Default height", self.dh, 8),
                             ("Min wall thickness", self.th, 8), ("Max wall thickness", self.mg, 8), ("Max angle (deg)", self.ang, 5)):
            ttk.Label(top, text="   " + text).pack(side="left")
            if text == "Units":
                cb = ttk.Combobox(top, textvariable=var, values=list(UNITS), width=w, state="readonly")
                cb.pack(side="left")
                cb.bind("<<ComboboxSelected>>", self.units_changed)
            else:
                ttk.Entry(top, textvariable=var, width=w).pack(side="left")

        mid = ttk.Frame(self); mid.pack(fill="both", expand=True, padx=10)
        left = ttk.LabelFrame(mid, text="Layers"); left.pack(side="left", fill="y")
        self.grid = ttk.Frame(left); self.grid.pack(padx=8, pady=6, anchor="n")
        for c, t in enumerate(("Build", "Layer", "Shapes", "Base Z", "Height")):
            ttk.Label(self.grid, text=t, font=("", 9, "bold")).grid(row=0, column=c, padx=4, sticky="w")
        ttk.Button(left, text="Update preview", command=self.rebuild).pack(pady=(0, 8))

        self.cv = tk.Canvas(mid, bg="#f4f4f2", highlightthickness=1, highlightbackground="#bbb")
        self.cv.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self.cv.bind("<Button-1>", lambda e: setattr(self, "last", (e.x, e.y)))
        self.cv.bind("<B1-Motion>", self.drag)
        self.cv.bind("<Configure>", lambda e: self.draw())

        bot = ttk.Frame(self); bot.pack(fill="x", padx=10, pady=8)
        self.btn = ttk.Button(bot, text="Export for SketchUp (.dae + .obj)...", command=self.export, state="disabled")
        self.btn.pack(side="left")
        self.status = tk.StringVar(value="Open a .dwg or .dxf file to begin. Drag the preview to rotate.")
        ttk.Label(bot, textvariable=self.status).pack(side="left", padx=12)

    def num(self, v, d=0.0):
        try: return float(v.get())
        except ValueError: return d

    def units_changed(self, _=None):
        """Reset height / thickness defaults so they make sense for the chosen drawing units."""
        h, t, m = UNIT_DEFAULTS[self.units.get()]
        self.dh.set(str(h)); self.th.set(str(t)); self.mg.set(str(m))
        for on, z, hv in self.rows.values():
            hv.set(str(h))
        self.rebuild()

    def open(self):
        p = filedialog.askopenfilename(filetypes=[("CAD drawings", "*.dwg *.dxf"), ("All files", "*.*")])
        if not p: return
        self.status.set("Reading..."); self.update_idletasks()
        try:
            dxf = p
            if p.lower().endswith(".dwg"):
                dxf = dwg_to_dxf(p, tempfile.mkdtemp())
            self.ents = parse_dxf(dxf)
        except SystemExit as e:
            messagebox.showerror("DWG converter needed", str(e)); self.status.set("Not loaded."); return
        except Exception as e:
            messagebox.showerror("Could not read file", str(e)); self.status.set("Not loaded."); return
        if not self.ents:
            messagebox.showwarning("Nothing found", "No lines, polylines or circles found. For DXF files, use ASCII DXF.")
            self.status.set("Nothing found."); return
        self.path = p
        for w in self.grid.winfo_children():
            if int(w.grid_info()["row"]) > 0: w.destroy()
        self.rows, counts = {}, {}
        for e in self.ents: counts[e["layer"]] = counts.get(e["layer"], 0) + 1
        for r, (name, n) in enumerate(sorted(counts.items()), start=1):
            on, z, h = tk.BooleanVar(value=True), tk.StringVar(value="0"), tk.StringVar(value=self.dh.get())
            self.rows[name] = (on, z, h)
            ttk.Checkbutton(self.grid, variable=on).grid(row=r, column=0)
            ttk.Label(self.grid, text=name).grid(row=r, column=1, sticky="w", padx=4)
            ttk.Label(self.grid, text=str(n)).grid(row=r, column=2)
            ttk.Entry(self.grid, textvariable=z, width=7).grid(row=r, column=3, padx=2)
            ttk.Entry(self.grid, textvariable=h, width=7).grid(row=r, column=4, padx=2)
        self.rebuild()

    def rebuild(self):
        if not self.ents: return
        heights = {n: self.num(r[2]) for n, r in self.rows.items()}
        elevs = {n: self.num(r[1]) for n, r in self.rows.items()}
        skip = {n for n, r in self.rows.items() if not r[0].get()}
        self.tris = build(self.ents, heights, elevs, self.num(self.dh, 3000), self.num(self.th, 200),
                          skip, self.num(self.mg, 600), self.num(self.ang, 30))
        self.btn.config(state="normal" if self.tris else "disabled")
        self.status.set(f"{len(self.tris)} triangles. Drag to rotate." if self.tris else "Nothing to build (all layers off?)")
        self.draw()

    def drag(self, e):
        if not self.last: return
        self.rz += (e.x - self.last[0]) * 0.01
        self.rx = max(0.05, min(1.55, self.rx + (e.y - self.last[1]) * 0.01))
        self.last = (e.x, e.y); self.draw()

    def draw(self):
        cv = self.cv; cv.delete("all")
        if not self.tris: return
        W, H = cv.winfo_width(), cv.winfo_height()
        pts = [p for t in self.tris for p in t]
        mn = [min(p[k] for p in pts) for k in range(3)]; mx = [max(p[k] for p in pts) for k in range(3)]
        c = [(mn[k] + mx[k]) / 2 for k in range(3)]
        s = min(W, H) * 0.8 / (max(mx[k] - mn[k] for k in range(3)) or 1)
        cz, sz, cx, sx = math.cos(self.rz), math.sin(self.rz), math.cos(self.rx), math.sin(self.rx)
        def pj(p):
            x, y, z = p[0] - c[0], p[1] - c[1], p[2] - c[2]
            x1, y1 = x * cz - y * sz, x * sz + y * cz
            return W / 2 + x1 * s, H / 2 - (-y1 * sx + z * cx) * s, y1 * cx + z * sx
        step = max(1, len(self.tris) // 12000)
        polys = []
        for t in self.tris[::step]:
            q = [pj(p) for p in t]
            u = [t[1][i] - t[0][i] for i in range(3)]; v = [t[2][i] - t[0][i] for i in range(3)]
            n = (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])
            nl = math.sqrt(sum(a*a for a in n)) or 1
            lit = abs((n[0]*0.3 - n[1]*0.4 + n[2]*0.85) / nl)
            polys.append(((q[0][2] + q[1][2] + q[2][2]) / 3, q, lit))
        polys.sort(key=lambda a: a[0])
        for _, q, lit in polys:
            b = int(110 + lit * 120)
            cv.create_polygon(q[0][0], q[0][1], q[1][0], q[1][1], q[2][0], q[2][1],
                              fill="#%02x%02x%02x" % (int(b*.55), int(b*.95), int(b*.8)), outline="#4a6b60", width=0.5)

    def export(self):
        base = os.path.splitext(self.path)[0]
        out = filedialog.asksaveasfilename(defaultextension=".dae", initialfile=os.path.basename(base) + ".dae",
                                           filetypes=[("COLLADA (SketchUp)", "*.dae")])
        if not out: return
        k = UNITS[self.units.get()]
        write_dae(out, self.tris, k)
        write_obj(os.path.splitext(out)[0] + ".obj", self.tris, k)
        messagebox.showinfo("Exported", "Saved .dae and .obj.\n\nIn SketchUp: File > Import > choose the .dae, then File > Save As to get a .skp.")


if __name__ == "__main__":
    App().mainloop()#!/usr/bin/env python3
"""CAD to 3D for SketchUp: desktop app. Open a DWG/DXF, set layer heights, export .dae/.obj.

Run:  python cad_to_3d_app.py
Needs ONE DWG converter installed (not needed if you open a .dxf):
  - LibreDWG       (command: dwg2dxf)           https://www.gnu.org/software/libredwg/
  - ODA File Converter (command: ODAFileConverter) https://www.opendesign.com/guestfiles/oda_file_converter
No Python packages required.
"""
import math, os, shutil, subprocess, sys, tempfile

UNITS = {"mm": 0.001, "cm": 0.01, "m": 1.0, "in": 0.0254, "ft": 0.3048}
# sensible (default height, wall thickness, max wall thickness) per drawing unit
UNIT_DEFAULTS = {"mm": (3000, 200, 600), "cm": (300, 20, 60), "m": (3, 0.2, 0.6),
                 "in": (118, 8, 24), "ft": (10, 0.67, 2)}


# ---------- step 1: DWG -> DXF ----------
def dwg_to_dxf(dwg, out_dir):
    dxf = os.path.join(out_dir, os.path.splitext(os.path.basename(dwg))[0] + ".dxf")
    tool = shutil.which("dwg2dxf")
    if tool:
        subprocess.run([tool, "-y", "-o", dxf, dwg], check=True)
        return dxf
    tool = shutil.which("ODAFileConverter") or next((p for p in [
        r"C:\Program Files\ODA\ODAFileConverter\ODAFileConverter.exe",
        "/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter"] if os.path.exists(p)), None)
    if tool:
        src = tempfile.mkdtemp()
        shutil.copy(dwg, src)
        # args: input dir, output dir, version, format (DXF = ASCII), recurse, audit
        subprocess.run([tool, src, out_dir, "ACAD2018", "DXF", "0", "1"], check=True)
        if os.path.exists(dxf):
            return dxf
    sys.exit("No DWG converter found. Install LibreDWG (dwg2dxf) or ODA File Converter, "
             "or convert the file to DXF yourself and open the .dxf.")


# ---------- step 2: read DXF ----------
def parse_dxf(path):
    with open(path, "r", errors="ignore") as f:
        lines = [l.strip() for l in f.read().splitlines()]
    ents, cur, in_ent, vtx, prev_sec = [], None, False, False, False
    for i in range(0, len(lines) - 1, 2):
        try:
            c = int(lines[i])
        except ValueError:
            continue
        v = lines[i + 1]
        if c == 2 and prev_sec:
            in_ent, prev_sec = (v == "ENTITIES"), False
            continue
        prev_sec = False
        if c == 0:
            if v == "SECTION": prev_sec, cur = True, None; continue
            if v == "ENDSEC": in_ent, cur = False, None; continue
            if not in_ent: continue
            if v == "VERTEX": vtx = True; continue
            if v == "SEQEND": vtx, cur = False, None; continue
            vtx = False
            cur = {"t": v, "layer": "0", "pts": [], "closed": False, "r": 0.0, "ps": False} \
                if v in ("LINE", "LWPOLYLINE", "POLYLINE", "CIRCLE") else None
            if cur: ents.append(cur)
            continue
        if cur is None: continue
        try: n = float(v)
        except ValueError: n = 0.0
        if c == 8:
            if not vtx: cur["layer"] = v
        elif c == 67: cur["ps"] = bool(int(n))            # paper-space entity
        elif c == 70 and cur["t"] in ("LWPOLYLINE", "POLYLINE"):
            if not vtx: cur["closed"] = bool(int(n) & 1)  # vertex flags must not overwrite the header flag
        elif c == 40 and cur["t"] == "CIRCLE": cur["r"] = n
        elif c in (10, 11):
            if cur["t"] == "POLYLINE" and not vtx: continue
            cur["pts"].append([n, 0.0])
        elif c in (20, 21) and cur["pts"]: cur["pts"][-1][1] = n
    return [e for e in ents if not e["ps"]]


# ---------- step 3: build geometry ----------
def area(p): return sum(p[i][0]*p[(i+1) % len(p)][1] - p[(i+1) % len(p)][0]*p[i][1] for i in range(len(p))) / 2
def cross(a, b, c): return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
def in_tri(p, a, b, c): return cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0

def clean(poly, eps=1e-6):
    """Remove consecutive duplicate points and a repeated closing point."""
    out = []
    for p in poly:
        if not out or abs(p[0]-out[-1][0]) > eps or abs(p[1]-out[-1][1]) > eps:
            out.append(p)
    while len(out) > 1 and abs(out[0][0]-out[-1][0]) <= eps and abs(out[0][1]-out[-1][1]) <= eps:
        out.pop()
    return out

def seg_dist(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    l2 = dx*dx + dy*dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((p[0]-a[0])*dx + (p[1]-a[1])*dy) / l2))
    return math.hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dy)

def inside(p, poly):
    r, n, j = False, len(poly), len(poly) - 1
    for i in range(n):
        if (poly[i][1] > p[1]) != (poly[j][1] > p[1]) and \
           p[0] < (poly[j][0]-poly[i][0]) * (p[1]-poly[i][1]) / (poly[j][1]-poly[i][1]) + poly[i][0]:
            r = not r
        j = i
    return r

def near_poly(p, poly, tol):
    """True if the point is inside the polygon or within tol of its edge."""
    return inside(p, poly) or any(seg_dist(p, poly[i], poly[(i+1) % len(poly)]) <= tol for i in range(len(poly)))

def drop_contained(polys):
    """Drop duplicate polygons and polygons lying entirely inside a bigger one,
    so overlapping copies of the same wall are only built once."""
    if len(polys) > 3000: return polys
    kept, boxes = [], []
    for p in sorted(polys, key=lambda q: -abs(area(q))):
        xs, ys = [q[0] for q in p], [q[1] for q in p]
        bb = (min(xs), min(ys), max(xs), max(ys))
        hit = False
        for k, b in zip(kept, boxes):
            tol = 1e-6 * max(b[2]-b[0], b[3]-b[1], 1e-9)
            if bb[0] >= b[0]-tol and bb[1] >= b[1]-tol and bb[2] <= b[2]+tol and bb[3] <= b[3]+tol \
               and all(near_poly(q, k, tol) for q in p):
                hit = True; break
        if not hit:
            kept.append(p); boxes.append(bb)
    return kept

def ear_clip(p):
    idx, out, guard = list(range(len(p))), [], 0
    while len(idx) > 3 and guard < 10000:
        guard += 1
        n, found = len(idx), False
        for i in range(n):
            a, b, c = idx[i-1], idx[i], idx[(i+1) % n]
            if cross(p[a], p[b], p[c]) <= 0: continue
            if any(in_tri(p[j], p[a], p[b], p[c]) for j in idx if j not in (a, b, c)): continue
            out.append((a, b, c)); idx.pop(i); found = True; break
        if not found: break
    if len(idx) == 3: out.append(tuple(idx))
    return out

def extrude(poly, z0, h, tris):
    p = clean(poly)
    if len(p) < 3: return
    if area(p) < 0: p.reverse()
    z1 = z0 + h
    for a, b, c in ear_clip(p):
        tris.append(((*p[a], z1), (*p[b], z1), (*p[c], z1)))
        tris.append(((*p[c], z0), (*p[b], z0), (*p[a], z0)))
    for i in range(len(p)):
        a, b = p[i], p[(i+1) % len(p)]
        tris.append(((*a, z0), (*b, z0), (*b, z1)))
        tris.append(((*a, z0), (*b, z1), (*a, z1)))

def seg_rect(a, b, t):
    dx, dy = b[0]-a[0], b[1]-a[1]
    l = math.hypot(dx, dy)
    if l < 1e-9: return None
    nx, ny = -dy/l*t/2, dx/l*t/2
    return [[a[0]+nx, a[1]+ny], [b[0]+nx, b[1]+ny], [b[0]-nx, b[1]-ny], [a[0]-nx, a[1]-ny]]

def _norm_seg(a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    l = math.hypot(dx, dy)
    if l < 1e-6: return None
    ux, uy = dx/l, dy/l
    if ux < -1e-9 or (abs(ux) <= 1e-9 and uy < 0):
        a, b, ux, uy = b, a, -ux, -uy
    return [a, b, ux, uy, l]

def wall_pairs(segs, maxgap, mingap=0.0, maxang=30.0):
    """Merge parallel line pairs into wall polygons (gap between mingap and maxgap). Partial overlaps are split and
    the leftover pieces go back into the pool. Returns (polygons, unpaired segments)."""
    work, seen = [], set()
    for a, b in segs:
        key = tuple(sorted([(round(a[0], 3), round(a[1], 3)), (round(b[0], 3), round(b[1], 3))]))
        if key in seen: continue
        seen.add(key)
        s = _norm_seg(a, b)
        if s: work.append(s)

    sin_max = math.sin(math.radians(max(0.0, min(80.0, maxang))))
    polys, rest = [], []
    while work:
        s = work.pop()
        a, _, ux, uy, l = s
        nx, ny = -uy, ux
        best, bd = None, 1e18
        for k, t in enumerate(work):
            if abs(ux*t[3] - uy*t[2]) > max(sin_max, 0.005): continue    # angle between lines too big
            p1 = (t[0][0]-a[0])*ux + (t[0][1]-a[1])*uy
            p2 = (t[1][0]-a[0])*ux + (t[1][1]-a[1])*uy
            if abs(p2 - p1) < 1e-9: continue
            q1 = (t[0][0]-a[0])*nx + (t[0][1]-a[1])*ny
            q2 = (t[1][0]-a[0])*nx + (t[1][1]-a[1])*ny
            lo, hi = max(0.0, min(p1, p2)), min(l, max(p1, p2))
            if hi - lo < 0.3 * min(l, t[4]): continue
            # distance between the two lines at both ends of the overlap
            dl = q1 + (q2 - q1) * (lo - p1) / (p2 - p1)
            dh = q1 + (q2 - q1) * (hi - p1) / (p2 - p1)
            if dl * dh <= 0: continue                                     # lines cross each other
            if min(abs(dl), abs(dh)) < max(1e-6, mingap * 0.999) or max(abs(dl), abs(dh)) > maxgap: continue
            avg = (abs(dl) + abs(dh)) / 2
            if avg >= bd: continue
            best, bd = (k, t, lo, hi, p1, p2), avg
        if not best:
            rest.append((s[0], s[1])); continue

        k, t, lo, hi, p1, p2 = best
        work.pop(k)
        A = [a[0]+ux*lo, a[1]+uy*lo]
        B = [a[0]+ux*hi, a[1]+uy*hi]

        def on_t(x):   # point on t at projection x along s
            f = (x - p1) / (p2 - p1)
            return [t[0][0] + (t[1][0]-t[0][0])*f, t[0][1] + (t[1][1]-t[0][1])*f]
        polys.append([A, B, on_t(hi), on_t(lo)])

        def push(p, q):
            n = _norm_seg(p, q)
            if n and n[4] > 1e-3: work.append(n)
        # remainders of s
        if lo > 1e-6: push(a, A)
        if hi < l - 1e-6: push(B, s[1])
        # remainders of t (point on t at projection x)
        tlo, thi = (p1, p2) if p1 <= p2 else (p2, p1)
        t_start, t_end = (t[0], t[1]) if p1 <= p2 else (t[1], t[0])
        if lo > tlo + 1e-6: push(t_start, on_t(lo))
        if hi < thi - 1e-6: push(on_t(hi), t_end)
    return polys, rest


def build(ents, heights, elevs, default_h, mingap, skip, maxgap=600, maxang=30.0):
    # Group by (height, base Z), not by layer, so the two faces of a wall pair up
    # even when they are drawn on different layers that share the same height.
    solids, segs = {}, {}
    for e in ents:
        if e["layer"] in skip: continue
        h = heights.get(e["layer"], default_h)
        z = elevs.get(e["layer"], 0.0)
        if h <= 0: continue
        key = (h, z)
        if e["t"] == "CIRCLE" and e["pts"] and e["r"] > 0:
            cx, cy = e["pts"][0]
            solids.setdefault(key, []).append(
                [[cx + e["r"]*math.cos(k/32*2*math.pi), cy + e["r"]*math.sin(k/32*2*math.pi)] for k in range(32)])
        elif len(e["pts"]) >= 3 and e["closed"]:
            p = clean(e["pts"])
            if len(p) >= 3: solids.setdefault(key, []).append(p)
        else:
            segs.setdefault(key, []).extend(zip(e["pts"], e["pts"][1:]))

    tris = []
    for key in set(solids) | set(segs):
        h, z = key
        polys = list(solids.get(key, []))
        walls, _ = wall_pairs(segs.get(key, []), maxgap, mingap, maxang)   # single lines are NOT walls
        polys += walls
        for p in drop_contained(polys):
            extrude(p, z, h, tris)
    return tris


# ---------- step 4: write files ----------
def write_obj(path, tris, k):
    with open(path, "w") as f:
        f.write("# meters, Z up\n")
        for t in tris:
            for p in t: f.write("v %.5f %.5f %.5f\n" % (p[0]*k, p[1]*k, p[2]*k))
        for i in range(1, len(tris)*3, 3): f.write("f %d %d %d\n" % (i, i+1, i+2))

def write_dae(path, tris, k):
    flat = [c*k for t in tris for p in t for c in p]
    n = len(flat)//3
    with open(path, "w") as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n'
                '<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">\n'
                '<asset><created>2026-01-01T00:00:00Z</created><modified>2026-01-01T00:00:00Z</modified>'
                '<unit name="meter" meter="1"/><up_axis>Z_UP</up_axis></asset>\n'
                '<library_geometries><geometry id="g" name="CAD_Model"><mesh><source id="pos">'
                f'<float_array id="pa" count="{len(flat)}">' + " ".join("%.5f" % v for v in flat) + '</float_array>'
                f'<technique_common><accessor source="#pa" count="{n}" stride="3"><param name="X" type="float"/>'
                '<param name="Y" type="float"/><param name="Z" type="float"/></accessor></technique_common></source>'
                '<vertices id="v"><input semantic="POSITION" source="#pos"/></vertices>'
                f'<triangles count="{n//3}"><input semantic="VERTEX" source="#v" offset="0"/><p>'
                + " ".join(map(str, range(n)))
                + '</p></triangles></mesh></geometry></library_geometries>\n'
                '<library_visual_scenes><visual_scene id="s"><node id="n" name="CAD_Model">'
                '<instance_geometry url="#g"/></node></visual_scene></library_visual_scenes>\n'
                '<scene><instance_visual_scene url="#s"/></scene></COLLADA>')


import tkinter as tk
from tkinter import ttk, filedialog, messagebox


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CAD to 3D for SketchUp")
        self.geometry("1320x640")
        self.ents, self.rows, self.tris = [], {}, []
        self.rz, self.rx, self.last = 0.8, 0.9, None
        self.path = None

        top = ttk.Frame(self); top.pack(fill="x", padx=10, pady=8)
        ttk.Button(top, text="Open DWG / DXF...", command=self.open).pack(side="left")
        self.units = tk.StringVar(value="mm")
        self.dh = tk.StringVar(value="3000")
        self.th = tk.StringVar(value="200")
        self.mg = tk.StringVar(value="600")
        self.ang = tk.StringVar(value="30")
        for text, var, w in (("Units", self.units, 5), ("Default height", self.dh, 8),
                             ("Min wall thickness", self.th, 8), ("Max wall thickness", self.mg, 8), ("Max angle (deg)", self.ang, 5)):
            ttk.Label(top, text="   " + text).pack(side="left")
            if text == "Units":
                cb = ttk.Combobox(top, textvariable=var, values=list(UNITS), width=w, state="readonly")
                cb.pack(side="left")
                cb.bind("<<ComboboxSelected>>", self.units_changed)
            else:
                ttk.Entry(top, textvariable=var, width=w).pack(side="left")

        mid = ttk.Frame(self); mid.pack(fill="both", expand=True, padx=10)
        left = ttk.LabelFrame(mid, text="Layers"); left.pack(side="left", fill="y")
        self.grid = ttk.Frame(left); self.grid.pack(padx=8, pady=6, anchor="n")
        for c, t in enumerate(("Build", "Layer", "Shapes", "Base Z", "Height")):
            ttk.Label(self.grid, text=t, font=("", 9, "bold")).grid(row=0, column=c, padx=4, sticky="w")
        ttk.Button(left, text="Update preview", command=self.rebuild).pack(pady=(0, 8))

        self.cv = tk.Canvas(mid, bg="#f4f4f2", highlightthickness=1, highlightbackground="#bbb")
        self.cv.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self.cv.bind("<Button-1>", lambda e: setattr(self, "last", (e.x, e.y)))
        self.cv.bind("<B1-Motion>", self.drag)
        self.cv.bind("<Configure>", lambda e: self.draw())

        bot = ttk.Frame(self); bot.pack(fill="x", padx=10, pady=8)
        self.btn = ttk.Button(bot, text="Export for SketchUp (.dae + .obj)...", command=self.export, state="disabled")
        self.btn.pack(side="left")
        self.status = tk.StringVar(value="Open a .dwg or .dxf file to begin. Drag the preview to rotate.")
        ttk.Label(bot, textvariable=self.status).pack(side="left", padx=12)

    def num(self, v, d=0.0):
        try: return float(v.get())
        except ValueError: return d

    def units_changed(self, _=None):
        """Reset height / thickness defaults so they make sense for the chosen drawing units."""
        h, t, m = UNIT_DEFAULTS[self.units.get()]
        self.dh.set(str(h)); self.th.set(str(t)); self.mg.set(str(m))
        for on, z, hv in self.rows.values():
            hv.set(str(h))
        self.rebuild()

    def open(self):
        p = filedialog.askopenfilename(filetypes=[("CAD drawings", "*.dwg *.dxf"), ("All files", "*.*")])
        if not p: return
        self.status.set("Reading..."); self.update_idletasks()
        try:
            dxf = p
            if p.lower().endswith(".dwg"):
                dxf = dwg_to_dxf(p, tempfile.mkdtemp())
            self.ents = parse_dxf(dxf)
        except SystemExit as e:
            messagebox.showerror("DWG converter needed", str(e)); self.status.set("Not loaded."); return
        except Exception as e:
            messagebox.showerror("Could not read file", str(e)); self.status.set("Not loaded."); return
        if not self.ents:
            messagebox.showwarning("Nothing found", "No lines, polylines or circles found. For DXF files, use ASCII DXF.")
            self.status.set("Nothing found."); return
        self.path = p
        for w in self.grid.winfo_children():
            if int(w.grid_info()["row"]) > 0: w.destroy()
        self.rows, counts = {}, {}
        for e in self.ents: counts[e["layer"]] = counts.get(e["layer"], 0) + 1
        for r, (name, n) in enumerate(sorted(counts.items()), start=1):
            on, z, h = tk.BooleanVar(value=True), tk.StringVar(value="0"), tk.StringVar(value=self.dh.get())
            self.rows[name] = (on, z, h)
            ttk.Checkbutton(self.grid, variable=on).grid(row=r, column=0)
            ttk.Label(self.grid, text=name).grid(row=r, column=1, sticky="w", padx=4)
            ttk.Label(self.grid, text=str(n)).grid(row=r, column=2)
            ttk.Entry(self.grid, textvariable=z, width=7).grid(row=r, column=3, padx=2)
            ttk.Entry(self.grid, textvariable=h, width=7).grid(row=r, column=4, padx=2)
        self.rebuild()

    def rebuild(self):
        if not self.ents: return
        heights = {n: self.num(r[2]) for n, r in self.rows.items()}
        elevs = {n: self.num(r[1]) for n, r in self.rows.items()}
        skip = {n for n, r in self.rows.items() if not r[0].get()}
        self.tris = build(self.ents, heights, elevs, self.num(self.dh, 3000), self.num(self.th, 200),
                          skip, self.num(self.mg, 600), self.num(self.ang, 30))
        self.btn.config(state="normal" if self.tris else "disabled")
        self.status.set(f"{len(self.tris)} triangles. Drag to rotate." if self.tris else "Nothing to build (all layers off?)")
        self.draw()

    def drag(self, e):
        if not self.last: return
        self.rz += (e.x - self.last[0]) * 0.01
        self.rx = max(0.05, min(1.55, self.rx + (e.y - self.last[1]) * 0.01))
        self.last = (e.x, e.y); self.draw()

    def draw(self):
        cv = self.cv; cv.delete("all")
        if not self.tris: return
        W, H = cv.winfo_width(), cv.winfo_height()
        pts = [p for t in self.tris for p in t]
        mn = [min(p[k] for p in pts) for k in range(3)]; mx = [max(p[k] for p in pts) for k in range(3)]
        c = [(mn[k] + mx[k]) / 2 for k in range(3)]
        s = min(W, H) * 0.8 / (max(mx[k] - mn[k] for k in range(3)) or 1)
        cz, sz, cx, sx = math.cos(self.rz), math.sin(self.rz), math.cos(self.rx), math.sin(self.rx)
        def pj(p):
            x, y, z = p[0] - c[0], p[1] - c[1], p[2] - c[2]
            x1, y1 = x * cz - y * sz, x * sz + y * cz
            return W / 2 + x1 * s, H / 2 - (-y1 * sx + z * cx) * s, y1 * cx + z * sx
        step = max(1, len(self.tris) // 12000)
        polys = []
        for t in self.tris[::step]:
            q = [pj(p) for p in t]
            u = [t[1][i] - t[0][i] for i in range(3)]; v = [t[2][i] - t[0][i] for i in range(3)]
            n = (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])
            nl = math.sqrt(sum(a*a for a in n)) or 1
            lit = abs((n[0]*0.3 - n[1]*0.4 + n[2]*0.85) / nl)
            polys.append(((q[0][2] + q[1][2] + q[2][2]) / 3, q, lit))
        polys.sort(key=lambda a: a[0])
        for _, q, lit in polys:
            b = int(110 + lit * 120)
            cv.create_polygon(q[0][0], q[0][1], q[1][0], q[1][1], q[2][0], q[2][1],
                              fill="#%02x%02x%02x" % (int(b*.55), int(b*.95), int(b*.8)), outline="#4a6b60", width=0.5)

    def export(self):
        base = os.path.splitext(self.path)[0]
        out = filedialog.asksaveasfilename(defaultextension=".dae", initialfile=os.path.basename(base) + ".dae",
                                           filetypes=[("COLLADA (SketchUp)", "*.dae")])
        if not out: return
        k = UNITS[self.units.get()]
        write_dae(out, self.tris, k)
        write_obj(os.path.splitext(out)[0] + ".obj", self.tris, k)
        messagebox.showinfo("Exported", "Saved .dae and .obj.\n\nIn SketchUp: File > Import > choose the .dae, then File > Save As to get a .skp.")


if __name__ == "__main__":
    App().mainloop()
