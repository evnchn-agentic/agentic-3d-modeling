#!/usr/bin/env python3
"""Slice one part with Bambu Studio's command line, and refuse the result if it used other settings.

    python3 slice_bambu.py part.stl -o part.gcode.3mf \\
        --printer "Bambu Lab A1 mini 0.4 nozzle" --process "0.20mm Standard @BBL A1M" \\
        --filament "Generic PETG @BBL A1M" --plate "Textured PEI Plate" --set brim_type=outer_only

Bambu Studio's CLI reads each profile file alone: it ignores "inherits" and "include", fills the gaps with
defaults, and usually exits 0. A stock PETG profile then prints as PLA at 200 C under the name "Generic PETG".
This resolves the profiles the way the app does, slices, and compares the settings stored in the result with
the ones asked for. The output file only appears when they agree; an older one is removed first. Two exceptions:
profile keys this version of Bambu Studio does not know are skipped, and lower speed limits are accepted and
reported. Standard library only.
"""
import argparse, json, os, pathlib, re, shutil, subprocess, sys, tempfile, zipfile

APP = pathlib.Path("/Applications/BambuStudio.app/Contents")
UPDATED = pathlib.Path.home() / "Library/Application Support/BambuStudio/system"  # what the app itself uses
PLATES = ("Cool Plate", "Engineering Plate", "High Temp Plate", "Textured PEI Plate", "Supertack Plate")  # not the 3D Effect Plate: the CLI refuses it
KINDS = ("machine", "process", "filament")
LIMIT = re.compile("machine_max_(acceleration|speed|jerk)_")
MUST = re.compile("nozzle_temperature|nozzle_diameter$|filament_(type|diameter)$|curr_bed_type$|(?!effect).*_plate_temp|machine_(start|end)_gcode$")
META = {"name", "type", "from", "inherits", "include", "instantiation", "setting_id", "filament_id", "description"}


def index(root):
    """{kind: {profile name: file}}. Names can contain "/", so the file name is not the profile name."""
    vendor = json.loads((root / "BBL.json").read_text())
    return {k: {e["name"]: root / "BBL" / e["sub_path"] for e in vendor[f"{k}_list"]} for k in KINDS}


def resolve(files, name):
    """Parent first, then every "include", then the profile's own keys: the order in PresetBundle.cpp.

    The app skips an included value equal to its built-in default; no filament profile in 02.09.00.93 depends on that."""
    own = json.loads(files[name].read_text())
    out = resolve(files, own["inherits"]) if own.get("inherits") else {}
    includes = own.get("include", [])
    for i in [includes] if isinstance(includes, str) else includes:
        out.update({k: v for k, v in resolve(files, i).items() if k not in META})
    out.update(own)
    out.pop("inherits", None)
    out.pop("include", None)
    return out


def same(asked, got):
    """Equal apart from how the slicer prints it: 1.0 -> 1, 0x1 -> 0,1, 100 -> 100%, one value -> one per filament."""
    if isinstance(asked, list) or isinstance(got, list):
        asked, got = ([v] if not isinstance(v, list) else v for v in (asked, got))
        if not asked or not got:
            return asked == got
        n = max(len(asked), len(got))  # it also drops repeats of one value
        return all(same((asked + asked[-1:] * n)[i], (got + got[-1:] * n)[i]) for i in range(n))
    asked, got = str(asked), str(got)
    if not asked.endswith("%"):  # the slicer adds % only to settings that are always a percentage
        got = got.removesuffix("%")
    try:
        return [float(x) for x in re.split("[xX,]", asked)] == [float(x) for x in re.split("[xX,]", got)]
    except ValueError:
        return asked == got


def capped(key, asked, got):
    """Bambu Studio's CLI lowers machine limits on purpose (cli_config.json). Slower than the app, still safe."""
    return bool(LIMIT.match(key)) and all(float(g) <= float(a) for a, g in zip(asked, got))


def differences(asked, got, by_hand=()):
    """Settings whose value in the sliced file is not the one asked for. Unknown keys count if set by hand or in MUST."""
    out = []
    for k, v in asked.items():
        if k in META or k.startswith("filament_dev_"):  # filament_dev_*: drying-box data, not used for slicing
            continue
        if k not in got:
            if k in by_hand or MUST.match(k):
                out.append(f"{k}: Bambu Studio has no such setting")
        elif not same(v, got[k]) and (k in by_hand or not capped(k, v, got[k])):
            out.append(f"{k}: asked {v!r}, got {got[k]!r}")
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("model", help="one .stl or .step file")
    p.add_argument("-o", "--output", required=True, help="the .gcode.3mf to write")
    for k in ("printer", "process", "filament"):
        p.add_argument(f"--{k}", required=True, metavar="NAME", help="profile name as the app shows it")
    p.add_argument("--plate", required=True, choices=PLATES)
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override one setting (repeatable)")
    p.add_argument("--timeout", type=float, default=600, metavar="SECONDS")
    p.add_argument("--exe", default=APP / "MacOS/BambuStudio")
    p.add_argument("--profiles", type=pathlib.Path, help="folder holding BBL.json and BBL/",
                   default=UPDATED if (UPDATED / "BBL.json").exists() else APP / "Resources/profiles")
    a = p.parse_args()

    if bad := [s for s in a.set if "=" not in s]:
        p.error(f"--set needs KEY=VALUE, got {bad[0]!r}")
    if not a.model.lower().endswith((".stl", ".step", ".stp")):  # a .3mf can hold per-object settings this does not check
        p.error("the model must be a .stl or .step file")
    if not pathlib.Path(a.model).is_file():
        p.error(f"no such file: {a.model}")
    if not a.output.endswith(".gcode.3mf"):
        p.error("the output must end in .gcode.3mf")

    files, settings = index(a.profiles), {}
    for kind, name in zip(KINDS, (a.printer, a.process, a.filament)):
        if name not in files[kind]:
            sys.exit(f"no {kind} profile called {name!r} in {a.profiles}")
        settings[kind] = resolve(files[kind], name) | {"name": name}
    settings["machine"]["printer_settings_id"] = a.printer
    settings["process"] |= {"print_settings_id": a.process, "curr_bed_type": a.plate}
    settings["filament"]["filament_settings_id"] = [a.filament]
    for kind in ("process", "filament"):
        if a.printer not in settings[kind].get("compatible_printers", [a.printer]):
            sys.exit(f"{settings[kind]['name']!r} is not made for {a.printer!r}")
    overrides = dict(s.split("=", 1) for s in a.set)
    for key, value in overrides.items():
        for home in [s for s in settings.values() if key in s] or [settings["process"]]:
            home[key] = [value] * len(home[key]) if isinstance(home.get(key), list) else value
    asked = settings["machine"] | settings["process"] | settings["filament"]  # a few keys are in two; filament wins

    pathlib.Path(a.output).unlink(missing_ok=True)  # so that nobody prints the old one after a failed run
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        for kind in KINDS:
            (tmp / f"{kind}.json").write_text(json.dumps(settings[kind]))
        cmd = [a.exe, "--load-settings", f"{tmp}/machine.json;{tmp}/process.json",
               "--load-filaments", f"{tmp}/filament.json", "--curr-bed-type", a.plate,
               "--arrange", "1", "--orient", "0", "--slice", "0", "--outputdir", tmp,
               "--export-3mf", "out.gcode.3mf", pathlib.Path(a.model).resolve()]
        # Its own home folder: after a few crashes macOS asks "reopen the windows?" and the slicer waits behind that dialog.
        env = os.environ | {"CFFIXED_USER_HOME": str(tmp)}
        try:
            run = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=a.timeout, env=env)
        except subprocess.TimeoutExpired:
            sys.exit(f"Bambu Studio did not finish in {a.timeout:g} s; nothing was written")
        if run.returncode or not (tmp / "out.gcode.3mf").exists():
            result = tmp / "result.json"
            why = json.loads(result.read_text()).get("error_string") if result.exists() else run.stdout[-800:] + run.stderr[-800:]
            sys.exit(f"Bambu Studio failed (exit {run.returncode}): {why}")
        with zipfile.ZipFile(tmp / "out.gcode.3mf") as z:
            got = json.loads(z.read("Metadata/project_settings.config"))
            info = z.read("Metadata/slice_info.config").decode()
        wrong = differences(asked, got, overrides)
        grams = sum(float(w) for w in re.findall(r'key="weight" value="([\d.]+)"', info))
        if not grams:
            wrong.append("the sliced file uses 0 g of filament")
        if wrong:
            sys.exit("NOT written, the slicer used other settings:\n  " + "\n  ".join(wrong))
        shutil.move(tmp / "out.gcode.3mf", a.output)
    seconds = sum(int(s) for s in re.findall(r'key="prediction" value="(\d+)"', info))
    print(f"{a.output}: {got['filament_type'][0]} at {got['nozzle_temperature'][0]} C on {got['curr_bed_type']}, "
          f"{grams:.2f} g, {seconds // 60} min, settings checked")
    if slower := [k for k, v in asked.items() if k in got and LIMIT.match(k) and not same(v, got[k])]:
        print("slower than the app: Bambu Studio's command line lowers " + ", ".join(slower))


if __name__ == "__main__":
    main()
