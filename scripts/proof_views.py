"""Render fixed-scale, Z-up orthographic proofs in a disposable Blender process.

blender -b --factory-startup --disable-autoexec model.blend --python-exit-code 1 \
    -P proof_views.py -- --out new_folder --angles 0 35 60 90 --frame 1 --size 512
"""
import argparse
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def arguments():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, type=Path, help="New directory, never reused")
    p.add_argument("--collection", help="Exact collection name for framing only")
    p.add_argument("--focus", help="Exact mesh object name for framing only")
    p.add_argument("--angles", nargs="+", type=float, default=[0, 35, 60, 90])
    p.add_argument("--frame", type=int, default=1)
    p.add_argument("--size", type=int, default=512)
    p.add_argument("--samples", type=int, help="Optional Cycles or EEVEE sample override")
    p.add_argument("--margin", type=float, default=1.2)
    p.add_argument("--match", type=Path, help="Reuse world center, distance and orthographic scale from views.json")
    args = p.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if not bpy.app.background:
        p.error("Use Blender background mode (-b). This script changes in-memory state.")
    if not all(map(math.isfinite, [*args.angles, args.margin])) or args.margin < 1:
        p.error("Use finite angles and a finite margin of at least 1")
    if not 4 <= args.size <= 65536 or (args.samples is not None and args.samples < 1):
        p.error("Use size 4..65536 and positive samples")
    args.out = args.out.expanduser().resolve()
    if args.out.exists():
        p.error(f"Output directory already exists: {args.out}")
    if args.match and (args.collection or args.focus):
        p.error("--match reuses framing; omit --collection and --focus")
    if not bpy.data.filepath:
        p.error("Open a .blend file before -P")
    return args


def render_meshes(layer):
    if layer.exclude or layer.collection.hide_render:
        return
    for obj in layer.collection.objects:
        if obj.type == "MESH" and not obj.hide_render and obj.visible_camera:
            yield obj
    for child in layer.children:
        yield from render_meshes(child)


def framing(scene, args):
    if args.match:
        data = json.loads(args.match.read_text(encoding="utf-8"))
        center = Vector(data["center"])
        scale = float(data["ortho_scale"])
        distance = (Vector(data["views"][0]["location"]) - center).length
        if (len(center) != 3 or scale <= 0 or distance <= 0 or
                not all(map(math.isfinite, [*center, scale, distance]))):
            raise ValueError("Invalid framing in views.json")
        return center, scale, distance, None
    meshes = {obj for layer in scene.view_layers if layer.use
              for obj in render_meshes(layer.layer_collection)}
    if args.collection:
        group = bpy.data.collections.get(args.collection)
        if group is None:
            raise ValueError(f"Unknown collection: {args.collection}")
        meshes.intersection_update(group.all_objects)
    if args.focus:
        meshes = {obj for obj in meshes if obj.name == args.focus}
    if not meshes:
        raise ValueError("No renderable meshes in scope. Check mesh/collection names and visibility.")

    graph = bpy.context.evaluated_depsgraph_get()
    points = []
    for obj in meshes:
        evaluated = obj.evaluated_get(graph)
        points.extend(evaluated.matrix_world @ Vector(corner) for corner in evaluated.bound_box)
    center = Vector((min(axis) + max(axis)) / 2 for axis in zip(*points))
    offsets = [p - center for p in points]
    radius = max(v.length for v in offsets)
    if not math.isfinite(radius) or radius <= 0:
        raise ValueError("Degenerate bounds")
    extent = max(abs(v.z) for v in offsets)
    for angle in args.angles:
        theta = math.radians(angle)
        right = Vector((math.cos(theta), math.sin(theta), 0))
        extent = max(extent, max(abs(v.dot(right)) for v in offsets))
    return center, 2 * extent * args.margin, 4 * radius, len(meshes)


def main():
    args = arguments()
    scene = bpy.context.scene
    render = scene.render
    # Do not run the original editor/compositor (including nested File Output nodes).
    render.use_compositing = render.use_sequencer = render.use_multiview = False
    render.use_render_cache = render.use_border = render.use_stamp = False
    if hasattr(render, "use_auto_generate_texture_cache"):
        render.use_auto_generate_texture_cache = False
    render.resolution_x = render.resolution_y = args.size
    render.resolution_percentage = 100
    render.pixel_aspect_x = render.pixel_aspect_y = 1
    render.image_settings.file_format = "PNG"
    render.image_settings.color_mode = "RGBA"
    render.image_settings.color_depth = "8"
    render.use_file_extension = False
    if args.samples is not None:
        if render.engine == "CYCLES":
            scene.cycles.samples = args.samples
        elif render.engine.startswith("BLENDER_EEVEE"):
            scene.eevee.taa_render_samples = args.samples
        else:
            raise ValueError("--samples requires Cycles or EEVEE")

    scene.frame_set(args.frame)
    center, scale, distance, count = framing(scene, args)
    for marker in scene.timeline_markers:
        if marker.camera:
            marker.camera = None
    camera = bpy.data.cameras.new("Proof")
    camera.type = "ORTHO"
    camera.ortho_scale = scale
    camera.clip_start = distance / 10000
    camera.clip_end = distance * 10
    obj = bpy.data.objects.new("Proof", camera)
    scene.collection.objects.link(obj)
    scene.camera = obj
    info = dict(source=bpy.data.filepath, scene=scene.name, blender=bpy.app.version_string,
                engine=render.engine, samples_override=args.samples, frame=scene.frame_current,
                focus=args.focus, collection=args.collection, framing_meshes=count,
                center=list(center), ortho_scale=camera.ortho_scale, margin=None if args.match else args.margin,
                match=str(args.match.resolve()) if args.match else None,
                size=args.size, orbit="Z up; 0 deg from -Y, +90 deg from +X", views=[])
    args.out.mkdir(parents=True, exist_ok=False)
    for i, angle in enumerate(args.angles, 1):
        theta = math.radians(angle)
        obj.location = center + distance * Vector((math.sin(theta), -math.cos(theta), 0))
        obj.rotation_euler = (math.pi / 2, 0, theta)
        bpy.context.view_layer.update()
        path = args.out / f"{i:02}_angle_{angle:g}.png"
        render.filepath = str(path)
        if "FINISHED" not in bpy.ops.render.render(write_still=True) or not path.is_file():
            raise RuntimeError(f"No render saved at {path}")
        info["views"].append(dict(file=path.name, degrees=angle, location=list(obj.location)))
    with (args.out / "views.json").open("x", encoding="utf-8") as handle:
        json.dump(info, handle, ensure_ascii=False, indent=2, allow_nan=False)
    print("Proof views saved:", args.out)


if __name__ == "__main__":
    main()
