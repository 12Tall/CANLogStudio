# CAN Log Studio

轻量、完全离线的 CAN 总线日志转换桌面工具（Windows 10/11 x64、Linux x64）。

* Vector **BLF ⇄ ASC** 互转，BLF/ASC → **CSV**
* CAN 2.0A/2.0B、CAN FD（BRS/ESI）、J1939 原始报文、远程帧、错误帧、多通道、Rx/Tx
* 保留源日志时间基准（报文间隔、起始时间），筛选也不重置时间
* 批量转换、拖拽文件/目录、后台处理、进度与取消、同名自动编号
* 按 CAN ID（十六进制、区间、标准/扩展）、通道、时间范围筛选
* ASCII 调试日志提取（P1）：按通道/ID/方向分组拼接为 TXT，带 HEX/ASCII 预览
* 浅色/深色主题，中文界面；数据只在本机处理，不联网

设计细节与格式限制见 [docs/DESIGN.md](docs/DESIGN.md)。

## 下载

到 GitHub **Releases** 下载（main 分支每次构建成功后自动发布），或在 **Actions → Build and test** 运行结果中下载构建产物：

| 文件 | 说明 |
|---|---|
| `CANLogStudio-windows-x64.exe` | Windows 单文件版 |
| `CANLogStudio-windows-x64-standalone.zip` | Windows 目录版（排查 Qt 插件/运行库问题时使用） |
| `CANLogStudio-linux-x64` | Linux 单文件版（`chmod +x` 后运行） |
| `CANLogStudio-linux-x64-standalone.tar.gz` | Linux 目录版 |

无需安装 Python。Linux 桌面需要常见的 X11/Wayland 运行库（如 `libxkbcommon-x11-0`、`libxcb-cursor0`、`libegl1`）。

## 使用

1. 将 `.blf` / `.asc` 文件或文件夹拖入窗口（或用“添加文件 / 添加目录”）。
2. 选择输出格式、输出目录（源文件目录或自定义）和同名策略。
3. 需要时打开“筛选”；转换 TXT 时设置 ASCII 分组（可用“扫描分组 / 预览…”）。
4. 点击“开始转换”。双击列表行查看该文件的详细结果；日志可复制或导出。

### 筛选语法
* CAN ID：`123, 18FEF100x, 100-1FF, 7DFs`（十六进制；`x` 仅扩展帧，`s` 仅标准帧）
* 通道：`1, 2`（与文件中的通道编号一致）
* 时间：相对源日志测量起点的秒数

### 命令行（无界面）
```
CANLogStudio --convert 日志目录或文件... --to asc|blf|csv|txt [--out 目录]
             [--conflict rename|skip|overwrite] [--ids "..."] [--channels "1,2"]
             [--t-start 秒] [--t-end 秒] [--frames any|std|ext] [--csv-bom]
             [--groups "1:0EA80000x:Rx"] [--pad none|00|ff|both] [--raw] [--timestamps]
```
有文件失败时返回码为 1。

## 开发

需要 Python 3.12（3.11–3.13 均可）。

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python main.py                       # 启动界面
QT_QPA_PLATFORM=offscreen pytest     # 运行测试（Windows 下直接 pytest）
```

真实样本不入库：把 `261213EVCC第一次.blf` 放到 `tests/data/` 后，`tests/test_real_sample.py` 会自动对需求第九章的数值做回归。

### 打包
```bash
pip install -r requirements-build.txt
./build_linux.sh          # Linux：build/standalone/CANLogStudio.dist/ 与 build/onefile/CANLogStudio
build_windows.bat         # Windows（需 Visual Studio 2022 C++ 生成工具）
python scripts/smoke_test.py build/onefile/CANLogStudio --gui   # 用打包后的程序跑回归
```

### CI（GitHub Actions）
`.github/workflows/build.yml`：
1. **test**：Ubuntu 22.04 与 Windows 上运行全部 pytest（含 offscreen GUI 测试）。
2. **build**：分别在 Windows / Linux 上用 Nuitka 构建 standalone 与 onefile，并对两者运行 `scripts/smoke_test.py`（转换、ASCII 提取、坏文件、中日文路径、GUI 启动）。
3. **release**：main 分支构建成功后自动发布 `v<版本号>` Release（版本号取自 `core/__init__.py` 的 `__version__`），附带全部产物与 SHA256；同版本再次构建会更新附件，发布新版本时先修改 `__version__`。

## 目录结构
```
main.py                 入口（GUI / CLI）
core/                   转换核心（无 Qt 依赖）
ui/                     PySide6 界面
workers/                后台转换线程
utils/                  配置、日志、国际化
resources/              图标、样式表
tests/                  pytest 测试与合成样本
scripts/                冒烟测试、许可证收集、图标生成
build_windows.bat / build_linux.sh
```

## 许可证
第三方组件（PySide6/Qt、python-can 为 LGPL-3.0 等）见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。打包产物在 `LICENSES/` 目录中附带许可证全文。本项目自身的许可证由项目所有者确定。
