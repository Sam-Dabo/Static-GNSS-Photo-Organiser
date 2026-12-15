#!/usr/bin/env python3
"""
sort_photos_by_pm.py

Sorts a folder of geotagged photos into one sub-folder per Permanent Mark (PM),
using the photos' GPS EXIF data and a control-point CSV, and builds a web map.

  * PMs are found in the CSV as any cell that looks like  PM<string>  (e.g. PM12345)
  * Coordinates in the CSV can be lat/lon (decimal degrees) OR MGA Easting/Northing.
    Detection is by value range, so headers/column order don't matter.
  * Each photo is assigned to the NEAREST PM within --radius metres (default 30).
  * Photos are COPIED (originals untouched) unless you pass --move.

Output folder (default: <photos>/../sorted):
    PM12345/2026-11-24/START/   photos taken before midday (set up)
    PM12345/2026-11-24/END/     photos taken after midday (pack down)
    _unmatched/         GPS photos not within the radius of any PM
    _no_gps/            photos with no GPS data
    _thumbs/            small thumbnails used by the map
    survey_map.html     open in any browser (needs internet for the map tiles)
    photo_assignments.csv

Usage:
    python PM_Sorting_GPS.py                 -> pop-up asks for photo folder, CSV and radius
    python PM_Sorting_GPS.py PHOTOS_DIR CONTROL.csv --radius 25 --zone 55   (no pop-up)

Requires only Pillow (pillow-heif optional, for iPhone .HEIC photos).
"""

import argparse
import csv
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from PIL import Image, ImageOps

try:  # optional: lets Pillow read .HEIC
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:
    pass

# Pre-filled in the pop-up only if they exist on this computer (blank on anyone else's)
_P = "/Users/sam/Desktop/bennetandbennet/GPS/photos"
_C = "/Users/sam/Desktop/bennetandbennet/GPS/prelim adjustment.csv"
DEFAULT_PHOTOS = _P if Path(_P).is_dir() else ""
DEFAULT_CSV = _C if Path(_C).is_file() else ""
IMG_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".heif"}
PM_RE = re.compile(r"^PM[\s_\-]*[\w.\-]+$", re.I)


# ----------------------------------------------------------------- geometry
def haversine(lat1, lon1, lat2, lon2):
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


def utm_to_latlon(easting, northing, zone, south=True):
    """Inverse transverse Mercator (GRS80/WGS84, Krueger series). MGA == UTM.
    GDA94/GDA2020 vs WGS84 differ by ~1-2 m: irrelevant at a 30 m tolerance."""
    a, f, k0 = 6378137.0, 1 / 298.257222101, 0.9996
    n = f / (2 - f)
    A = a / (1 + n) * (1 + n**2 / 4 + n**4 / 64)
    beta = [n / 2 - 2 * n**2 / 3 + 37 * n**3 / 96 - n**4 / 360,
            n**2 / 48 + n**3 / 15 - 437 * n**4 / 1440,
            17 * n**3 / 480 - 37 * n**4 / 840,
            4397 * n**4 / 161280]
    delta = [2 * n - 2 * n**2 / 3 - 2 * n**3 + 116 * n**4 / 45,
             7 * n**2 / 3 - 8 * n**3 / 5 - 227 * n**4 / 45,
             56 * n**3 / 15 - 136 * n**4 / 35,
             4279 * n**4 / 630]
    xi = (northing - (10_000_000 if south else 0)) / (k0 * A)
    eta = (easting - 500_000) / (k0 * A)
    xi_p, eta_p = xi, eta
    for j, b in enumerate(beta, 1):
        xi_p -= b * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
        eta_p -= b * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
    chi = math.asin(math.sin(xi_p) / math.cosh(eta_p))
    lat = chi + sum(d * math.sin(2 * j * chi) for j, d in enumerate(delta, 1))
    lon0 = (zone - 1) * 6 - 180 + 3
    lon = lon0 + math.degrees(math.atan2(math.sinh(eta_p), math.cos(xi_p)))
    return math.degrees(lat), lon


# ----------------------------------------------------------------- CSV
def to_float(s):
    try:
        return float(str(s).strip().replace(",", ""))
    except ValueError:
        return None


def load_control(csv_path):
    """Return list of dicts: name plus either (lat, lon) or (e, n)."""
    text = Path(csv_path).read_text(encoding="utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    pms, seen = [], set()
    for row in csv.reader(text.splitlines(), dialect):
        idx = next((i for i, c in enumerate(row) if PM_RE.match(c.strip())), None)
        if idx is None:
            continue
        name = re.sub(r"\s+", "", row[idx].strip()).upper()  # "pm 123" -> "PM123"
        nums = [to_float(c) for i, c in enumerate(row) if i != idx]
        nums = [v for v in nums if v is not None]
        lat = next((v for v in nums if -45 <= v <= -9), None)
        lon = next((v for v in nums if 110 <= v <= 155), None)
        east = next((v for v in nums if 100_000 <= v <= 900_000), None)
        north = next((v for v in nums if 1_000_000 <= v <= 10_000_000), None)
        if name in seen:
            print(f"  note: {name} appears more than once in the CSV - using the first")
            continue
        if lat is not None and lon is not None:
            pms.append({"name": name, "lat": lat, "lon": lon})
        elif east is not None and north is not None:
            pms.append({"name": name, "e": east, "n": north})
        else:
            print(f"  warning: could not find coordinates for {name} - skipped")
            continue
        seen.add(name)
    return pms


# ----------------------------------------------------------------- photos
def photo_gps(path):
    try:
        with Image.open(path) as im:
            g = im.getexif().get_ifd(0x8825)
    except Exception:
        return None
    if not g or 2 not in g or 4 not in g:
        return None

    def dms(v):
        d, m, s = (float(x) for x in v)
        return d + m / 60 + s / 3600

    try:
        lat, lon = dms(g[2]), dms(g[4])
    except Exception:
        return None
    if str(g.get(1, "N")).strip("b'\" ") == "S":
        lat = -lat
    if str(g.get(3, "E")).strip("b'\" ") == "W":
        lon = -lon
    if lat == 0 and lon == 0:
        return None
    return lat, lon


def photo_time(path):
    """Capture time from EXIF (camera/phone local time), or None."""
    try:
        with Image.open(path) as im:
            ex = im.getexif()
            raw = ex.get_ifd(0x8769).get(36867) or ex.get_ifd(0x8769).get(36868) or ex.get(306)
        return datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S")
    except Exception:
        return None


def copy_file(src, dst):
    """Copy contents + modified time. Unlike shutil.copy2 this skips the flag/permission
    copying that fails ('Operation not permitted') on exFAT/FAT USB drives and SD cards."""
    shutil.copyfile(src, dst)
    try:
        st = Path(src).stat()
        os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
    except OSError:
        pass


def move_file(src, dst):
    copy_file(src, dst)  # only delete the original once the copy succeeded
    os.unlink(src)


def unique_dest(folder, name):
    dest = folder / name
    i = 1
    while dest.exists():
        dest = folder / f"{Path(name).stem}_{i}{Path(name).suffix}"
        i += 1
    return dest


def make_thumb(src, dest):
    try:
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((320, 320))
            dest.parent.mkdir(parents=True, exist_ok=True)
            im.save(dest, "JPEG", quality=80)
        return True
    except Exception:
        return False


def safe(name):
    return re.sub(r"[^\w.\-]+", "_", name)


# ----------------------------------------------------------------- map
MAP_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>PM photo map</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>html,body,#map{height:100%;margin:0}
.legend{background:#fff;padding:8px 10px;border-radius:6px;font:13px sans-serif;line-height:1.6}
.dot{display:inline-block;width:11px;height:11px;border-radius:50%;margin-right:6px;vertical-align:middle}
.pop img{max-width:150px;margin:2px;border-radius:3px}</style></head>
<body><div id="map"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const DATA = __DATA__;
const RADIUS = __RADIUS__;
const sat = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',{maxZoom:19,attribution:'Esri'});
const osm = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; OpenStreetMap'});
const map = L.map('map',{layers:[sat]});
L.control.layers({'Satellite':sat,'Streets':osm}).addTo(map);
const pmL=L.layerGroup().addTo(map), phL=L.layerGroup().addTo(map), unL=L.layerGroup().addTo(map);
L.control.layers(null,{'PMs':pmL,'Matched photos':phL,'Unmatched photos':unL},{position:'topleft'}).addTo(map);
const pts=[];
function pop(h){return '<div class="pop">'+h+'</div>';}
DATA.pms.forEach(p=>{
  const col = p.photos.length ? '#1a9850' : '#d73027';
  L.circle([p.lat,p.lon],{radius:RADIUS,color:col,weight:1,fillOpacity:.08}).addTo(pmL);
  const imgs = p.photos.map(f=>'<a href="'+f.full+'" target="_blank"><img src="'+f.thumb+'"></a>').join('');
  L.circleMarker([p.lat,p.lon],{radius:7,color:'#fff',weight:2,fillColor:col,fillOpacity:1})
   .bindPopup(pop('<b>'+p.name+'</b><br>'+p.photos.length+' photo(s)<br>'+imgs),{maxWidth:360})
   .bindTooltip(p.name,{permanent:true,direction:'top',offset:[0,-6]}).addTo(pmL);
  pts.push([p.lat,p.lon]);
});
DATA.photos.forEach(f=>{
  const m = L.circleMarker([f.lat,f.lon],{radius:4,color:'#fff',weight:1,fillColor:f.pm?'#2b83ba':'#fdae61',fillOpacity:1})
   .bindPopup(pop('<b>'+f.name+'</b><br>'+(f.when?f.when+'<br>':'')+(f.pm?('&rarr; '+f.pm+' ('+f.dist.toFixed(1)+' m)'):'unmatched')+'<br><a href="'+f.full+'" target="_blank"><img src="'+f.thumb+'"></a>'));
  m.addTo(f.pm?phL:unL); pts.push([f.lat,f.lon]);
});
if(pts.length) map.fitBounds(pts,{padding:[30,30]}); else map.setView([-19.26,146.8],12);
const lg=L.control({position:'bottomright'});
lg.onAdd=()=>{const d=L.DomUtil.create('div','legend');
 d.innerHTML='<span class="dot" style="background:#1a9850"></span>PM with photos<br><span class="dot" style="background:#d73027"></span>PM, no photos<br><span class="dot" style="background:#2b83ba"></span>Matched photo<br><span class="dot" style="background:#fdae61"></span>Unmatched photo<br>Circle = '+RADIUS+' m';return d;};
lg.addTo(map);
</script></body></html>
"""


# ----------------------------------------------------------------- input pop-up
def clean_path(s):
    """Tidy a pasted / dragged path: strip quotes and Terminal's backslash-escaped spaces."""
    s = (s or "").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        s = s[1:-1]
    if os.name != "nt":  # Mac/Linux Terminal escapes spaces as "\ "; Windows paths use \ for folders
        s = s.replace("\\ ", " ")
    s = s.strip()
    return str(Path(s).expanduser()) if s else ""


def _osa(script):
    """Run AppleScript. Returns its output, or None if the user pressed Cancel."""
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if r.returncode == 0:
        return r.stdout.rstrip("\n")
    if "-128" in r.stderr:  # user cancelled
        return None
    raise RuntimeError(r.stderr.strip() or "osascript failed")


def _q(s):
    """Escape text for an AppleScript string literal."""
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


def _mac_ask_path(title, label, default, want_dir):
    note = ""
    while True:
        out = _osa(
            f'set r to display dialog "{_q(label)}{note}" default answer "{_q(default)}" '
            f'with title "{_q(title)}" buttons {{"Cancel", "Browse...", "OK"}} '
            'default button "OK" cancel button "Cancel"\n'
            'return (button returned of r) & "|" & (text returned of r)')
        if out is None:
            return None
        btn, _, text = out.partition("|")
        text = clean_path(text)
        if btn == "Browse...":
            what = "folder" if want_dir else "file"
            picked = _osa(f'POSIX path of (choose {what} with prompt "{_q(label)}")')
            default, note = (picked or text), ""
            continue
        if text and (Path(text).is_dir() if want_dir else Path(text).is_file()):
            return text
        default, note = text, "\\n\\n(That path wasn't found - please check it.)"


def _mac_ask_radius(default):
    note = ""
    while True:
        out = _osa(
            'set r to display dialog "Search radius in metres.\\nPhotos within this distance of a PM '
            f'are filed under it.{note}" default answer "{default:g}" with title "PM Photo Sorter (3/3)" '
            'buttons {"Cancel", "Sort photos"} default button "Sort photos" cancel button "Cancel"\n'
            'return text returned of r')
        if out is None:
            return None
        try:
            val = float(out.strip())
        except ValueError:
            val = 0
        if val > 0:
            return val
        default, note = default, "\\n\\n(Enter a number, e.g. 30.)"


def ask_settings_mac(photos, csv_path, radius):
    """Native macOS dialogs (always open in front, no tkinter needed). None if cancelled."""
    p = _mac_ask_path("PM Photo Sorter (1/3)", "Photo folder - paste the path, or click Browse...", photos, True)
    if p is None:
        return None
    c = _mac_ask_path("PM Photo Sorter (2/3)", "Control point CSV - paste the path, or click Browse...", csv_path, False)
    if c is None:
        return None
    r = _mac_ask_radius(radius)
    if r is None:
        return None
    return p, c, r


def ask_settings(photos, csv_path, radius):
    """Pop-up window for photo folder, control CSV and search radius.
    Returns (photos, csv, radius), None if cancelled, or "nogui" if no pop-up is possible."""
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
        root = tk.Tk()
    except Exception:
        return "nogui"

    root.title("PM Photo Sorter")
    root.resizable(False, False)
    frm = ttk.Frame(root, padding=16)
    frm.grid()
    v_photos, v_csv = tk.StringVar(value=photos), tk.StringVar(value=csv_path)
    v_rad = tk.StringVar(value=f"{radius:g}")
    result = {}

    def browse_folder():
        d = filedialog.askdirectory(parent=root, title="Select photo folder")
        if d:
            v_photos.set(d)

    def browse_csv():
        f = filedialog.askopenfilename(parent=root, title="Select control point CSV",
                                       filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if f:
            v_csv.set(f)

    def run(_event=None):
        p, c = clean_path(v_photos.get()), clean_path(v_csv.get())
        if not p or not Path(p).is_dir():
            messagebox.showerror("Photo folder", "That photo folder doesn't exist.\nPaste the full path or use Browse.", parent=root)
            return
        if not c or not Path(c).is_file():
            messagebox.showerror("Control CSV", "That CSV file doesn't exist.\nPaste the full path or use Browse.", parent=root)
            return
        try:
            r = float(v_rad.get())
            if r <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Search radius", "Enter a radius in metres, e.g. 30.", parent=root)
            return
        result["v"] = (p, c, r)
        root.destroy()

    ttk.Label(frm, text="Photo folder (paste a path or Browse)").grid(row=0, column=0, columnspan=2, sticky="w")
    ttk.Entry(frm, textvariable=v_photos, width=64).grid(row=1, column=0, sticky="we", padx=(0, 8), pady=(2, 12))
    ttk.Button(frm, text="Browse...", command=browse_folder).grid(row=1, column=1, pady=(2, 12))

    ttk.Label(frm, text="Control point CSV (paste a path or Browse)").grid(row=2, column=0, columnspan=2, sticky="w")
    ttk.Entry(frm, textvariable=v_csv, width=64).grid(row=3, column=0, sticky="we", padx=(0, 8), pady=(2, 12))
    ttk.Button(frm, text="Browse...", command=browse_csv).grid(row=3, column=1, pady=(2, 12))

    ttk.Label(frm, text="Search radius (metres)").grid(row=4, column=0, columnspan=2, sticky="w")
    rad = ttk.Frame(frm)
    rad.grid(row=5, column=0, columnspan=2, sticky="w", pady=(2, 14))
    ttk.Spinbox(rad, from_=1, to=500, increment=5, textvariable=v_rad, width=7).pack(side="left")
    ttk.Label(rad, text="  photos within this distance of a PM are filed under it").pack(side="left")

    btns = ttk.Frame(frm)
    btns.grid(row=6, column=0, columnspan=2, sticky="e")
    ttk.Button(btns, text="Cancel", command=root.destroy).pack(side="right")
    ttk.Button(btns, text="Sort photos", command=run, default="active").pack(side="right", padx=(0, 8))

    root.bind("<Return>", run)
    root.bind("<Escape>", lambda e: root.destroy())
    root.update_idletasks()
    x = (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2
    y = (root.winfo_screenheight() - root.winfo_reqheight()) // 3
    root.geometry(f"+{x}+{y}")
    root.lift()
    root.attributes("-topmost", True)  # macOS: make sure it opens in front
    root.after(400, lambda: root.attributes("-topmost", False))
    root.mainloop()
    return result.get("v")


def ask_settings_terminal(photos, csv_path, radius):
    """Fallback when tkinter isn't available: same questions in the terminal."""
    print("No pop-up available (tkinter missing) - answering in the terminal.")
    print("Press Enter to accept the value in [brackets]. You can drag a file/folder into the window.\n")
    p = clean_path(input(f"Photo folder [{photos}]: ")) or photos
    c = clean_path(input(f"Control CSV   [{csv_path}]: ")) or csv_path
    r = input(f"Search radius in metres [{radius:g}]: ").strip()
    try:
        r = float(r) if r else radius
    except ValueError:
        sys.exit("Radius must be a number.")
    return p, c, r


def show_done(report, map_path):
    """Completion pop-up with an option to open the map. Silent if no GUI."""
    if sys.platform == "darwin":
        try:
            text = "\n".join(report[:22]) + ("\n..." if len(report) > 22 else "")
            btn = _osa(f'set r to display dialog "{_q(text)}" with title "PM Photo Sorter - finished" '
                       'buttons {"Close", "Open map"} default button "Open map"\n'
                       'return button returned of r')
            if btn == "Open map":
                webbrowser.open(Path(map_path).resolve().as_uri())
            return
        except Exception:
            pass
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        root.lift()
        root.attributes("-topmost", True)
        text = "\n".join(report[:22]) + ("\n..." if len(report) > 22 else "")
        if messagebox.askyesno("Finished", text + "\n\nOpen the map now?", parent=root):
            webbrowser.open(Path(map_path).resolve().as_uri())
        root.destroy()
    except Exception:
        pass


# ----------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("photos", nargs="?", help="photo folder (omit to get a pop-up)")
    ap.add_argument("csv", nargs="?", help="control point CSV (omit to get a pop-up)")
    ap.add_argument("--out", help="output folder (default: 'sorted' next to the photos folder)")
    ap.add_argument("--radius", type=float, help="match radius in metres (default 30)")
    ap.add_argument("--zone", type=int, help="MGA zone if CSV is Easting/Northing (default: auto from photos, else 55)")
    ap.add_argument("--split-hour", type=float, default=12.0,
                    help="photos before this local hour (0-24) are START, after are END (default 12 = midday)")
    ap.add_argument("--move", action="store_true", help="move photos instead of copying")
    ap.add_argument("--terminal", action="store_true", help="answer the questions in the terminal instead of a pop-up")
    args = ap.parse_args()

    interactive = not (args.photos and args.csv)
    if interactive:
        d_photos = clean_path(args.photos) or DEFAULT_PHOTOS
        d_csv = clean_path(args.csv) or DEFAULT_CSV
        d_rad = args.radius or 30.0
        print("Opening the input window... (if you can't see it, check the Dock or behind VS Code)")
        got = "nogui"
        if not args.terminal:
            if sys.platform == "darwin":
                try:
                    got = ask_settings_mac(d_photos, d_csv, d_rad)
                except Exception as e:
                    print(f"(native dialog failed: {e})")
                    got = "nogui"
            if got == "nogui":
                got = ask_settings(d_photos, d_csv, d_rad)
        if got == "nogui":
            got = ask_settings_terminal(d_photos, d_csv, d_rad)
        if got is None:
            sys.exit("Cancelled.")
        args.photos, args.csv, args.radius = got
    if args.radius is None:
        args.radius = 30.0

    photos_dir = Path(clean_path(args.photos))
    csv_path = Path(clean_path(args.csv))
    out = Path(args.out).expanduser() if args.out else photos_dir.parent / "sorted"
    if not photos_dir.is_dir():
        sys.exit(f"Photo folder not found: {photos_dir}")
    if not csv_path.is_file():
        sys.exit(f"CSV not found: {csv_path}")

    # 1. photos + GPS
    files = sorted(p for p in photos_dir.iterdir()
                   if p.is_file() and p.suffix.lower() in IMG_EXT and not p.name.startswith("."))
    print(f"Reading GPS from {len(files)} photos...")
    gps = {p: photo_gps(p) for p in files}
    tagged = [v for v in gps.values() if v]

    # 2. control points
    pms = load_control(csv_path)
    if not pms:
        sys.exit("No PM points found in the CSV (looking for cells like 'PM1234').")
    if any("e" in p for p in pms):
        if args.zone:
            zone = args.zone
        elif tagged:
            lons = sorted(v[1] for v in tagged)
            zone = int((lons[len(lons) // 2] + 180) // 6) + 1
        else:
            zone = 55
        print(f"CSV is Easting/Northing - using MGA zone {zone} (override with --zone)")
        for p in pms:
            if "e" in p:
                p["lat"], p["lon"] = utm_to_latlon(p["e"], p["n"], zone)
    print(f"Found {len(pms)} PMs in the CSV.")

    # 3. match + copy
    out.mkdir(parents=True, exist_ok=True)
    op = move_file if args.move else copy_file
    for p in pms:
        p["photos"] = []
    rows, map_photos = [], []
    sessions = {}  # (pm, date) -> set of {"START","END"}

    for i, f in enumerate(files, 1):
        if i % 5 == 0 or i == len(files):
            print(f"\r  Sorting photo {i}/{len(files)}", end="", flush=True)
        pos = gps[f]
        when = photo_time(f)  # read before any move
        when_s = when.strftime("%Y-%m-%d %H:%M:%S") if when else ""
        if pos is None:
            dest = unique_dest(_mk(out / "_no_gps"), f.name)
            op(str(f), str(dest))
            rows.append([f.name, "", "", "", "", "no_gps", when_s, ""])
            continue
        lat, lon = pos
        best, dist = min(((p, haversine(lat, lon, p["lat"], p["lon"])) for p in pms), key=lambda t: t[1])
        session = ""
        if dist <= args.radius:
            folder, pm_name, status = out / safe(best["name"]), best["name"], "matched"
            if when:
                hour = when.hour + when.minute / 60
                session = "START" if hour < args.split_hour else "END"
                folder = folder / when.strftime("%Y-%m-%d") / session
                sessions.setdefault((pm_name, when.strftime("%Y-%m-%d")), set()).add(session)
            else:
                folder = folder / "_no_timestamp"
        else:
            folder, pm_name, status = out / "_unmatched", None, "unmatched"
        dest = unique_dest(_mk(folder), f.name)
        op(str(f), str(dest))
        tname = dest.relative_to(out).with_suffix("").as_posix().replace("/", "__") + ".jpg"
        thumb = out / "_thumbs" / tname
        if not make_thumb(dest, thumb):
            thumb = dest
        rel = lambda x: quote(x.relative_to(out).as_posix())
        entry = {"name": dest.name, "lat": lat, "lon": lon, "pm": pm_name, "dist": dist,
                 "full": rel(dest), "thumb": rel(thumb),
                 "when": (when_s[:16] + (" " + session if session else "")) if when_s else ""}
        map_photos.append(entry)
        if pm_name:
            best["photos"].append(entry)
        rows.append([f.name, pm_name or "", f"{dist:.1f}", f"{lat:.7f}", f"{lon:.7f}", status, when_s, session])

    print()
    # 4. outputs
    with open(out / "photo_assignments.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["photo", "pm", "distance_m", "lat", "lon", "status", "taken", "session"])
        w.writerows(rows)

    data = {"pms": [{"name": p["name"], "lat": p["lat"], "lon": p["lon"], "photos": p["photos"]} for p in pms],
            "photos": map_photos}
    page = MAP_HTML.replace("__DATA__", json.dumps(data)).replace("__RADIUS__", str(args.radius))
    (out / "survey_map.html").write_text(page, encoding="utf-8")

    # 5. summary
    n_match = sum(1 for r in rows if r[5] == "matched")
    n_un = sum(1 for r in rows if r[5] == "unmatched")
    n_nogps = sum(1 for r in rows if r[5] == "no_gps")
    covered = [p for p in pms if p["photos"]]
    missing = [p["name"] for p in pms if not p["photos"]]
    verb = "Moved" if args.move else "Copied"
    report = [f"{verb} {len(rows)} photos (radius {args.radius:g} m) into:", f"{out}", "",
              f"Matched to a PM: {n_match}  ({len(covered)} of {len(pms)} PMs have photos)",
              f"Unmatched: {n_un}  (_unmatched/)",
              f"No GPS: {n_nogps}  (_no_gps/)"]
    if missing:
        report.append(f"PMs with no photos: {', '.join(missing)}")
    incomplete = [(pm, d, s) for (pm, d), s in sorted(sessions.items()) if len(s) < 2]
    if incomplete:
        report += ["", "Days with only one session (missing START or END):"]
        report += [f"  {pm}  {d}  has {next(iter(s))} only" for pm, d, s in incomplete]
    n_nots = sum(1 for p in map_photos if p["pm"] and not p["when"])
    if n_nots:
        report.append(f"{n_nots} matched photo(s) had no capture time -> <PM>/_no_timestamp/")
    print("\n" + "\n".join(report))
    print(f"Map: {out / 'survey_map.html'}")
    if interactive:
        show_done(report, out / "survey_map.html")


def _mk(path):
    path.mkdir(parents=True, exist_ok=True)
    return path


def show_error(msg):
    try:
        if sys.platform == "darwin":
            _osa(f'display dialog "{_q(msg)}" with title "PM Photo Sorter - problem" '
                 'buttons {"OK"} default button "OK" with icon stop')
        else:
            import tkinter as tk
            from tkinter import messagebox
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            messagebox.showerror("PM Photo Sorter - problem", msg, parent=root)
            root.destroy()
    except Exception:
        pass


def run():
    """Wrapper so a packaged .exe never just vanishes: show errors, then wait for Enter."""
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="replace")  # odd characters in file names can't crash printing
        except Exception:
            pass
    msg = None
    try:
        main()
    except SystemExit as e:
        if e.code not in (None, 0):
            if str(e.code) == "Cancelled.":
                print("Cancelled.")
                return
            msg = str(e.code)
    except KeyboardInterrupt:
        return
    except Exception as e:
        import traceback
        traceback.print_exc()
        msg = f"Something went wrong: {type(e).__name__}: {e}"
    if msg:
        print("\n" + msg)
        show_error(msg)
    if getattr(sys, "frozen", False):  # running as the packaged program
        try:
            input("\nPress Enter to close this window...")
        except EOFError:
            pass


if __name__ == "__main__":
    run()