"""python3 test_slice_bambu.py: checks profile resolving and comparing; with Bambu Studio installed, also slices a cube."""
import json, pathlib, struct, subprocess, sys, tempfile
import slice_bambu as s

with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)

    # Resolving: parent < include < own keys; the profile name is not the file name.
    profiles = {"base": {"a": "base", "b": "base", "c": "base"}, "extra": {"b": "extra", "c": "extra", "instantiation": "false"},
                "PLA/PETG": {"inherits": "base", "include": ["extra"], "c": "own", "instantiation": "true"}}
    files = {}
    for i, (name, d) in enumerate(profiles.items()):
        files[name] = tmp / f"{i}.json"
        files[name].write_text(json.dumps(d | {"name": name}))
    assert s.resolve(files, "PLA/PETG") == {"a": "base", "b": "extra", "c": "own", "name": "PLA/PETG", "instantiation": "true"}

    # Comparing: formatting is not a difference, a value is.
    for asked, got in (("1.0", "1"), ("0x1.0", "0,1"), ("0X0", "0x0"), ("100", "100%"), (["0"], ["0", "0"]), (["5", "5"], ["5"])):
        assert s.same(asked, got), (asked, got)
    for asked, got in (("PETG", "PLA"), ("50%", "50"), (["75", "70"], ["75"]), (["0"], []), (["255"], ["200"]), (["255"], ["255", "200"])):
        assert not s.same(asked, got), (asked, got)
    assert s.differences({"machine_max_acceleration_x": ["20000"]}, {"machine_max_acceleration_x": ["6000"]}) == []
    assert s.differences({"machine_max_acceleration_x": ["6000"]}, {"machine_max_acceleration_x": ["20000"]})
    for got in ({}, {"nozzle_temperature_initial_layer": ["200"]}):
        assert s.differences({"nozzle_temperature_initial_layer": ["255"]}, got), got
    assert s.differences({"old_key": "1"}, {}) == [] and s.differences({"brim_tpye": "x"}, {}, ["brim_tpye"])

    # A slicer that hangs (it can sit behind a dialog) is stopped, and a file from an earlier run does not stay behind.
    old, hang = tmp / "old.gcode.3mf", tmp / "hang"
    old.write_text("old")
    hang.write_text("#!/bin/sh\nexec sleep 60\n")
    hang.chmod(0o755)
    (tmp / "BBL").mkdir()
    (tmp / "BBL.json").write_text(json.dumps({f"{k}_list": [{"name": k, "sub_path": f"{k}.json"}] for k in s.KINDS}))
    for k in s.KINDS:
        (tmp / f"BBL/{k}.json").write_text("{}")

    def fake(model, out):
        return subprocess.run([sys.executable, s.__file__, tmp / model, "-o", out, "--printer", "machine", "--process", "process", "--filament", "filament",
                               "--plate", "Cool Plate", "--profiles", tmp, "--exe", hang, "--timeout", "1"], capture_output=True, text=True)
    (tmp / "a.stl").write_text("")
    for model, out, said in (("typo.stl", old, "no such file"), ("a.3mf", old, "must be a .stl"), ("a.stl", tmp / "a.stl", "must end in")):
        assert said in fake(model, out).stderr and old.exists()
    assert "did not finish in 1 s" in fake("a.stl", old).stderr and not old.exists()

    if not (s.APP / "MacOS/BambuStudio").exists():
        sys.exit("resolving and comparing ok; Bambu Studio not installed, no real slice done")
    v = [(x, y, z) for x in (0, 20) for y in (0, 20) for z in (0, 10)]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tris = [t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))]
    (tmp / "cube.stl").write_bytes(bytes(80) + struct.pack("<I", 12) + b"".join(
        struct.pack("<12fH", 0, 0, 0, *v[a], *v[b], *v[c], 0) for a, b, c in tris))

    def run(*extra):
        (tmp / "out.gcode.3mf").unlink(missing_ok=True)
        r = subprocess.run([sys.executable, s.__file__, tmp / "cube.stl", "-o", tmp / "out.gcode.3mf",
                            "--printer", "Bambu Lab A1 mini 0.4 nozzle", "--process", "0.20mm Standard @BBL A1M",
                            "--filament", "Generic PETG @BBL A1M", "--plate", "Textured PEI Plate", *extra], capture_output=True, text=True)
        return r.returncode, (tmp / "out.gcode.3mf").exists(), r.stdout + r.stderr

    code, written, said = run("--set", "nozzle_temperature=245", "--set", "brim_type=outer_only")
    assert code == 0 and written and "PETG at 245 C" in said, said
    code, written, said = run("--set", "brim_tpye=outer_only")
    assert code and not written and "no such setting" in said, said

    # Planted fault: resolve() as the CLI does it, without parents. The result must be refused.
    broken = "import slice_bambu as s, json, sys; s.resolve = lambda f, n: json.loads(f[n].read_text()); s.main()"
    r = subprocess.run([sys.executable, "-c", broken, tmp / "cube.stl", "-o", tmp / "bad.gcode.3mf", "--printer", "Bambu Lab A1 mini 0.4 nozzle",
                        "--process", "0.20mm Standard @BBL A1M", "--filament", "Generic PETG @BBL A1M", "--plate", "Textured PEI Plate"],
                       capture_output=True, text=True, cwd=pathlib.Path(s.__file__).parent)
    assert "NOT written" in r.stderr and not (tmp / "bad.gcode.3mf").exists(), r.stdout + r.stderr
print("ok")
