# 场景预算与版本复测

在加密造型前、绑定完成后和交付前分别留一份 [scene_budget.py](../scripts/scene_budget.py) 报告。先量同一机位、同一姿态下的变化，再决定要改几何、缓存还是渲染。按实际目标机器和交付画幅选取可接受的版本作基线。没有通用的合格面数。

## 运行

在项目根目录使用 PowerShell，按实际位置设置 Blender、技能目录和工程文件。下例假定 `blender` 在 PATH 中，环境变量 `ANIME_CHARACTER_3D` 指向技能目录。脚本在独立后台进程运行，默认只读打开时的场景和帧，写一份新 JSON，不保存工程。使用 Blender 5.3.1 测试。

```powershell
$bl = (Get-Command blender -CommandType Application).Source
$tool = Join-Path $env:ANIME_CHARACTER_3D 'scripts/scene_budget.py'
$bg = @('-b','--factory-startup','--disable-autoexec')
$run = Join-Path 'checks' (Get-Date -Format 'yyyyMMdd_HHmmss_fff')
$prev = Join-Path $run 'before.json'
$next = Join-Path $run 'after.json'

& $bl @bg '.\model_v01.blend' --python-exit-code 1 -P $tool -- --out $prev
if ($LASTEXITCODE) { throw '基线检查失败，请查看 Blender 日志' }
& $bl @bg '.\model_v02.blend' --python-exit-code 1 -P $tool -- --out $next --baseline $prev
if ($LASTEXITCODE) { throw '复测失败，请查看本次报告与日志' }
$r = Get-Content -LiteralPath $next -Encoding UTF8 -Raw | ConvertFrom-Json
$r.comparison.changed_context
$r.comparison.delta
$r.warnings
$r.top_geometry | Select-Object -First 5
```

只查一个版本时运行首条 Blender 命令即可。`comparison.delta` 是本次 `stats` 减去基线。对比前先核对角色、镜头、动作、帧、可见性和缓存。Blender 版本、渲染设置、视图层或硬件等已知条件有变化时查看 `changed_context`。启用 `--disable-autoexec` 后依赖自定义脚本的驱动可能无法求值，检查日志并单独核实来源。报告含文件名、对象名和机器信息，对外分享前先脱敏。

## 如何读数

| 先发现的现象 | 复查哪一项 |
| --- | --- |
| 文件突然变大 | `stats.blend_bytes` 是已保存工程体积，受压缩、打包、缓存影响。`base_polygons` 按当前场景中的网格对象累加，含隐藏对象。`unique_base_polygons` 对共享网格只算一次。两者差距大时先看 `shared_meshes` 和 `shared_materials`。 |
| 视口或动作变慢 | `evaluated_polygons` 和 `evaluated_triangles` 按当前视图层依赖图中的可见网格累计，含显示的实例，不把曲线、毛发和体积转网格。`top_geometry` 按对象汇总三角面最多的前 20 项。查看 `modifier_types` 和 `viewport_render_differences`，确认细分级别和开关。最终渲染的求值成本可能不同。 |
| 发现很多相似小件 | `duplicate_geometry` 只列不同网格数据块中，本地顶点、边、面索引与顺序相同的候选。指纹不含变换、材质、UV、权重、形态键、法线、驱动和修改器。**禁止凭指纹自动合并或删除。** 逐件核对动画独立性和外观，确认适合共享后在新版本实验。 |
| 动作不稳定或跳帧变慢 | `simulations` 记录布料、软体、粒子、刚体、动态绘画、流体域和节点模拟线索。`baked_flag` 为假或未知的项计入 `simulation_candidates`。节点组可能只含未接入的模拟区。烘焙标记为真仍要检查缓存文件、预滚、完整帧段和版本匹配。 |
| 贴图或依赖可疑 | `textures` 和 `external_files` 覆盖整个文件。`image_bytes_estimate` 只把已加载或生成图按单个 RGBA 缓冲估算，未加载图片不强制解码。若 `images_unestimated` 非零，合计可能严重偏低。多级纹理、序列、UDIM、打包副本与显存另查。`external_bytes` 按路径统计可查普通文件，不递归目录。逐条确认缺失、未展开模式、序列后续帧和仅保留的库记录。 |
| 怀疑容量不足 | `hardware` 尽力记录 CPU、可用与总内存、报告所在磁盘余量和可选的本机 `nvidia-smi` 显存快照。空值表示未取得。另查缓存盘、成片盘和实际渲染进程峰值。`render_settings.cycles_device_requested` 仅记录工程设置，核实实际使用的设备。 |

## 可选小帧计时

选相机已就位、衣发或道具负担有代表性的有效帧。对两个版本都在 `--out` 参数后追加同一组 `--probe-frame 24 --size 256 --samples 1`，每次都用新报告路径。未烘焙的动态先在独立工作副本按顺序预滚并验证。跳到单帧无法代表连续模拟。

- `--size` 是长边像素，范围 16–1024，默认 256。`--samples` 范围 1–64，默认 1。沿用 Cycles、EEVEE 或 Workbench，后者沿用自身抗锯齿设置。只在内存调整测试画幅及采样，关闭合成、序列、边界裁切与渲染缓存，直接计时单帧渲染，不输出图片。
- `probe.seconds` 不含打开工程和跳帧，可能包含着色器编译。主报告仍统计打开时的帧。两次都计时且已检查的条件一致时才给出 `probe_seconds_delta`。同一设备重复几次，分清首次启动和后续速度，勿按像素数线性外推整片工时。
- `warnings` 提醒复核，缺图、模拟状态未知等要逐项排查。请求的小帧或基线失败会把原因写进 `errors` 后报错。参数错误、重复路径、文件无法打开或进程异常时可能没有新报告。检查退出码，不复用失败报告。

先针对最大变化做一项可逆调整，再同条件复测。降低视口细分、共享确定不需独立编辑的刚性小件、拆分镜头缓存时都应保留高质量源资产。最后用[固定倍率对照和结构检查](tools.md)核实脸、剪影、形变和衣发接触，并以交付画幅实测关键帧。
