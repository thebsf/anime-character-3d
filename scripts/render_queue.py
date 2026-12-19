"""Queue independent Blender proof frames. Run with Python; see references/queue.md."""
import argparse
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

SCRIPT = Path(__file__).resolve()


def render_one():
    """The only Blender-side entry point, in a fresh background process."""
    import bpy

    blend, output, number, samples, *region = sys.argv[sys.argv.index("--") + 1:]
    if not bpy.app.background or not bpy.data.filepath or not Path(blend).samefile(bpy.data.filepath):
        raise RuntimeError("Expected a background process with the requested .blend loaded")
    scene = bpy.context.scene
    scene.frame_set(int(number))
    if scene.frame_current != int(number) or not scene.camera:
        raise RuntimeError("Invalid frame or missing scene camera")
    r = scene.render
    r.use_compositing = r.use_sequencer = r.use_multiview = r.use_render_cache = False
    if hasattr(r, "use_auto_generate_texture_cache"):
        r.use_auto_generate_texture_cache = False
    r.use_border = r.use_crop_to_border = bool(region)
    if region:
        x0, y0, x1, y1 = map(float, region)
        r.border_min_x = r.border_min_y = 0
        r.border_max_x, r.border_max_y = x1, y1
        r.border_min_x, r.border_min_y = x0, y0
    if int(samples):
        if r.engine == "CYCLES":
            scene.cycles.samples = int(samples)
            actual = scene.cycles.samples
        elif r.engine.startswith("BLENDER_EEVEE"):
            scene.eevee.taa_render_samples = int(samples)
            actual = scene.eevee.taa_render_samples
        else:
            raise ValueError("--samples requires Cycles or EEVEE")
        if actual != int(samples):
            raise ValueError("Unsupported sample count for this engine")
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA"
    r.image_settings.color_depth = "8"
    r.use_file_extension = r.use_overwrite = r.use_stamp = False
    r.use_stamp_filename = r.use_stamp_note = False
    r.filepath = output
    print(f"Frame {number}, camera={scene.camera.name}, engine={r.engine}, "
          f"samples={samples if int(samples) else 'scene'}, crop={region or 'full'}", flush=True)
    if os.path.lexists(output) or "FINISHED" not in bpy.ops.render.render(write_still=True):
        raise RuntimeError(f"Cannot create new proof {output}")


def options():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--blender", required=True, type=Path, help="Path to the Blender executable")
    p.add_argument("--blend", required=True, type=Path)
    p.add_argument("--input", action="append", type=Path, default=[], help="Also fingerprint this file (repeatable)")
    p.add_argument("--out", required=True, type=Path)
    f = p.add_mutually_exclusive_group(required=True)
    f.add_argument("--frames", nargs="+", type=int)
    f.add_argument("--range", nargs=2, type=int, metavar=("FIRST", "LAST"))
    p.add_argument("--region", nargs=4, type=float, metavar=("X0", "Y0", "X1", "Y1"))
    p.add_argument("--samples", type=int)
    p.add_argument("--jobs", type=int, default=1, help="Maximum concurrent Blender processes")
    p.add_argument("--threads", type=int, default=min(8, os.cpu_count() or 1))
    p.add_argument("--ram-mib", type=int, default=4096, help="Estimated peak per process")
    p.add_argument("--vram-mib", type=int, default=2048, help="Estimated peak per process; 0 for CPU-only")
    p.add_argument("--reserve-ram-mib", type=int, default=2048)
    p.add_argument("--reserve-vram-mib", type=int, default=1024)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--resume", action="store_true")
    a = p.parse_args()
    a.blender = a.blender.expanduser().resolve(strict=True)
    a.blend = a.blend.expanduser().resolve(strict=True)
    a.input = [x.expanduser().resolve(strict=True) for x in a.input]
    a.out = a.out.expanduser().absolute()
    expected = "blender.exe" if os.name == "nt" else "blender"
    if a.blender.name.lower() != expected or not os.access(a.blender, os.X_OK):
        p.error(f"Provide a trusted {expected} executable")
    if a.blend.suffix.lower() != ".blend" or not all(x.is_file() for x in [a.blender, a.blend, *a.input]):
        p.error("Expected an existing .blend and regular input files")
    if min(a.jobs, a.threads, a.ram_mib, a.samples if a.samples is not None else 1) < 1 or a.threads > 1024:
        p.error("Use positive jobs, threads (1..1024), RAM and samples")
    if min(a.vram_mib, a.reserve_ram_mib, a.reserve_vram_mib) < 0:
        p.error("Negative estimates or reserves")
    if a.region:
        x0, y0, x1, y1 = a.region
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            p.error("Region must have positive area within [0,1]")
    if any(abs(n) > 1048574 for n in (a.frames or a.range)):
        p.error("Frame out of Blender bounds")
    if a.range:
        a.frames = list(range(a.range[0], a.range[1] + 1))
    if not a.frames or len(set(a.frames)) != len(a.frames):
        p.error("Use distinct frames or an ascending inclusive range")
    if not a.resume and os.path.lexists(a.out):
        p.error("Output already exists. Use --resume only for the same queue")
    return a


def free_ram():
    if os.name == "nt":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                        ("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                        ("unused", ctypes.c_uint64 * 5)]

        info = MemoryStatus()
        info.length = ctypes.sizeof(info)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
            return info.available // (1024 * 1024)
    elif sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
        except (OSError, ValueError):
            pass
    return None


def free_vram():
    if os.name == "nt":
        smi = Path(os.environ["SystemRoot"]) / "System32" / "nvidia-smi.exe"
    else:
        smi = shutil.which("nvidia-smi")
    if smi and Path(smi).is_file():
        try:
            result = subprocess.check_output(
                [smi, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                stderr=subprocess.DEVNULL, timeout=3)
            return min(map(int, result.splitlines()))
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return None


def capacity(a):
    ram, vram = free_ram(), free_vram() if a.vram_mib else None
    # Reserve estimates even for running children; their peak may still lie ahead.
    cap = min(a.jobs, max(1, (os.cpu_count() or 1) // a.threads))
    for available, reserve, peak in [(ram, a.reserve_ram_mib, a.ram_mib), (vram, a.reserve_vram_mib, a.vram_mib)]:
        if peak:
            cap = min(cap, 1 if available is None else max(0, available - reserve) // peak)
    return dict(limit=cap, free_ram_mib=ram, free_vram_mib=vram)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def command(a, frame, target):
    return [str(a.blender), "-b", "--factory-startup", "--disable-autoexec", str(a.blend),
            "-t", str(a.threads), "--python-exit-code", "1", "-P", str(SCRIPT), "--",
            str(a.blend), str(target), str(frame), str(a.samples or 0), *map(str, a.region or [])]


def image(folder, frame):
    return folder / f"frame_{frame:06d}.png"


def save(path, data):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, ensure_ascii=False, indent=2)
    os.replace(tmp.name, path)


def missing_frames(a, completed):
    todo = deque()
    for frame in a.frames:
        path = image(a.out, frame)
        if not os.path.lexists(path):
            completed.pop(str(frame), None)
            todo.append(frame)
        elif path.is_symlink() or not path.is_file() or completed.get(str(frame)) != digest(path):
            raise ValueError(f"Untracked or changed image. Preserve it separately before resuming: {path}")
    return todo


def run(a):
    manifest = a.out / "manifest.json"
    files = [a.blend, a.blender, SCRIPT, *sorted(set(a.input))]

    def stamps():
        return [(s.st_size, s.st_mtime_ns) for s in map(Path.stat, files)]

    before = stamps()
    signature = dict(files=[dict(path=str(x), sha256=digest(x)) for x in files],
                     frames=a.frames, threads=a.threads, samples=a.samples, region=a.region)
    data = dict(signature=signature, completed={}, failures={})
    if a.resume:
        if manifest.is_symlink():
            raise ValueError("Expected a local manifest")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if data["signature"] != signature:
            raise ValueError("Inputs, render settings or frame list changed. Use a new --out")
    completed = data["completed"]
    todo = missing_frames(a, completed)
    if stamps() != before:
        raise ValueError("Input changed during preflight")
    if a.dry_run:
        info = capacity(a)
        first = command(a, todo[0], image(a.out / "attempt_example", todo[0])) if todo else None
        print(json.dumps(dict(resources=info, pending=list(todo), first_argv=first)))
        return int(bool(todo) and not info["limit"])
    print(f"Verified {len(a.frames)-len(todo)}, pending {len(todo)}")
    if not todo:
        return 0

    attempt = Path(tempfile.mkdtemp(prefix="attempt_", dir=a.out))
    active = {}
    failures = data["failures"] = {}
    data.pop("error", None)
    save(manifest, data)
    next_probe = 0
    try:
        while todo or active:
            if stamps() != before:
                raise ValueError("Inputs changed during rendering. Use a new --out")
            for frame, process in list(active.items()):
                code = process.poll()
                if code is None:
                    continue
                del active[frame]
                next_probe = 0
                src, dst = image(attempt, frame), image(a.out, frame)
                if code or not valid_png(src):
                    failures[str(frame)] = dict(exit_code=code, log=str(src.with_suffix(".log")))
                    print(f"Failed frame {frame}: {failures[str(frame)]}", file=sys.stderr)
                else:
                    # Record first. An interruption before publication leaves a missing frame.
                    completed[str(frame)] = digest(src)
                save(manifest, data)
                if str(frame) in failures:
                    continue
                if os.name == "nt":
                    src.rename(dst)  # Windows refuses existing destinations.
                else:
                    os.link(src, dst)
                    src.unlink()
                print(f"Saved {dst.name}", flush=True)
            if todo and not failures and len(active) < a.jobs and time.monotonic() >= next_probe:
                info = capacity(a)
                if len(active) < info["limit"]:
                    frame = todo.popleft()
                    target = image(attempt, frame)
                    print(f"Starting {frame}, active={len(active)+1}, {info}", flush=True)
                    with target.with_suffix(".log").open("xb") as log:
                        active[frame] = subprocess.Popen(command(a, frame, target), stdout=log, stderr=subprocess.STDOUT)
                elif not active:
                    raise RuntimeError(f"Insufficient headroom: {info}. Free resources and resume")
                else:
                    next_probe = time.monotonic() + 2
            if not active:
                break
            time.sleep(0.25)
        missing = missing_frames(a, completed)
        if stamps() != before or (missing and not failures):
            raise ValueError("Inputs or outputs changed during rendering. Check files before resuming")
    except (OSError, RuntimeError, ValueError, KeyboardInterrupt) as error:
        data["error"] = str(error) or "Interrupted"
        save(manifest, data)
        raise
    finally:
        for process in active.values():
            if process.poll() is None:
                process.kill()
            process.wait()
    print(f"Completed {len(completed)}/{len(a.frames)}, failures {len(failures)}, pending {len(todo)}")
    return int(bool(failures or todo))


def valid_png(path):
    if not path.is_file() or path.stat().st_size < 45:
        return False
    with path.open("rb") as f:
        header = f.read(16)
        f.seek(-12, os.SEEK_END)
        return header == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" and f.read() == b"\0\0\0\0IEND\xaeB\x60\x82"


def main():
    a = options()
    if a.dry_run:
        return run(a)
    if not a.resume:
        a.out.mkdir(parents=True)
    # Released by the OS even on abnormal exit. Never remove a live lock file.
    with (a.out / "queue.lock").open("r+b" if a.resume else "x+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError(f"Cannot lock queue. Check for another writer: {error}") from error
        return run(a)


if __name__ == "__main__":
    if "bpy" in sys.modules:
        render_one()
    else:
        try:
            sys.exit(main())
        except KeyboardInterrupt:
            sys.exit(130)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
            sys.exit(f"Queue stopped: {error}")
