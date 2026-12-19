"""在同一标尺下核对手工标注的点、点间关系和轮廓。用法见 references/landmarks.md。"""

import argparse
import cmath
import json
import math
from bisect import bisect_right
from pathlib import Path
from xml.sax.saxutils import escape


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(items):
    obj = {}
    for key, value in items:
        require(key not in obj, f"重复字段 {key!r}")
        require(key.strip() and key.isprintable(), f"无效名称 {key!r}")
        obj[key] = value
    return obj


def fields(obj, required, optional=""):
    require(isinstance(obj, dict), "需要 JSON 对象")
    missing = set(required.split()) - obj.keys()
    extra = obj.keys() - set((required + " " + optional).split())
    require(not missing, f"缺少字段 {sorted(missing)}")
    require(not extra, f"未知字段 {sorted(extra)}")


def number(value):
    require(type(value) in (int, float) and math.isfinite(value), f"需要有限数值，收到 {value!r}")
    return float(value)


def point(value):
    require(isinstance(value, list) and len(value) == 2, f"需要 [x,y]，收到 {value!r}")
    return complex(*map(number, value))


def xy(z):
    return [z.real, z.imag]


def normalize(image):
    fields(image, "origin px_per_unit points", "roll_deg contours source")
    origin = point(image["origin"])
    scale = number(image["px_per_unit"])
    require(scale > 0, "px_per_unit 必须为正")
    rotation = cmath.rect(1, -math.radians(number(image.get("roll_deg", 0))))
    require(isinstance(image.get("source", ""), str), "source 应为字符串")

    def convert(p):
        z = (point(p) - origin) / scale * rotation
        require(cmath.isfinite(z), "校准后坐标溢出")
        return z

    points, curves = image["points"], image.get("contours", {})
    require(isinstance(points, dict) and points, "points 需要至少一个点")
    require(isinstance(curves, dict) and not curves.keys() & points.keys(), "contours 需为对象，线名不能与点重名")
    for name, line in curves.items():
        require(isinstance(line, list) and len(line) >= 2, f"{name} 需要至少两个顶点")
    return ({key: convert(p) for key, p in points.items()},
            {key: list(map(convert, line)) for key, line in curves.items()})


def segment(a, b):
    d = b - a
    require(abs(d) > 0, "测量线两端重合，无法计算方向")
    return dict(dx=d.real, dy=d.imag, length=abs(d), angle_deg=math.degrees(cmath.phase(d)),
                slope=None if abs(d.real) <= abs(d) * 1e-12 else d.imag / d.real)


def arc(line):
    s = [0.0]
    for a, b in zip(line, line[1:]):
        s.append(s[-1] + abs(b - a))
    knots = [v / s[-1] for v in s] if s[-1] else []
    require(knots and all(a < b for a, b in zip(knots, knots[1:])), "折线含重合或无效的相邻顶点")

    def at(t):
        i = min(bisect_right(knots, t), len(knots) - 1)
        u = (t - knots[i - 1]) / (knots[i] - knots[i - 1])
        return (1 - u) * line[i - 1] + u * line[i]

    return knots, at


def peak(reference, candidate):
    # 同一弧长比例区间内两点之差是线性的，距离最大值必可在端点取到。
    s, a = arc(reference)
    t, b = arc(candidate)
    where = max(sorted(set(s + t)), key=lambda u: abs(b(u) - a(u)))
    delta = b(where) - a(where)
    return dict(at=where, reference=xy(a(where)), position=xy(b(where)), delta=xy(delta), distance=abs(delta))


def compare(view, filename):
    fields(view, "unit tolerance reference current", "previous pairs angle_tolerance_deg uncertain")
    unit, pairs = view["unit"], view.get("pairs", [])
    require(isinstance(unit, str) and unit.strip() and unit.isprintable(), "unit 需要有效的标尺名称")
    require(isinstance(pairs, list), "pairs 应为数组")
    require(bool(pairs) == ("angle_tolerance_deg" in view), "有测量线时须同时指定 pairs 和 angle_tolerance_deg")
    limit, degrees = number(view["tolerance"]), number(view.get("angle_tolerance_deg", 0))
    require(limit >= 0 and 0 <= degrees <= 180, "长度容差需非负，角度容差需在 0 到 180 度之间")
    points, curves, calibration = {}, {}, {}
    for role in ("reference", "previous", "current"):
        if role in view:
            try:
                points[role], curves[role] = normalize(view[role])
            except ValueError as exc:
                raise ValueError(f"{role} / {exc}") from exc
            calibration[role] = {k: v for k, v in view[role].items() if k not in ("points", "contours")}
            for group, data in (("points", points), ("contours", curves)):
                diff = data[role].keys() ^ data["reference"].keys()
                require(not diff, f"{role}.{group} 与 reference 名单不符 {sorted(diff)}")
    uncertain = view.get("uncertain", {})
    names = points["reference"].keys() | curves["reference"].keys()
    require(isinstance(uncertain, dict) and uncertain.keys() <= names and
            all(isinstance(v, str) and v.strip() for v in uncertain.values()), "uncertain 应列出已知点或线及存疑原因")
    report = dict(svg=filename, unit=unit, tolerance=limit, calibration=calibration, uncertain=uncertain,
                  points={}, pairs=[], contours={}, exceeded=[], regressed=[])
    if pairs:
        report["angle_tolerance_deg"] = degrees
    candidates = [r for r in points if r != "reference"]

    def score(name, errors, threshold=limit):
        error = abs(errors["current"])
        result = dict(error=error)
        if error > threshold + 1e-12:
            report["exceeded"].append(name)
        if "previous" in errors:
            old = abs(errors["previous"])
            result.update(previous_error=old, change=error - old)
            if error - old > 1e-12:
                report["regressed"].append(name)
        return result

    for key, ref in points["reference"].items():
        row = {r: xy(p[key]) for r, p in points.items()}
        delta = {r: points[r][key] - ref for r in candidates}
        row.update({r + "_delta": xy(d) for r, d in delta.items()})
        row.update(score(key, {r: abs(d) for r, d in delta.items()}))
        report["points"][key] = row
    for pair in pairs:
        require(isinstance(pair, list) and len(pair) == 2 and
                all(isinstance(k, str) and k in points["reference"] for k in pair), f"测量线端点有误 {pair!r}")
        a, b = pair
        row = {r: segment(p[a], p[b]) for r, p in points.items()}
        row.update(points=pair, metrics={})
        for key in ("dx", "dy", "length", "angle_deg"):
            delta = {r: row[r][key] - row["reference"][key] for r in candidates}
            if key == "angle_deg":
                delta = {r: (d + 180) % 360 - 180 for r, d in delta.items()}
            metric = score(f"{a} → {b} / {key}", delta, degrees if key == "angle_deg" else limit)
            row["metrics"][key] = dict(metric, delta=delta)
        report["pairs"].append(row)
    for key, ref in curves["reference"].items():
        row = {r: peak(ref, curves[r][key]) for r in candidates}
        row.update(score(key, {r: row[r]["distance"] for r in candidates}))
        report["contours"][key] = row
    report["ok"] = not (report["exceeded"] or report["regressed"] or uncertain)
    return report, points, curves


def overlay(title, report, points, curves):
    """同一个视图内所有版本共享画布变换。"""
    coords = [z for data in points.values() for z in data.values()]
    coords += [z for data in curves.values() for line in data.values() for z in line]
    x, y = zip(*map(xy, coords))
    center = complex((min(x) + max(x)) / 2, (min(y) + max(y)) / 2)
    scale = 460 / max(max(x) - min(x), max(y) - min(y), 1e-8)
    require(cmath.isfinite(center) and math.isfinite(scale) and scale > 0, "图幅超出有效范围")

    def screen(z):
        return xy(complex(288, 330) + scale * (z - center))

    sections = [("点位", report["points"]), ("轮廓峰值", report["contours"]), ("测量线", report["pairs"])]
    h = max(600, 130 + sum(40 + 26 * len(rows) for _, rows in sections if rows))
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1040 {h}" width="1040" height="{h}">',
           '<rect width="100%" height="100%" fill="#fafafa"/>',
           '<g font-family="sans-serif" font-size="14" fill="#243243">',
           f'<text x="30" y="34" font-size="20">{escape(title[:32])}</text>',
           f'<text x="590" y="34">单位 {escape(report["unit"][:22])}　容差 {report["tolerance"]:.5g}</text>',
           '<rect x="28" y="76" width="520" height="508" rx="6" fill="white" stroke="#d1d8df"/>']
    styles = {"reference": ("原画", "#243243", 7, "none"),
              "previous": ("旧版", "#bd5210", 5, "8 4"),
              "current": ("新版", "#007875", 3, "none")}
    labels = []
    for i, role in enumerate(points):
        label, color, radius, dash = styles[role]
        svg.append(f'<text x="{30 + i * 130}" y="62" fill="{color}">● {label}</text>')
        svg.append(f'<g stroke="{color}" stroke-width="2" fill="none" stroke-linejoin="round">')
        for name, line in curves[role].items():
            coords = " ".join("%.2f,%.2f" % tuple(screen(p)) for p in line)
            svg.append(f'<polyline points="{coords}" stroke-dasharray="{dash}"><title>{escape(name)}</title></polyline>')
        for j, (name, p) in enumerate(points[role].items(), 1):
            x, y = screen(p)
            svg.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius}"><title>{label} {escape(name)}</title></circle>')
            if role == "reference":
                labels.append(f'<text x="{x+10:.2f}" y="{y-9:.2f}" stroke="white" stroke-width="3" '
                           f'paint-order="stroke" fill="{color}">{j}</text>')
        svg.append('</g>')
    svg.extend(labels)

    def columns(y, values):
        for x, val in zip((778, 854, 930, 1006), values):
            svg.append(f'<text text-anchor="end" x="{x}" y="{y}">{val}</text>')

    def display(v):
        return "—" if v is None else "0" if abs(v) <= 1e-12 else f"{v:.3g}"

    y = 42
    indices = {name: i for i, name in enumerate(report["points"], 1)}
    for label, rows in sections:
        if not rows:
            continue
        y += 40
        svg.append(f'<text x="590" y="{y}" font-weight="bold">{label}</text>')
        svg.append(f'<path d="M590 {y + 7}h416" stroke="#d1d8df"/>')
        if label == "测量线":
            columns(y, ("原长", "新长", "Δ长度", "Δ角度(°)"))
            for row in rows:
                y += 26
                a, b = row["points"]
                svg.append(f'<text x="590" y="{y}">{indices[a]} → {indices[b]}</text>')
                values = [row["reference"]["length"], row["current"]["length"],
                          *(row["metrics"][k]["delta"]["current"] for k in ("length", "angle_deg"))]
                columns(y, map(display, values))
            continue
        columns(y, ("Δx", "Δy", "旧偏差", "新偏差"))
        for name, row in rows.items():
            y += 26
            flag = "?" if name in report["uncertain"] else ""
            short = name if len(name) <= 7 else name[:6] + "…"
            prefix = str(indices[name]) + " " if name in indices else ""
            svg.append(f'<text x="590" y="{y}"><title>{escape(name)}</title>{prefix}{escape(short)}{flag}</text>')
            delta = row["current_delta"] if name in indices else row["current"]["delta"]
            columns(y, map(display, [*delta, row.get("previous_error"), row["error"]]))
    counts = [len(report[key]) for key in ("exceeded", "regressed", "uncertain")]
    svg.append(f'<text x="590" y="{h-30}">超差 {counts[0]}　退步 {counts[1]}　存疑 {counts[2]}　详见 report.json</text>')
    return "\n".join(svg + ["</g></svg>", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="UTF-8 JSON 标注")
    parser.add_argument("--out", type=Path, required=True, help="必须是新目录")
    parser.add_argument("--check", action="store_true", help="超差、退步或存疑时写报告后返回 1")
    args = parser.parse_args()
    try:
        data = json.loads(args.input.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
        fields(data, "views")
        require(isinstance(data["views"], dict) and data["views"], "views 需要至少一个视图")
        reports, files = {}, {}
        for i, (name, view) in enumerate(data["views"].items(), 1):
            filename = f"{i:02d}.svg"
            try:
                report, points, curves = compare(view, filename)
                reports[name] = report
                files[filename] = overlay(name, report, points, curves)
            except ValueError as exc:
                raise ValueError(f"{name} / {exc}") from exc
        ok = all(v["ok"] for v in reports.values())
        files["report.json"] = json.dumps(dict(ok=ok, views=reports), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        args.out.mkdir(parents=True, exist_ok=False)
        for name, content in files.items():
            with (args.out / name).open("x", encoding="utf-8") as f:
                f.write(content)
    except (OSError, ValueError, ArithmeticError, RecursionError) as exc:
        parser.error(str(exc))
    print(f"{len(reports)} 个视图，{'指标通过' if ok else '需复核'}，见 {args.out / 'report.json'}")
    return int(args.check and not ok)


if __name__ == "__main__":
    raise SystemExit(main())
