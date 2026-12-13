# CAN Log Studio V1.0 设计说明

对应需求：《CAN Log Studio — 软件需求说明书 V1.1》。本文说明架构、关键决策、格式限制及需求覆盖情况。

## 1. 总体架构

```
main.py ── GUI（无参数） / 命令行 --convert（无界面，用于打包后自动回归）
 │
 ├─ ui/                PySide6 Qt Widgets
 │   ├─ main_window.py     侧边导航：文件转换 / 设置（预留 报文分析、DBC 解析）
 │   ├─ converter_page.py  工具栏、拖拽区、任务列表、输出/筛选/ASCII 设置、进度、日志
 │   ├─ ascii_preview.py   ASCII 分组扫描 + HEX/ASCII 预览（后台线程）
 │   ├─ settings_page.py   主题、语言（预留）、恢复默认、关于/许可证
 │   └─ theme.py           Fusion + 浅色/深色调色板 + resources/style.qss
 ├─ workers/convert_worker.py   QThread 后台顺序批处理，Signal 回传进度与结果
 ├─ core/              与 Qt 无关，可单独测试
 │   ├─ readers.py         BLF/ASC 流式读取（基于 python-can），统计未支持对象
 │   ├─ writers.py         ASC 写出（自实现，Vector 兼容）、BLF 写出（python-can）、CSV 写出
 │   ├─ message_filter.py  ID / 帧类型 / 通道 / 时间范围筛选
 │   ├─ ascii_extract.py   ASCII 调试日志分组、拼接、转义、填充清理
 │   └─ converter.py       单文件转换流水线、输出命名、临时文件提交、异常归类
 └─ utils/             config.py（QSettings）、logger.py（本地滚动日志）、i18n.py（翻译钩子）
```

数据流：`读取器（逐条） → 筛选 → 写出器 → 同目录临时文件 .xxx.part → writer 成功关闭后 os.replace 为正式文件`。
任何时刻内存中只有当前报文；ASCII 提取也按帧流式写出，不缓存整组数据。

## 2. 关键设计决策

### 2.1 时间基准（需求 3.1、3.3、9.2）
* 读取器输出的 `Message.timestamp` 是**相对测量起点的偏移秒数**，测量起点（墙钟时间）单独保存为无时区的 `datetime`。
  * BLF：起点取文件头 SYSTEMTIME；对 python-can 的 `BLFReader` 设 `start_timestamp=0`，使其直接产生偏移，避免在 ~1.8e9 的大浮点数上相加损失精度（1 ns 刻度可完整保留到 float 精度）。
  * ASC：用 `relative_timestamp=True` 读取时间列；起点从 `Begin Triggerblock`（无则 `date` 行）解析，按英文月份/星期解析，与系统区域无关。
* 写 ASC：`date` 与 `Begin Triggerblock` 写源文件起点，报文时间写相对起点偏移，**不会**把第一帧平移到 0，也不会在筛选后重置时间基准。
* 写 BLF：同样以偏移写入（1 ns 单位），关闭时把源起点写入文件头。
* 时区：BLF 和 ASC 都不记录时区，本工具始终把起点视为“文件本地时间”原样保留，不做时区换算（python-can 自带 ASCWriter 使用 `datetime.now()` 和本机时区，这正是我们自写 ASC 写出器的原因之一）。

### 2.2 为什么自写 ASC 写出器
python-can 4.6 的 `ASCWriter`：`date` 行写当前时间；`Begin Triggerblock` 以第一帧为起点；按本机时区格式化；日期格式受 locale 影响。这些都违反“沿用源日志时间基准”。自写写出器约 100 行，格式遵循 Vector ASC：
```
date Sun Dec 13 12:03:21.773 2026
base hex  timestamps absolute
internal events logged
// version 9.0.0
Begin Triggerblock Sun Dec 13 12:03:21.773 2026
   0.000000 Start of measurement
   0.000000 1  EA80000x        Rx   d 8 5B 30 30 3A 30 30 3A 30
   0.001000 1  7FF             Rx   r 4
   0.003000 1  ErrorFrame
   0.004000 CANFD   1 Rx        456                                  1 0 9 12 00 01 02 03 04 05 06 07 08 09 0A 0B        0    0     3000        0        0        0        0        0
End TriggerBlock
```
扩展帧 `x` 后缀；通道 1 起编号；CAN FD 行写 BRS/ESI、DLC 代码（十六进制）与实际数据长度；换行使用 CRLF。

### 2.3 未支持对象的统计（需求 3.5）
python-can 静默跳过不支持的 BLF 对象。`_BlfObjectCounter` 在同一次读取中遍历相同的解压数据、统计每种对象类型，因此能**准确**报告跳过数量（例如样本中的类型 115 对象 ×1）。ASC 读取时 python-can 不提供跳过行数，界面显示“数量未知”，不报告为 0。

### 2.4 进度
读取字节位置 / 文件大小，作为估算进度；无法获取时进度条切换为不确定模式，不虚构百分比。每 2000 帧检查一次取消标志并回报进度（界面端再节流到 10 Hz）。

### 2.5 输出文件与安全（需求 3.2、5）
* 默认原文件名 + 新扩展名；同名：自动编号 `name (1).asc`（默认）/ 跳过 / 覆盖。
* 输出与输入为同一文件时，“覆盖”直接报错；“自动编号”自动避开。原始文件只以只读方式打开。
* 先写同目录 `.name.xxxx.part`，writer 成功关闭后 `os.replace` 提交；失败或取消时删除临时文件，已完成文件保留。
* 异常分类：未知格式、文件损坏/截断、权限不足、磁盘空间不足（errno 28）、其他读写错误；单文件失败不影响后续文件。

### 2.6 筛选语法（需求 3.3）
* ID：十六进制，逗号/分号/空格分隔；`100-1FF` 区间；后缀 `x` 仅扩展帧、`s` 仅标准帧、无后缀两者皆可；另有帧类型下拉框。
* 通道：与文件一致的编号（CAN 1 = 1），例如 `1, 3-4`。
* 时间：相对源日志测量起点的秒数，闭区间。
* 错误帧没有有效 ID，只受通道/时间及“包含错误帧”开关控制。

### 2.7 CSV（需求 3.4）
列：`timestamp, relative_time_s, channel, arbitration_id, is_extended_id, direction, dlc, data_length, data, is_fd, bitrate_switch, error_state_indicator, is_remote_frame, is_error_frame`
* `timestamp`：起点 + 偏移，`YYYY-MM-DD HH:MM:SS.ffffff`，文件本地时间，无时区；无起点时留空。
* `relative_time_s`：相对测量起点秒数，9 位小数。
* ID：`0x` + 十六进制（标准帧 3 位、扩展帧 8 位）；DATA：空格分隔的大写十六进制；布尔值 0/1。
* UTF-8，可选 BOM；CRLF 行尾。

### 2.8 ASCII 调试日志（需求 3.6，P1）
* 分组键：（通道, ID, 标准/扩展, 方向），永不跨组拼接；同组按源顺序拼接实际数据长度。
* 默认保留全部字节；可选“去除每帧末尾 00 / FF / 两者”，规则在界面和日志中明示，只影响 TXT。
* 文本模式：CR、LF、TAB 原样保留，其余不可打印字节转义为 `\xHH`，反斜杠写为 `\\`，可逆（`unescape_text`）。原始二进制模式输出 `.bin`。
* 可选时间戳标注：每行前加该行首字节所在帧的偏移时间；跨帧的 CRLF 视为一个换行。
* 不推测设备分包协议。输出文件名 `源名_CAN1_0EA80000x_Rx.txt`，界面明确标注“不是 Vector ASC”。

### 2.9 界面
* 侧边导航（文件转换、设置），Fusion 风格 + 浅色/深色/跟随系统；Qt6 默认高 DPI。
* 偏好（输出格式、目录、同名策略、BOM、主题、窗口大小、上次目录）保存在 QSettings（INI），可一键恢复默认。
* 所有界面文本经 `utils.i18n.tr()`，后续添加英文/日文目录即可。

### 2.10 打包（需求 7）
Nuitka 4.4 + `pyside6` 插件；先 standalone 再 onefile，两者都用打包后的程序跑同一套 CLI 回归（`scripts/smoke_test.py`），并以 offscreen 方式启动 GUI 冒烟。使用 `PySide6-Essentials`（不含 WebEngine 等大模块）。Linux 在 ubuntu-22.04 上构建，以兼容较旧 glibc。

## 3. 格式限制（须告知用户）
| 项目 | 限制 |
|---|---|
| ASC 时间 | 6 位小数（1 μs）；BLF 1 ns 精度会四舍五入到 μs |
| 文件起始时间 | BLF SYSTEMTIME 与 ASC 头部均只到毫秒，且无时区 |
| BLF 写出 | 报文时间 1 ns 单位；只写 CAN_MESSAGE / CAN_FD_MESSAGE / CAN_ERROR_EXT |
| 错误帧 | 只保留“这是错误帧”、通道与时间；错误码、位置等细节不保留 |
| CAN FD | ASC 中位时序、CRC、帧时长写 0（源信息不可得） |
| 非 CAN 对象 | 类型 115 等 python-can 不支持的对象不转换，按类型计数报告 |
| ASC 读取 | 注释、统计、J1939 TP 等非报文行被忽略且数量未知；`timestamps relative` 文件会给出警告 |
| CSV | 本工具定义的格式，不承诺兼容第三方；V1.0 不支持 CSV 导入 |

## 4. 需求覆盖与验证
| 需求 | 实现 | 自动化验证 |
|---|---|---|
| BLF→ASC / ASC→BLF / →CSV | core/converter.py, writers.py | test_converter.py |
| 标准/扩展/FD/远程/错误/Tx/多通道 | readers.py, writers.py | test_fd_remote_error_tx_multichannel_roundtrip |
| 9.1/9.2 样本回归（880 帧、通道、DLC、30.1602 s、类型 115） | — | 合成样本 tests/fixtures.py；真实样本 test_real_sample.py（放入 tests/data 后自动运行） |
| 9.3 ASCII 提取 538 帧 + 参考文本 | ascii_extract.py | test_ascii.py |
| 同名、跳过、覆盖、不覆盖源文件 | converter.py | test_converter.py |
| 取消清理临时文件、坏文件不影响后续 | converter.py, worker | test_cancel_*, test_corrupt_* |
| 中文/日文/空格路径 | — | test_unicode_and_space_paths；打包冒烟测试使用中日文临时目录 |
| GUI 批处理、去重、偏好保存 | ui/ | test_gui.py（offscreen） |
| 打包程序可运行并完成转换 | build_*.sh/bat | CI：standalone 与 onefile 各跑一次 smoke_test.py |

尚需人工完成（需求第八章）：CANoe/CANalyzer 读取验证、100 MB / 1 GB 以上样本的耗时与峰值内存、无 Python 的干净 Windows/Linux 机器上启动验证、真实样本及 CAN FD/Tx/远程帧/错误帧真实样本回归。

## 5. 后续扩展（V2.0）
`core/` 不依赖 Qt，报文预览/统计、DBC（cantools）、曲线（pyqtgraph）、J1939 解析、MF4 等可作为新页面和新 core 模块加入；`ConvertWorker` 可扩展为有限并发。
