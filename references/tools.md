# 在 Blender 中复核和发布

六个工具仅需 Blender 和 Python 标准库。本页介绍 `loft.py`、`proof_views.py` 和 `audit.py`。另见[关键点](landmarks.md)、[资源](budget.md)与[渲染队列](queue.md)。这里给出已在 Windows 和 Blender 5.3.1 使用的 PowerShell 调用。换机器先定位 Blender 和技能根目录，换角色替换示例参数。路径有空格或中文时直接传参数，检查 `$LASTEXITCODE`，发生错误不要沿用旧输出。

## 工作目录和参数

在自己的项目目录启动。示例假设 Blender 已加入 PATH，技能安装在用户目录下。先按实际工程替换文件名、集合名、网格名和帧号。

```powershell
$bl = (Get-Command blender).Source
$tools = Join-Path $HOME '.agents/skills/anime-character-3d/scripts'
$lib = (Resolve-Path './character.blend').Path
$work = (Resolve-Path './animation.blend').Path
$coll = 'CHR_Character'
$out = Join-Path $PWD ('checks/' + (Get-Date -Format 'yyyyMMdd_HHmmss_fff'))
$bg = @('-b','--factory-startup','--disable-autoexec')
```

先用 `--disable-autoexec` 读取工程，避免自动执行内嵌脚本。依赖自定义 Python 驱动的工程可能无法完整求值，查日志和依赖来源，不能把受限运行的报错直接判为模型错误。测试脚本放在 `-P` 后，打开的工程应放在 `-P` 前。新模型的建模脚本可从空场景开始，逐步构造、检查、另存，首次运行先在副本中确认输出路径。

## 从正侧轮廓起形

在自己的 Blender 建模脚本中导入 [loft.py](../scripts/loft.py)。`rows` 中每行是同一高度的 `(z, 半宽, 前缘 y, 后缘 y[, 中心 x])`，Z 朝上，前方是 −Y，高度严格单调，半宽大于零。图纸向下的像素纵坐标先换成 `(地面行号 − 当前行号) × 比例`。前后缘用同一个侧视基准。以下数字只演示接口。

```python
import sys, bpy
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".agents/skills/anime-character-3d/scripts"))
from loft import loft
rows = [(0, .4, -.5, .3), (1, .8, -.72, .62), (2, .65, -.57, .53)]
v, f = loft(rows, sides=24, steps=4, caps=False)
mesh = bpy.data.meshes.new("Profile")
mesh.from_pydata(v, [], f)
mesh.update()
obj = bpy.data.objects.new(mesh.name, mesh)
bpy.context.collection.objects.link(obj)
```

每环由正前向 +X 排点，按高度做保形分段三次插值，`steps` 是每对相邻剖面间的分段数。`deform(x,y,z,angle)` 回调可增加局部体积，弧度 0 朝正前。详见脚本开头。默认端盖是多边面，接颈、接腿或要布线时用开口。回调后查自交和翻面。这是初始笼，需继续处理眼口环线、关节、蒙皮等。

## 相同倍率看轮廓

[proof_views.py](../scripts/proof_views.py) 按一组角度共用的正交跨度取景。0° 从 −Y 看，+90° 从 +X 看。小样优先试关键角度，再按交付分辨率提高采样。读回实际 PNG 并逐张检查。

```powershell
& $bl @bg $lib --python-exit-code 1 -P "$tools\proof_views.py" -- --out "$out\face" --collection $coll --focus 'Face' --angles 0 35 60 90 --frame 1 --size 768 --samples 8 --margin 1.25
if ($LASTEXITCODE) { throw '面部取景失败' }
& $bl @bg $work --python-exit-code 1 -P "$tools\proof_views.py" -- --out "$out\compare" --match "$out\face\views.json" --angles 0 35 60 90 --frame 1 --size 768 --samples 8
if ($LASTEXITCODE) { throw '对照渲染失败' }
```

- `--focus` 是精确网格对象名。只传 `--collection` 可拍全身。两者只控制构图，其他对象仍可遮挡。不要让场景地板决定取景。`--match` 与上述两个选项互斥，复用旧中心、距离和倍率，角度、画幅尺寸、动作时刻、单位、姿势、光色仍需自行对齐。名称用直引号包住。输出目录必须全新。
- `--match` 锁定世界坐标。若角色行礼或迈步后脸已出框，先用 `--focus` 重新取该动作的构图，对比新旧模型的同一姿态时再锁定。几何一致但一张图偏软时核对采样与降噪。
- 默认保留工程渲染器、材质和灯光，禁用合成器、序列编辑器与原来的文件输出。依赖后期描线的镜头要另看最终合成。按求值网格包围盒取景，曲线、实例、仅渲染变形和动态模糊可能出界，可增大 `--margin`。脸部特写可裁到发梢，完整轮廓另拍。模型若只含库数据，先追加到带正确灯光和单位的检查工程。

## 先看结构，再选测试部件

[audit.py](../scripts/audit.py) 提供打开工程和空场景追加两种模式，均需新 JSON 路径。

```powershell
& $bl @bg $work --python-exit-code 1 -P "$tools\audit.py" -- --collection $coll --inventory --out "$out\work.json"
if ($LASTEXITCODE) { throw '工作工程读取失败' }
& $bl @bg $work --python-exit-code 1 -P "$tools\audit.py" -- --collection $coll --frames 1 9 10 11 12 13 14 15 38 95 121 --pair 'Iris.L' 'Sclera.L' --out "$out\eye.json"
if ($LASTEXITCODE) { throw '眼部测试失败' }
& $bl @bg --python-exit-code 1 -P "$tools\audit.py" -- --append $lib --collection $coll --unit-scale 1.0 --release --out "$out\release.json"
if ($LASTEXITCODE) { throw '需复核发布报告或 Blender 日志' }
```

- `--inventory` 输出网格名和修改器。`--frames` 接整数列表，也可改用 `--range 1 121` 含首尾，默认只测当前帧。未烘焙的模拟要从预滚帧顺序求解。可重复 `--pair 'A' 'B'`，两者都须是范围内的不同网格。跨角色与道具时取消集合限制，注意全场景统计也会随之扩大。
- 默认采用视口求值结果。用 `--skip-mod '对象' '具体修改器'` 在内存中排除核实过的描边壳或实体双面辅助，可重复。不要按类型全关，鞋底厚度、变形笼和必要节点也可能使用同类修改器。对比视口与渲染的细分、可见性和修改器差异。
- `intersections` 为变形后统一世界坐标的 BVH 三角面相交对数。非零需定位接触部位和帧，结合预期接缝判读，**不自动令发布检查失败**。零不排除完全包含、近距离闪烁、自交、帧间穿越或未选部件。没有传 `--pair` 时根本没有做碰撞检查。
- `--release` 用于期望自包含且采用骨骼顶点组蒙皮的中性资产。缺少范围内骨架或加权网格、空目标、外部骨架、部分顶点无有效变形骨权重、残留动作或 NLA、无效驱动、缺失单文件图片或链接数据会先写报告再以非零退出。动作工程、刻意混用包络或局部遮罩、原本需链接的资产先不用该开关，逐条解释 `release_flags`。
- 权重检查只覆盖启用渲染的骨架修改器所用基础网格和正权重变形组，不判断权重是否好看。驱动和动作覆盖对象、数据、形态键、材质及关联节点树。另查静音、被禁用表达式、错误父级和约束、无修改器散件、缓存、序列图、UDIM 和其他外部文件。图片及链接统计是整个打开的文件范围。`library_records` 可包含一次追加的来源记录，以 `linked_data_blocks` 判断是否有实际链接数据。`--unit-scale` 是接收场景的米/BU，不会自动缩放角色。

## 发布前实际试用

保留动作版。另存中性副本或先保存中性集合再添加示范动作。在副本中解除旧 Action 和 NLA，检查对象、形态键和节点树，勿一键清空动画数据误删驱动。清除旧缓存的激活状态并核对静置衣发。排除镜头相机、布景、临时挡片、测试道具，保留隐藏控制笼和必需依赖。按项目约定标记角色资产和版本。

空场景追加指定集合并核查报告。再在实际接收模板里切换眨眼和一个口型、拖腕、压膝、复位，重开测试副本，渲染侧脸和全身。确认接收工程的单位、色彩管理和帧率。复用动作按秒重定时，帧号相对起始帧缩放，重新计算二次运动。交付工程路径、控制说明、前后对照和已知边界。

## 局部复核与多帧锁定

```powershell
& $bl @bg $work --python-exit-code 1 -P "$tools\proof_views.py" -- --focus Face --frames 1 8 16 --angles 0 45 90 --size 800 --region .2 .1 .8 .9 --look gray --out "$out\gray"
& $bl @bg $work --python-exit-code 1 -P "$tools\proof_views.py" -- --match "$out\gray\views.json" --frames 1 8 16 --out "$out\color"
```

- 用准确网格名替换 Face。第一帧确定世界中心和正交倍率。整个动作共用一个框，人物走出画面可放大 `--margin` 或换取景对象。每次指定帧号，`--frame` 与 `--frames` 互斥。动力学需要先可靠烘焙。
- `--look scene` 默认使用场景引擎，`gray` 与 `material` 使用工作台灰色或材质显示色，后两种省略 `--samples`。必要时用可重复的 `--skip-mod "对象名" "修改器名"` 临时关闭指定描边壳，另出一组正常结果验证。工作台会受显示设置、透明片和反向壳影响。
- `--region` 为左下原点的 x0 y0 x1 y1，相对整幅画面取值 0 到 1。例中 800 方图裁成约 480 × 640，实际尺寸见各视图的 pixels。局部检查后看全幅。
- `--match` 读取世界中心、距离和倍率，同时默认沿用角度、尺寸和裁切。显式传入后三项时覆盖相应值。帧、外观和跳过的修改器需要另行指定。检查机位记录再叠图。
