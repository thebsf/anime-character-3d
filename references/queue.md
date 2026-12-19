# 独立帧渲染队列

用普通 Python 3.10+ 运行 [render_queue.py](../scripts/render_queue.py)，只需标准库和已安装的 Blender。适合**有相机、各帧可独立求值**的动作检查工程。每帧打开一个独立后台进程，按工程机位渲染。未烘焙的衣发、布料或其他依赖前帧的模拟，先从预滚帧顺序求解并固化缓存。即使队列只开一个进程，也不会在帧间保留模拟状态。

## 先看计划，再量单帧开销

在项目目录运行 PowerShell。`$py`、`$bl`、`$tools` 分别指向可信的 Python、Blender 可执行文件和本技能的 `scripts` 目录。替换工程名和帧号，选择能代表最重负载的动作。以下脚本用参数数组传路径，首次输出目录必须不存在。

```powershell
$q = Join-Path $tools 'render_queue.py'
$work = (Resolve-Path '.\shot.blend').Path
$base = @('--blender', $bl, '--blend', $work, '--threads', 4)
# 外链有变化也应重算，按需逐个加入
# $base += @('--input', '.\character.blend', '--input', '.\coat.png')
$probe = $base + @('--out', '.\check\probe_v01', '--frames', 18)
& $py $q @probe --dry-run
if ($LASTEXITCODE) { throw '检查输入和资源余量' }
& $py $q @probe
if ($LASTEXITCODE) { throw '单帧试渲失败' }
```

`--dry-run` 读取并校验输入，输出 JSON 中的资源快照、待算帧号和第一条 Blender 参数示例，不建目录、不启动 Blender。实际试渲时查看系统内存和显存峰值，确认相机、缓存、材质、画幅和耗时。低采样局部图的开销不能直接用来估计全图。

## 依余量启动

```powershell
$batch = $base + @('--out', '.\check\turn_v01', '--range', 1, 48,
                   '--jobs', 2, '--ram-mib', 4096, '--vram-mib', 2048,
                   '--reserve-ram-mib', 2048, '--reserve-vram-mib', 1024)
& $py $q @batch --dry-run
if ($LASTEXITCODE) { throw '暂不能启动' }
& $py $q @batch
if ($LASTEXITCODE) { throw '查看队列报告及逐帧日志' }
```

- `--range 1 48` 含首尾，可换成 `--frames 1 12 18 29 48` 指定无重复帧清单。每次启动前重新查询可用物理内存和可选显存。并发上限取 `--jobs`（默认 1）、逻辑 CPU 数与每进程线程数之比、各资源可容纳进程数中的最小值。`--threads` 默认取 8 与逻辑 CPU 数中的较小者。
- 上例内存和显存数字是脚本默认值，按单进程峰值调高并为系统留余量。容量按 `(当前可用 MiB − 预留 MiB) ÷ 单进程峰值 MiB` 向下取整，运行中的任务也计入上限。资源变紧时暂停添加任务，已有任务跑完仍放不下一个新进程就报错退出。估值不限制实际分配，不能保证不发生内存耗尽。
- Windows 读取系统物理内存，Linux 尝试读取 `MemAvailable`。显存取 `nvidia-smi` 报告的各卡空闲量最小值。需要的读数缺失时至多串行，其他已知预算仍生效。已确认纯 CPU 渲染时可传 `--vram-mib 0` 跳过显存检查。脚本不切换渲染设备，不按实时 CPU 或 GPU 利用率分配任务。
- 局部检查用新目录，在参数中加 `--region 0.25 0.25 0.75 0.75 --samples 8`。前四个数依次为左、下、右、上，左下角为原点，范围 0 到 1，示例裁出中央一半宽高。`--samples` 仅适用于 Cycles 和 EEVEE。不传这两项时渲染完整画幅，沿用工程采样。

## 断点续跑与验收

保留原参数，仍用同一帧清单。可以调整任务并发数、资源估值和预留量。先确认旧队列已退出，保留 `queue.lock`，操作系统会释放文件锁。

```powershell
& $py $q @batch --resume --dry-run
if ($LASTEXITCODE) { throw '检查签名、现有帧或可用资源' }
& $py $q @batch --resume
if ($LASTEXITCODE) { throw '仍有帧未完成' }
```

- `manifest.json` 记录工程、Blender 可执行文件、队列脚本及显式 `--input` 文件的路径和 SHA-256，连同帧清单、线程数、采样和裁剪参数共同核对。改变这些条件请用新目录。外部纹理、链接库和缓存需逐文件声明或固定版本，脚本不自动遍历引用，也不追踪驱动、系统配置等环境变化。渲染期间保持输入不变。
- 每次运行有独立 `attempt_*` 日志目录。仅在 Blender 正常退出、PNG 文件头尾通过检查后记录摘要并发布到队列根目录，如 `frame_000018.png`。续跑重新校验成图摘要，只补缺失帧。遇到被修改或无记录的同名文件会拒绝覆盖，先另存并移开冲突文件。保留失败现场，勿把临时目录里的图混进成片。
- 任一帧失败后停止派发，等待已启动任务结束，查看 `failures`、`error` 和对应 `.log`。退出码非零时检查未完成项。零退出只说明本次检查通过，仍需读图检查画面、连续运动、接触与穿插。
- 输出为 8 位 RGBA PNG 检查图。禁用自动脚本、合成、序列编辑和多视图，使用出厂启动设置。依赖自定义驱动、插件或后期描线的镜头须在可信的正式流程中另验。清单、日志及图片元数据可能含本地信息，公开前检查。
