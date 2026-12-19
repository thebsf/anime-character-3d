"""Read-only Blender background inventory and optional one-frame timing. See references/budget.md."""
import argparse
import ctypes
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import time
from array import array
from collections import Counter, defaultdict
from pathlib import Path

import bpy


def parse():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--baseline", type=Path, help="previous successful scene_budget JSON")
    p.add_argument("--probe-frame", type=int, help="time one render at this frame")
    p.add_argument("--size", type=int, help="probe long edge in pixels (default 256)")
    p.add_argument("--samples", type=int, help="probe samples (default 1)")
    a = p.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if not bpy.app.background or not bpy.data.filepath:
        p.error("open the .blend in Blender -b before -P")
    if a.out.exists() or a.out.suffix.lower() != ".json":
        p.error("--out requires a new .json path")
    if a.probe_frame is None and (a.size is not None or a.samples is not None):
        p.error("--size and --samples require --probe-frame")
    a.size = 256 if a.size is None else a.size
    a.samples = 1 if a.samples is None else a.samples
    if not 16 <= a.size <= 1024 or not 1 <= a.samples <= 64:
        p.error("probe limits: --size 16..1024, --samples 1..64")
    return a


def hardware(folder):
    h = dict(os=platform.system(), cpu=platform.processor() or platform.machine(),
             logical_cpus=os.cpu_count(), ram_total_bytes=None, ram_available_bytes=None,
             output_free_bytes=shutil.disk_usage(folder).free, nvidia_gpus=None)
    try:
        if os.name == "nt":
            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                            ("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                            ("rest", ctypes.c_uint64 * 5)]
            mem = MemoryStatus()
            mem.length = ctypes.sizeof(mem)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                h.update(ram_total_bytes=mem.total, ram_available_bytes=mem.available)
        else:
            size = os.sysconf("SC_PAGE_SIZE")
            h["ram_total_bytes"] = size * os.sysconf("SC_PHYS_PAGES")
            h["ram_available_bytes"] = size * os.sysconf("SC_AVPHYS_PAGES")
    except (OSError, ValueError, AttributeError):
        pass
    # Never run a local executable from a .blend working directory.
    smi = shutil.which("nvidia-smi")
    if smi and Path(smi).resolve().parent != Path.cwd().resolve():
        try:
            result = subprocess.run([smi, "--query-gpu=name,memory.total,memory.free",
                                     "--format=csv,noheader,nounits"], timeout=3, check=True,
                                    capture_output=True, text=True, errors="replace")
            h["nvidia_gpus"] = [dict(name=n, total_mib=int(t), free_mib=int(f))
                                for n, t, f in (row.rsplit(",", 2) for row in result.stdout.splitlines())]
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return h


def fingerprint(mesh):
    """Exact local geometry in index order. Ignores animation, attributes and appearance."""
    h = hashlib.blake2b(digest_size=16)
    for items, prop, code, width in ((mesh.vertices, "co", "f", 3),
                                    (mesh.edges, "vertices", "i", 2),
                                    (mesh.loops, "vertex_index", "i", 1),
                                    (mesh.polygons, "loop_start", "i", 1)):
        values = array(code, [0]) * (width * len(items))
        if values:
            items.foreach_get(prop, values)
            h.update(values)
            del values
    return h.hexdigest()


def duplicates(meshes):
    groups = defaultdict(list)
    for mesh in meshes:
        groups[len(mesh.vertices), len(mesh.edges), len(mesh.loops), len(mesh.polygons)].append(mesh)
    matches = []
    for counts, group in groups.items():
        if len(group) < 2 or not counts[0]:
            continue
        by_hash = defaultdict(list)
        for mesh in group:
            by_hash[fingerprint(mesh)].append(mesh.name_full)
        for key, names in by_hash.items():
            if len(names) > 1:
                matches.append(dict(fingerprint=key, meshes=sorted(names), polygons_each=counts[-1]))
    return sorted(matches, key=lambda x: -len(x["meshes"]) * x["polygons_each"])


def geometry(sc, report):
    meshes, materials = defaultdict(list), defaultdict(list)
    for ob in sc.objects:
        if ob.type == "MESH":
            meshes[ob.data].append(ob.name_full)
        for mat in {slot.material for slot in ob.material_slots if slot.material}:
            materials[mat].append(ob.name_full)
    stats = report["stats"]
    stats.update(objects=len(sc.objects), meshes=sum(map(len, meshes.values())),
                 unique_meshes=len(meshes), materials=len(materials),
                 base_vertices=sum(len(m.vertices) * len(users) for m, users in meshes.items()),
                 base_polygons=sum(len(m.polygons) * len(users) for m, users in meshes.items()),
                 unique_base_polygons=sum(len(m.polygons) for m in meshes))
    report["object_types"] = Counter(o.type for o in sc.objects)
    for name, groups in (("shared_meshes", meshes), ("shared_materials", materials)):
        report[name] = {d.name_full: sorted(obs) for d, obs in groups.items() if len(obs) > 1}
        stats[name] = len(report[name])
    report["duplicate_geometry"] = duplicates(meshes)
    stats["duplicate_groups"] = len(report["duplicate_geometry"])
    if stats["duplicate_groups"]:
        report["warnings"].append("same_local_geometry_review_only_never_auto_merge")

    # Count displayed instances without copying meshes or realizing geometry.
    graph = bpy.context.evaluated_depsgraph_get()
    by_name = defaultdict(Counter)
    stats.update(evaluated_meshes=0, evaluated_instances=0, evaluated_vertices=0,
                 evaluated_polygons=0, evaluated_triangles=0)
    for inst in graph.object_instances:
        ob = inst.object
        if ob.type != "MESH" or not inst.show_self:
            continue
        mesh = ob.data
        faces = len(mesh.polygons)
        tris = len(mesh.loops) - 2 * faces
        stats["evaluated_meshes"] += 1
        stats["evaluated_instances"] += int(inst.is_instance)
        stats["evaluated_vertices"] += len(mesh.vertices)
        stats["evaluated_polygons"] += faces
        stats["evaluated_triangles"] += tris
        by_name[ob.name_full].update(count=1, polygons=faces, triangles=tris)
    report["top_geometry"] = [dict(object=name, **counts) for name, counts in
                              sorted(by_name.items(), key=lambda item: -item[1]["triangles"])[:20]]


def has_simulation(group, seen):
    if not group or group in seen:
        return False
    seen.add(group)
    return any(n.bl_idname == "GeometryNodeSimulationOutput"
               or has_simulation(getattr(n, "node_tree", None), seen) for n in group.nodes)


def modifiers(sc, report):
    types = Counter()
    sims, differences = [], []

    def simulation(owner, kind, cache=None, baked=None):
        if cache:
            baked = cache.is_baked and not cache.is_outdated
        sims.append(dict(owner=owner, type=kind, baked_flag=baked))

    if sc.rigidbody_world and sc.rigidbody_world.enabled:
        simulation(sc.name, "RIGID_BODY_WORLD", sc.rigidbody_world.point_cache)
    for ob in sc.objects:
        for mod in ob.modifiers:
            kind = mod.type
            types[kind] += 1
            name = ob.name_full + "/" + mod.name
            view, render = getattr(mod, "levels", None), getattr(mod, "render_levels", None)
            if mod.show_viewport != mod.show_render or (render is not None and view != render):
                differences.append(dict(owner=name, type=kind, viewport=mod.show_viewport,
                                        render=mod.show_render, levels=view, render_levels=render))
            if not (mod.show_viewport or mod.show_render):
                continue
            if kind in ("CLOTH", "SOFT_BODY"):
                simulation(name, kind, mod.point_cache)
            elif kind == "PARTICLE_SYSTEM" and mod.particle_system:
                ps = mod.particle_system
                if ps.settings.type != "HAIR" or ps.use_hair_dynamics:
                    simulation(name, kind, ps.point_cache)
            elif kind == "FLUID" and mod.domain_settings:
                simulation(name, kind, baked=mod.domain_settings.has_cache_baked_data)
            elif kind == "DYNAMIC_PAINT" and mod.canvas_settings:
                for layer in mod.canvas_settings.canvas_surfaces:
                    if layer.is_active:
                        simulation(name + "/" + layer.name, kind, layer.point_cache)
            elif kind == "NODES" and has_simulation(mod.node_group, set()):
                simulation(name, "NODES_SIMULATION")
    report.update(modifier_types=types, viewport_render_differences=differences, simulations=sims)
    report["stats"].update(modifiers=sum(types.values()), modifier_differences=len(differences),
                           simulations=len(sims), simulation_candidates=sum(not s["baked_flag"] for s in sims))
    if differences:
        report["warnings"].append("viewport_and_render_modifier_settings_differ")
    if report["stats"]["simulation_candidates"]:
        report["warnings"].append("simulation_bake_unconfirmed")


def files(report):
    textures = []
    for im in bpy.data.images:
        if im.source == "VIEWER":
            continue
        w = h = size = None
        if im.has_data or im.source == "GENERATED":
            # Image.size can load the entire file. Never request pixels or force a decode.
            w, h = tuple(im.size) if im.has_data else (im.generated_width, im.generated_height)
            is_float = im.is_float if im.has_data else im.use_generated_float
            if w and h:
                size = w * h * 4 * (4 if is_float else 1)
        textures.append(dict(image=im.name_full, source=im.source, packed=bool(im.packed_file),
                             width=w, height=h, rgba_bytes_estimate=size))
    paths = {}
    for owner, refs in bpy.data.file_path_map().items():
        if not refs:
            continue
        lib = owner.parent if isinstance(owner, bpy.types.Library) else owner.library
        for ref in sorted(refs):
            if not ref or ref == "<builtin>":
                continue
            path = Path(bpy.path.abspath(ref, library=lib))
            if path not in paths:
                status, size = "unchecked", None
                if not any(token in ref for token in ("<UDIM>", "<UVTILE>", "#", "%0")):
                    try:
                        meta = path.stat()
                        if stat.S_ISREG(meta.st_mode):
                            status, size = "file", meta.st_size
                        elif stat.S_ISDIR(meta.st_mode):
                            status = "directory"
                    except FileNotFoundError:
                        status = "missing"
                    except OSError:
                        pass
                paths[path] = dict(file=path.name, status=status, owners=[], bytes=size)
            paths[path]["owners"].append(owner.bl_rna.identifier + "/" + owner.name_full)
    report.update(textures=textures, external_files=list(paths.values()))
    stats = report["stats"]
    stats.update(images=len(textures), image_bytes_estimate=sum(t["rgba_bytes_estimate"] or 0 for t in textures),
                 images_unestimated=sum(t["rgba_bytes_estimate"] is None for t in textures),
                 external_files=len(paths), external_bytes=sum(p["bytes"] or 0 for p in paths.values()),
                 missing_files=sum(p["status"] == "missing" for p in paths.values()),
                 unchecked_paths=sum(p["status"] == "unchecked" for p in paths.values()))
    report["warnings"].extend(k for k in ("missing_files", "unchecked_paths", "images_unestimated") if stats[k])


def render_settings(sc):
    r = sc.render
    cycles = r.engine == "CYCLES"
    eevee = r.engine in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE")
    return dict(camera=sc.camera.name_full if sc.camera else None, frame_range=[sc.frame_start, sc.frame_end],
                resolution=[r.resolution_x, r.resolution_y], percentage=r.resolution_percentage,
                samples=sc.cycles.samples if cycles else sc.eevee.taa_render_samples if eevee else None,
                cycles_device_requested=sc.cycles.device if cycles else None,
                simplify=r.use_simplify, motion_blur=r.use_motion_blur)


def probe(sc, a):
    if not sc.frame_start <= a.probe_frame <= sc.frame_end:
        raise ValueError("probe frame outside scene range")
    sc.frame_set(a.probe_frame)
    if not sc.camera:
        raise ValueError("probe requires a scene camera")
    render = sc.render
    if render.engine == "CYCLES":
        sc.cycles.samples = a.samples
    elif render.engine in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        sc.eevee.taa_render_samples = a.samples
    elif render.engine != "BLENDER_WORKBENCH":
        raise ValueError("unsupported probe engine")
    x, y = render.resolution_x, render.resolution_y
    render.resolution_percentage = 100
    render.resolution_x, render.resolution_y = [max(4, round(v * a.size / max(x, y))) for v in (x, y)]
    render.use_compositing = render.use_sequencer = render.use_border = False
    render.use_render_cache = False
    if hasattr(render, "save_output"):
        render.save_output = False
    t = time.perf_counter()
    if "FINISHED" not in bpy.ops.render.render(write_still=False):
        raise RuntimeError("probe cancelled")
    return dict(frame=a.probe_frame, camera=sc.camera.name_full, engine=render.engine,
                width=render.resolution_x, height=render.resolution_y,
                samples=None if render.engine == "BLENDER_WORKBENCH" else a.samples,
                seconds=round(time.perf_counter() - t, 4))


def compare(report, path):
    old = json.loads(path.read_text(encoding="utf-8-sig"))
    if (old.get("schema_version") != report["schema_version"] or old.get("errors") != []
            or not all(type(old["stats"].get(k)) is int and old["stats"][k] >= 0 for k in report["stats"])):
        raise ValueError("expected a successful scene_budget report of the same version")
    changed = [k for k in ("blender", "scene", "view_layer", "frame", "engine") if old[k] != report[k]]
    if old.get("render_settings") != report["render_settings"]:
        changed.append("render_settings")
    for key in ("cpu", "logical_cpus", "ram_total_bytes"):
        if old["hardware"][key] != report["hardware"][key]:
            changed.append(key)

    def gpu_names(h):
        return [gpu["name"] for gpu in h["nvidia_gpus"] or []]

    if gpu_names(old["hardware"]) != gpu_names(report["hardware"]):
        changed.append("nvidia_gpus")
    delta = {k: value - old["stats"][k] for k, value in report["stats"].items()}
    result = dict(baseline=path.name, changed_context=changed, delta=delta)
    if old["probe"] and report["probe"]:
        if any(old["probe"].get(k) != v for k, v in report["probe"].items() if k != "seconds"):
            changed.append("probe_settings")
        elif not changed:
            result["probe_seconds_delta"] = round(report["probe"]["seconds"] - old["probe"]["seconds"], 4)
    if changed:
        report["warnings"].append("baseline_context_changed")
    return result


def main():
    a = parse()
    sc = bpy.context.scene
    source = Path(bpy.data.filepath)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    report = dict(schema_version=1, source=source.name, blender=bpy.app.version_string,
                  scene=sc.name, view_layer=bpy.context.view_layer.name, frame=sc.frame_current,
                  engine=sc.render.engine, render_settings=render_settings(sc),
                  stats=dict(blend_bytes=source.stat().st_size),
                  hardware=hardware(a.out.parent), probe=None, comparison=None, warnings=[], errors=[])
    if bpy.app.autoexec_fail:
        report["warnings"].append("auto_execution_blocked_check_drivers")
    geometry(sc, report)
    modifiers(sc, report)
    files(report)
    if a.probe_frame is not None:
        try:
            report["probe"] = probe(sc, a)
        except Exception as exc:
            report["errors"].append(f"probe: {exc}")
    if a.baseline:
        try:
            report["comparison"] = compare(report, a.baseline)
        except Exception as exc:
            report["errors"].append(f"baseline: {exc}")
    with a.out.open("x", encoding="utf-8") as fp:
        json.dump(report, fp, indent=2, ensure_ascii=False, allow_nan=False)
    print("SCENE_BUDGET", a.out, report["stats"], "warnings", report["warnings"])
    if report["errors"]:
        raise RuntimeError(report["errors"])


if __name__ == "__main__":
    main()
