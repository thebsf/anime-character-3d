"""Blender 后台检查。只在内存追加或评估，不保存场景。使用方法见 references/tools.md。"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import bpy
from mathutils.bvhtree import BVHTree


def parse():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--append", type=Path, help="在空场景中追加指定集合，需同时指定 --collection")
    p.add_argument("--collection", help="仅统计此集合及子集合，使用精确名称")
    p.add_argument("--unit-scale", type=float, help="追加时接收场景的米/BU")
    f = p.add_mutually_exclusive_group()
    f.add_argument("--frames", type=int, nargs="+")
    f.add_argument("--range", type=int, nargs=2, metavar=("FIRST", "LAST"))
    p.add_argument("--pair", action="append", nargs=2, default=[], metavar=("MESH_A", "MESH_B"))
    p.add_argument("--skip-mod", action="append", nargs=2, default=[], metavar=("OBJECT", "MODIFIER"))
    p.add_argument("--inventory", action="store_true", help="列出网格和修改器，便于选择检查对象")
    p.add_argument("--release", action="store_true", help="对中性独立骨骼蒙皮资产执行严格结构检查")
    a = p.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if not bpy.app.background:
        p.error("请在独立的 Blender -b 进程运行")
    if a.out.exists() or a.out.suffix.lower() != ".json":
        p.error("--out 必须是不存在的新 .json 文件")
    if a.append and (not a.collection or not a.append.is_file()):
        p.error("追加需要有效的 .blend 和 --collection")
    if not a.append and not bpy.data.filepath:
        p.error("在 -P 前打开 .blend，或用 --append FILE --collection NAME")
    if a.unit_scale is not None and (not a.append or not 1e-6 <= a.unit_scale <= 1e6):
        p.error("--unit-scale 仅适用于追加模式，请使用有效的正比例")
    if a.range:
        if a.range[0] > a.range[1]:
            p.error("帧范围应递增")
        a.frames = list(range(a.range[0], a.range[1] + 1))
    return a


def setup(a):
    if a.append:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        path = str(a.append.resolve())
        with bpy.data.libraries.load(path, link=False) as (src, dst):
            if a.collection not in src.collections:
                raise KeyError(f"找不到集合 {a.collection!r}，可用集合前 20 个为 {src.collections[:20]}")
            dst.collections = [a.collection]
        bpy.context.scene.collection.children.link(dst.collections[0])
        if a.unit_scale is not None:
            units = bpy.context.scene.unit_settings
            units.system, units.scale_length = "METRIC", a.unit_scale
    sc = bpy.context.scene
    coll = bpy.data.collections[a.collection] if a.collection else sc.collection
    objects = {o.name: o for o in coll.all_objects}
    if not objects or any(o.name not in sc.objects for o in objects.values()):
        raise ValueError("选定集合为空或未完整链接到当前场景")
    for x, y in a.pair:
        if x == y or any(n not in objects or objects[n].type != 'MESH' for n in (x, y)):
            raise ValueError(f"请选择范围内两个不同的网格，收到 {x!r} 和 {y!r}")
    for name, mod in a.skip_mod:
        objects[name].modifiers[mod].show_viewport = False
    return sc, coll, objects


def inspect_blocks(objects):
    blocks = set()
    def include(block):
        if block is None or block in blocks:
            return
        blocks.add(block)
        include(getattr(block, 'node_tree', None))
        if isinstance(block, bpy.types.NodeTree):
            for node in block.nodes:
                include(getattr(node, "node_tree", None))
    for ob in objects.values():
        include(ob)
        include(ob.data)
        include(getattr(ob.data, "shape_keys", None))
        for slot in ob.material_slots:
            include(slot.material)
        for mod in ob.modifiers:
            include(getattr(mod, 'node_group', None))
    actions, drivers = [], []
    for block in sorted(blocks, key=lambda b: (b.bl_rna.identifier, b.name)):
        anim = block.animation_data
        if not anim:
            continue
        label = block.bl_rna.identifier + "/" + block.name
        tracks = [t.name for t in anim.nla_tracks if t.strips]
        if anim.action or tracks:
            actions.append(dict(owner=label, action=anim.action.name if anim.action else None, nla=tracks))
        drivers.extend((label, fc) for fc in anim.drivers)
    return actions, drivers


def geometry(objects):
    rigs = {o.name: {"bones": len(o.data.bones),
                     "deform": sum(b.use_deform for b in o.data.bones),
                     "scale": list(o.scale)} for o in objects.values() if o.type == 'ARMATURE'}
    meshes = [o for o in objects.values() if o.type == 'MESH']
    stats = dict(objects=len(objects), meshes=len(meshes), rigs=rigs, weighted_meshes=0,
                 base_vertices=0, base_polygons=0, shape_keys=0)
    uncovered, bad_targets, outside = {}, [], set()
    for ob in meshes:
        mesh = ob.data
        stats['base_vertices'] += len(mesh.vertices)
        stats['base_polygons'] += len(mesh.polygons)
        if mesh.shape_keys:
            stats['shape_keys'] += len(mesh.shape_keys.key_blocks) - 1
        names = set()
        for m in ob.modifiers:
            if m.type != 'ARMATURE' or not m.show_render:
                continue
            if not m.object:
                bad_targets.append(ob.name)
                continue
            if m.object.name not in rigs:
                outside.add(m.object.name)
            if m.use_vertex_groups:
                names.update(b.name for b in m.object.data.bones if b.use_deform)
        if not names:
            continue
        indices = {g.index for g in ob.vertex_groups if g.name in names}
        missing = sum(1 for v in mesh.vertices
                      if not any(g.group in indices and g.weight > 0 for g in v.groups))
        if missing:
            uncovered[ob.name] = missing
        if missing < len(mesh.vertices):
            stats['weighted_meshes'] += 1
    stats.update(vertices_without_deform_weight=uncovered, missing_armature_targets=bad_targets,
                 external_rigs=sorted(outside))
    return stats


def surface(obj, graph):
    if obj.name not in bpy.context.view_layer.objects:
        raise ValueError(f"{obj.name} 不在活动视图层中")
    ev = obj.evaluated_get(graph)
    mesh = ev.to_mesh()
    try:
        if not mesh or not mesh.polygons:
            raise ValueError(f"{obj.name} 无可用曲面")
        matrix = ev.matrix_world
        mesh.calc_loop_triangles()
        return BVHTree.FromPolygons([matrix @ v.co for v in mesh.vertices],
                                    [tuple(t.vertices) for t in mesh.loop_triangles],
                                    all_triangles=True)
    finally:
        ev.to_mesh_clear()


def main():
    a = parse()
    sc, coll, objects = setup(a)
    frames = a.frames or [sc.frame_current]
    sc.frame_set(frames[0])
    bpy.context.view_layer.update()
    actions, drivers = inspect_blocks(objects)
    stats = geometry(objects)
    image_files = [im for im in bpy.data.images if im.source == 'FILE' and not im.packed_file and im.filepath]
    missing = [im.name for im in image_files if not Path(bpy.path.abspath(im.filepath, library=im.library)).is_file()]
    # Blender can retain an empty source Library record after a local append.
    # Check actual linked datablocks rather than treating that record as a dependency.
    linked = Counter(d.library.filepath for d in bpy.data.user_map() if d.library)
    report = dict(source=str(a.append.resolve()) if a.append else bpy.data.filepath,
                  mode="append" if a.append else "open", blender=bpy.app.version_string,
                  collection=coll.name, asset_marked=bool(coll.asset_data), units=sc.unit_settings.system,
                  scale_length=sc.unit_settings.scale_length, stats=stats, active_actions_or_nla=actions,
                  drivers=len(drivers), invalid_drivers=[], muted_drivers=[(k,d.data_path) for k,d in drivers if d.mute],
                  linked_data_blocks=linked, library_records=[lib.filepath for lib in bpy.data.libraries],
                  missing_file_images=missing,
                  frames=frames, skipped_viewport_modifiers=a.skip_mod, pairs=a.pair, intersections=[],
                  limits="BASE MESH weights; evaluated VIEWPORT triangles, world space, requested pairs only. "
                         "No penetration depth, containment, self-contact, subframes or visual QA. "
                         "Library and non-packed FILE image inventory is file-wide.")
    if a.inventory:
        report["mesh_inventory"] = {
            o.name: [dict(name=m.name, type=m.type, viewport=m.show_viewport, render=m.show_render)
                     for m in o.modifiers] for o in objects.values() if o.type == 'MESH'}
    bad_seen = set()
    for frame in frames:
        sc.frame_set(frame)
        if sc.frame_current != frame:
            raise ValueError(f"帧 {frame} 超出范围")
        bpy.context.view_layer.update()
        for name, fc in drivers:
            key = name, fc.data_path, fc.array_index
            if key not in bad_seen and (not fc.is_valid or not fc.driver.is_valid):
                report["invalid_drivers"].append(dict(first_frame=frame, owner=name, path=fc.data_path, index=fc.array_index))
                bad_seen.add(key)
        if a.pair:
            dg = bpy.context.evaluated_depsgraph_get()
            trees = {}
            for x, y in a.pair:
                for name in (x, y):
                    if name not in trees:
                        trees[name] = surface(objects[name], dg)
                report["intersections"].append(dict(frame=frame, a=x, b=y,
                                                     triangle_pairs=len(trees[x].overlap(trees[y]))))
    flags = []
    if not stats['rigs'] or not stats['weighted_meshes']:
        flags.append('no_in_scope_rig_or_weighted_mesh')
    for key in ('vertices_without_deform_weight', 'missing_armature_targets', 'external_rigs'):
        if stats[key]:
            flags.append(key)
    for key in ('active_actions_or_nla','invalid_drivers','missing_file_images','linked_data_blocks'):
        if report[key]:
            flags.append(key)
    report['release_flags'] = flags
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open('x', encoding='utf-8') as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2)
    print("AUDIT", a.out, "meshes", stats['meshes'], "drivers", len(drivers), "flags", flags)
    if a.release and flags:
        raise RuntimeError(f"请复核报告中的发布问题 {flags}")


if __name__ == "__main__":
    main()
