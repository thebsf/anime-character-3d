# 二次元人物建模 · anime-character-3d

一个面向 **Codex + Blender** 的中文 Skill。从原画或已有粗模出发，制作能转头、眨眼、抓握和坐下的三维角色，并用固定机位对照和动作测试检查还原度。

适合日漫风角色、三渲二短片和可重复调用的角色库。仓库包含建模工作流程和六个 Python 工具。原画、角色模型和动画工程由使用者提供，单张图看不到的部分需要推断并复核。

## 安装

准备好 Codex、Git 和 Blender。独立运行关键点对照和渲染队列时另需 Python 3.10 或更高版本。脚本在 Windows 上用 Blender 5.3.1 测试过，不需要额外安装 Python 包。其他版本请先用工程副本试跑。

把仓库克隆到个人技能目录。已有同名技能时，请先确认来源，避免覆盖自己的修改。

~~~sh
git clone https://github.com/thebsf/anime-character-3d.git "$HOME/.agents/skills/anime-character-3d"
~~~

在 Codex 中打开角色项目，输入 `$anime-character-3d` 调用。如果列表尚未刷新，重启 Codex 后再试。Blender 没有加入 PATH 时，在请求里附上可执行文件的完整路径。

## 第一次使用

将设定图放进项目的 `refs/` 目录，告诉 Codex 角色需要完成什么动作。下面的文件名可直接替换。

**从原画建模**

> $anime-character-3d 参考 refs/front.png 和 refs/side.png 制作可动角色。角色需要低头翻书、抬头眨眼。先对照正脸和侧脸，再检查手指捏住和松开页角时的动作。交付可编辑的 Blender 工程、中性角色集合和检查图。

**评估粗模**

> $anime-character-3d 只评估 draft.glb。关闭贴图检查眼口、手指、书页和裙片，列出可保留、需重拓扑和需要重建的部分。不要修改原文件。

**局部返修**

> $anime-character-3d 修复 character.blend 转侧时鼻梁过重、半闭眼露白的问题。保持原有动作和控制名，另存新版本，在相同机位对比 0°、35°、60° 和 90°。

## 工作流程

| 阶段 | 重点 | 参考 |
| --- | --- | --- |
| 原画校准 | 区分透视与真实比例，记录左右差异和被遮挡区域 | [造型与三渲二](references/modeling.md) |
| 角色建模 | 头颈连续性、眼睑与虹膜、手脚轮廓、发束分段、服装层次 | [建模指引](SKILL.md) |
| 绑定与表演 | IK、关节修形、口型混合、手指接触和衣发跟随 | [绑定与动作检查](references/deformation.md) |
| 分阶段复核 | 原画校准、独立看图、局部返修、复测相邻角度 | [复核方法](references/review.md) |
| 复核与交付 | 同机位渲染、检查驱动、空场景追加中性集合 | [工具用法和发布检查](references/tools.md) |

## 单独运行工具

| 工具 | 输入 | 输出 |
| --- | --- | --- |
| [loft.py](scripts/loft.py) | 按高度量取的半宽、前后缘和中心偏移 | 可继续编辑的顶点和面，仍需处理眼口与关节布线 |
| [proof_views.py](scripts/proof_views.py) | Blender 工程、多帧、角度、局部区域和外观 | 同倍率 PNG 与可复用的 `views.json` 机位数据 |
| [audit.py](scripts/audit.py) | 工程或发布集合，可指定帧和网格对 | JSON 报告，记录骨架、权重、驱动、外部依赖和选定曲面相交情况 |
| [compare_landmarks.py](scripts/compare_landmarks.py) | [人工标记的原画、本版与可选旧版](references/landmarks.md) | 分视图 SVG 叠线与 JSON 偏差报告 |
| [scene_budget.py](scripts/scene_budget.py) | [场景、可选基线与试渲帧](references/budget.md) | 几何、实例与纹理统计，按需试渲计时 |
| [render_queue.py](scripts/render_queue.py) | [当前机位、帧清单与资源预算](references/queue.md) | 分帧 PNG，按记录补齐缺帧 |

在本仓库根目录运行以下命令。把 `character.blend` 换成自己的文件，输出使用新路径。

~~~sh
blender -b --factory-startup --disable-autoexec character.blend --python-exit-code 1 -P scripts/audit.py -- --inventory --out checks/inventory.json
~~~

在报告的 `mesh_inventory` 中找到面部网格的准确名称，将下例中的 `Face` 换成这个名字。

~~~sh
blender -b --factory-startup --disable-autoexec character.blend --python-exit-code 1 -P scripts/proof_views.py -- --focus Face --angles 0 35 60 90 --out checks/face
~~~

检查眼睑和嘴部时，下面的命令沿用上一组机位，裁取中央区域，输出三帧灰模。帧号按自己的动作替换。

~~~sh
blender -b --factory-startup --disable-autoexec character.blend --python-exit-code 1 -P scripts/proof_views.py -- --match checks/face/views.json --frames 1 8 16 --look gray --region .2 .1 .8 .9 --out checks/gray
~~~

上述命令都不会保存对原工程的修改。若工程依赖自定义 Python 驱动，请检查 Blender 日志，确认禁用自动执行后仍能正确求值。

## 如何判断结果

- 眨眼要看半闭的中间帧。全身缩略图很难看清眼睑穿插和鼻唇深度。
- `--release` 检查中性角色集合的结构。只有指定 `--pair` 才会计算对应网格的相交，结果需要结合画面判断。零相交不能排除完全包裹、帧间穿越或未检测部件的问题。
- 衣发缓存对应特定动作、帧率与碰撞对象。换动作、座椅或步幅后需要重新检查和求解。

各项制作方法的社区案例和 Blender 手册链接收录在对应的参考文档中。
