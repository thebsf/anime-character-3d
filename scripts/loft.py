"""按原画量取的截面生成头颅、躯干或腿的初始笼。仅用 Python 标准库。

将本脚本所在目录加入 sys.path 后，在 Blender 里可这样试做一个带弧度的局部剖面。

    import bpy, math
    from loft import loft

    def contour(x, y, z, angle):
        bulge = max(0, math.cos(angle)) ** 8 * math.exp(-((z - 2.3) / .7) ** 2)
        return x, y - .12 * bulge, z

    rows = [(0, .54, -.5, .6), (2, 1, -.8, .9, .1), (4, .71, -.7, .8)]
    verts, faces = loft(rows, sides=24, steps=5, deform=contour)
    mesh = bpy.data.meshes.new("剖面笼")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(mesh.name, mesh)
    bpy.context.collection.objects.link(obj)
"""

from math import cos, isfinite, sin, tau


def _slopes(h, v):
    """PCHIP 节点导数。极值处置零，单调段取相邻割线斜率的加权调和平均。"""
    d = [(b - a) / step for a, b, step in zip(v, v[1:], h)]
    if len(d) == 1:
        return d * 2

    def end(a, b, p, q):
        m = ((2 * a + b) * p - a * q) / (a + b)
        if m * p <= 0:
            return 0.0
        return 3 * p if abs(m) > 3 * abs(p) else m

    result = [end(h[0], h[1], d[0], d[1])]
    for a, b, p, q in zip(h, h[1:], d, d[1:]):
        u, w = a + 2 * b, 2 * a + b
        result.append(0.0 if p * q <= 0 else (u + w) / (u / p + w / q))
    result.append(end(h[-1], h[-2], d[-1], d[-2]))
    return result


def _rings(rows, steps):
    z, *values = zip(*rows)
    h = [b - a for a, b in zip(z, z[1:])]
    slopes = [_slopes(h, v) for v in values]
    # 同比缩短有穿越风险的前后缘切线，保持每段三次 Bézier 控制点的前后顺序。
    front, back = slopes[1:3]
    for i, (_, _, f, b, _) in enumerate(rows):
        gap_rate = back[i] - front[i]
        reach = gap_rate * (h[i - 1] if i else 0) if gap_rate > 0 else (
            -gap_rate * (h[i] if i < len(h) else 0))
        if reach > 2 * (b - f):
            factor = 2 * (b - f) / reach
            front[i] *= factor
            back[i] *= factor

    for i, dz in enumerate(h):
        yield rows[i]
        for j in range(1, steps):
            t = j / steps
            s = t * t * (3 - 2 * t)
            a, b = dz * t * (1 - t) ** 2, -dz * t * t * (1 - t)
            yield (z[i] + dz * t, *(v[i] * (1 - s) + v[i + 1] * s
                                    + a * m[i] + b * m[i + 1] for v, m in zip(values, slopes)))
    yield rows[-1]


def loft(rows, *, sides=32, steps=4, caps=True, deform=None):
    """返回可传给 mesh.from_pydata 的 (vertices, faces)。坐标沿用输入单位。

    每行 (z, 半宽, 前缘 y, 后缘 y[, 中心 x])，中心 x 默认 0。Z 向上，正面朝 −Y。
    至少两行且高度严格递增或递减。半宽必须正，前缘小于后缘。尖端用小环收口。
    每段等分为 steps 份，每环 sides 点。从最低环的正前开始，沿 +X 方向绕行。
    侧面为朝外的四边面，caps=True 时两端各加一个多边面。需要接续布线时关闭。
    deform(x, y, z, angle) 逐点返回新坐标，角度为弧度，正前为 0。变形后另查
    翻面与自交。眼口、关节环线、权重和材质需另做。
    """
    for name, value, minimum in (("sides", sides, 3), ("steps", steps, 1)):
        if type(value) is not int or value < minimum:
            raise ValueError(f"{name} 应为不小于 {minimum} 的整数")
    data = []
    for i, row in enumerate(rows, 1):
        r = tuple(map(float, row))
        if len(r) not in (4, 5) or not all(map(isfinite, r)) or r[1] <= 0 or r[2] >= r[3]:
            raise ValueError(f"第 {i} 行应为有限数 (z, 正半宽, 前缘 y, 后缘 y[, 中心 x])，前缘须小于后缘")
        data.append(r if len(r) == 5 else (*r, 0.0))
    if len(data) < 2:
        raise ValueError("至少需要两道剖面")
    if data[0][0] > data[-1][0]:
        data.reverse()
    if any(p[0] >= q[0] for p, q in zip(data, data[1:])):
        raise ValueError("高度必须严格递增或递减")

    verts, faces = [], []
    for z, rx, front, back, cx in _rings(data, steps):
        start = len(verts)
        for j in range(sides):
            angle = tau * j / sides
            point = (cx + rx * sin(angle), front + (back - front) * (1 - cos(angle)) * .5, z)
            if deform is not None:
                point = tuple(map(float, deform(*point, angle)))
            if len(point) != 3 or not all(map(isfinite, point)):
                raise ValueError(f"环 {start // sides} 点 {j} 的坐标无效")
            verts.append(point)
            if start:
                k, n = start + j, start + (j + 1) % sides
                faces.append((k - sides, n - sides, n, k))
    if caps:
        faces.extend((tuple(reversed(range(sides))), tuple(range(len(verts) - sides, len(verts)))))
    return verts, faces
