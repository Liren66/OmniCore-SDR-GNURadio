# OmniCore-SDR-GNURadio

[![Release](https://img.shields.io/github/v/release/Liren66/OmniCore-SDR-GNURadio?label=release&color=3f51b5)](https://github.com/Liren66/OmniCore-SDR-GNURadio/releases)
[![License](https://img.shields.io/badge/license-GPL--3.0--or--later-3f51b5)](LICENSE)
[![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-555)](#安装与快速上手)
[![GNU Radio](https://img.shields.io/badge/GNU%20Radio-3.9%20%7C%203.10-2e7d32)](#环境兼容性)
[![Python](https://img.shields.io/badge/Python-%E2%89%A5%203.8%20(64--bit)-3776ab)](#环境兼容性)

**OmniCore-SDR-GNURadio**（PyPI 包名 `omnicore-gr`）是 **OmniCoreSDR**（AD9361 + Zynq-7020 + CH32H417 USB 3.0 桥）的纯 Python GNU Radio 收发插件。工程直接通过 `ctypes` 调用 [OmniCore Host（OCH）](https://github.com/Liren66/OmniCore-SDR-Host) 公共 **C ABI 1** 共享库进行控制与高速 IQ 传输，支持项目的裸机固件以及处于 USB 模式的 [OmniCore-SDR-Linux](https://github.com/Liren66/OmniCore-SDR-Linux) 镜像。

相比 OCH 0.8+ 内置的 C++ SoapySDR 插件（`gr-soapy`），本插件定位如下：

- **免编译 `pip` 即装即用**：纯 Python + `ctypes`，不链接 `libgnuradio-runtime`，不会因 GNU Radio 小版本或 Boost 升级而需要重新编译，特别适合 Windows（radioconda）与多环境部署。
- **单板自动合并配置**：在同一流图中同时使用 `OmniCore Source` 和 `OmniCore Sink` 且指向同一序列号（或均留空）时，自动合并 `rx_mask`、`tx_mask` 并共用一个 USB 设备句柄，无需在设备参数中手动预设掩码。
- **原生覆盖 OCH 高级特性**：支持 **自动 4 档 Kaiser 抽取/插值 FIR**（压平低增益底噪并解锁 `520.834 kS/s` 低采样率）与自定义 `.ftr` 滤波器加载、全通道模式 `8-bit` / `12-bit` USB IQ、`122.88 MS/s` 单通道 `1R1T` 超频、`47 MHz – 6.2 GHz` 扩展内部本振、`tx_time` / `tx_sob` / `tx_eob` 硬件定时突发发射、定时/定长接收、标准 PMT `command` 消息端口（兼容 dict 与 `(key . value)` pair）、10 MHz 参考/外部 LO/DC-IQ 校正控制、**UHSIF 自动时序校准**（`uhsif_train`）、**硬件快速跳频**（`hop_prepare`/`hop_arm`/`hop_set_timing`/`hop_stop`）与 **多板同步**（`multi_sync`）。

---

## 实机运行效果

以下截图均在实机 **OmniCoreSDR**（`5.0 Gbit/s` USB 3.0）+ **OmniCore Host 1.0.2** + **Ubuntu 24.04 / GNU Radio 3.10.9.2** 环境下直接运行 `examples/` 中对应的 `.grc` 流图实时截取：

<table>
<tr>
<td width="50%" valign="top"><img src="docs/images/live-dual-rx-fm.png" alt="双通道 20 MS/s 同步接收 FM 广播频段实测频谱与基带波形"></td>
<td width="50%" valign="top"><img src="docs/images/live-wideband-24g.png" alt="2.4 GHz ISM 40 MS/s 宽带实时频谱、瀑布图与 PMT 消息端口调参"></td>
</tr>
<tr>
<td align="center"><sub><code>examples/rx_dual_channel.grc</code>：2R 双通道 20 MS/s 同步接收 88–108 MHz FM 频段</sub></td>
<td align="center"><sub><code>examples/rx_wideband_24g.grc</code>：40 MS/s 2.4 GHz 宽带频谱/瀑布图 + PMT <code>command</code> 调参</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img src="docs/images/live-fm-receiver.png" alt="WBFM 调频广播接收与 48 kHz 音频解调实测波形"></td>
<td width="50%" valign="top"><img src="docs/images/grc-editor-duplex.png" alt="GNU Radio Companion 3.10.9.2 中的 OmniCore Source 与 Sink 全双工流图"></td>
</tr>
<tr>
<td align="center"><sub><code>examples/fm_receiver.grc</code>：2.5 MS/s WBFM 调频广播接收与 48 kHz 实测解调波形</sub></td>
<td align="center"><sub><code>examples/duplex_loopback.grc</code>：GRC 3.10 中的全双工收发模块与 <code>command</code> 端口</sub></td>
</tr>
</table>

---

## 环境兼容性

| 组件 | 要求与支持范围 | 说明 |
| --- | --- | --- |
| **操作系统** | **Windows 10/11 x64** / **Linux x86_64** / **macOS 12+** | 与 OmniCore Host 保持一致，不支持 32 位系统 |
| **GNU Radio** | **3.10.x**（主力支持）、**3.9.x**（兼容） | 不支持 3.7（Python 2 / XML）及 GNU Radio 4.0（GR4 请使用 OCH `bindings/soapy`） |
| **Python** | **64 位 Python ≥ 3.8**（与 GNU Radio 同一解释器） | 启动时强制检查 64 位指针 |
| **Python 依赖** | `numpy` | 无其他第三方依赖；GRC 使用 GNU Radio 自带环境 |
| **OmniCore Host (OCH)** | **≥ 0.7.0（推荐 1.1.3+，ABI 1）** | 1.1.3 新增 `<= 61.44 MS/s` 自动 4 档 Kaiser 抽取/插值 FIR（压平低增益底噪并解锁 `520.834 kS/s` 低采样率）；1.1.2 扩展内部本振至 `47 MHz – 6.2 GHz`；1.1.0/1.1.1 支持全模式 8-bit IQ 与 122.88 MS/s `1R1T` 超频 |
| **板端固件** | **Zynq 固件 ≥ v2026.11.07（推荐 v2026.12.29+ / Linux v1.6.0+）** | `47 MHz – 6.2 GHz` 内部 LO 需 `v2026.12.26+`；全模式 8-bit 与 `122.88 MS/s` 超频需 `iq8_all_modes=1`、`overclock_122m=1`；跳频需 `hop=1`，同步需 `sync=1` |

---

## 安装与快速上手

### 第一步：安装并验证 OmniCore Host（OCH）

从 [OmniCore-SDR-Host Releases](https://github.com/Liren66/OmniCore-SDR-Host/releases) 下载并安装对应平台的最新 OCH 运行库（推荐 `1.1.3+`）：

<details>
<summary><b>Windows x64（安装向导 + libusbK 驱动）</b></summary>

1. 运行 `OmniCoreHost-1.1.3-win64-setup.exe`（默认安装至 `C:\Program Files\OmniCore Host` 并加入 `PATH`）。
2. 在普通或管理员终端确认驱动与设备识别：

```console
och-driver check
och find
och info
```

若未安装驱动，以管理员权限执行 `och-driver install` 为 VID `1A86` / PID `5537` 安装 libusbK 驱动。

</details>

<details>
<summary><b>Linux x86_64（/opt/omnicore + udev 规则）</b></summary>

```bash
tar -xzf OmniCoreHost-1.1.3-linux-x86_64.tar.gz
sudo mkdir -p /opt/omnicore && sudo mv OmniCoreHost-linux /opt/omnicore/1.1.3
sudo ln -sfn /opt/omnicore/1.1.3/bin/och /usr/local/bin/och
sudo install -m 0644 /opt/omnicore/1.1.3/share/omnicore/60-omnicore.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
och find
```

运行时需要系统已安装 `libusb-1.0-0`。

</details>

<details>
<summary><b>macOS 12+（通用二进制）</b></summary>

```bash
tar -xzf OmniCoreHost-1.1.3-macos-universal.tar.gz
xattr -dr com.apple.quarantine OmniCoreHost-macos
sudo mkdir -p /opt/omnicore && sudo mv OmniCoreHost-macos /opt/omnicore/1.1.3
sudo ln -sfn /opt/omnicore/1.1.3/bin/och /usr/local/bin/och
och find
```

</details>

### 第二步：安装 `omnicore-gr` 并在 GRC 中启用模块

> **重要前提**：`omnicore-gr` 必须安装到**运行 GNU Radio 的同一个 Python 环境**中。请按你当前的操作系统选择对应步骤操作：

#### Windows（RadioConda，推荐）

1. **打开 RadioConda 专用终端**
   在 Windows **开始菜单 → RadioConda → RadioConda Prompt** 中打开命令行窗口。
   > **注意**：不要在普通的 PowerShell 或 CMD 中执行以下步骤，否则系统会调用其他 Python，报错 `ModuleNotFoundError: No module named 'gnuradio'`。

2. **在线安装插件**
   在 **RadioConda Prompt** 中复制并运行：

   ```bat
   python -m pip install --no-deps https://github.com/Liren66/OmniCore-SDR-GNURadio/releases/download/v0.5.0/omnicore_gr-0.5.0-py3-none-any.whl
   ```

3. **查看本机的 GRC 模块路径**
   继续在 **RadioConda Prompt** 中运行下面这行命令，获取插件自带 `.block.yml` 文件所在目录：

   ```bat
   python -c "import omnicore_gr; from pathlib import Path; print(Path(omnicore_gr.__file__).parent / 'grc')"
   ```

   终端会打印一行实际路径（盘符与目录取决于你的 RadioConda 安装位置），例如：

   ```text
   D:\RadioConda\Lib\site-packages\omnicore_gr\grc
   ```

4. **将该路径写入 RadioConda 环境变量**
   把下面命令 `=` 后面的路径替换为你上一步查到的实际路径并执行：

   ```bat
   conda env config vars set GRC_BLOCKS_PATH=D:\RadioConda\Lib\site-packages\omnicore_gr\grc
   ```

   执行下面命令检查配置是否生效，输出中出现 `GRC_BLOCKS_PATH = ...\omnicore_gr\grc` 即表示成功：

   ```bat
   conda env config vars list
   ```

   > **为什么不能只在 Windows“系统/用户环境变量”里添加 `GRC_BLOCKS_PATH`？**
   > RadioConda 在激活环境与启动 GNU Radio Companion 时，会读取 `<RadioConda>\conda-meta\state` 中的默认规则并清空 `GRC_BLOCKS_PATH`（避免受电脑上其他 GNU Radio 安装干扰），导致你在 Windows 环境变量界面设置的路径失效。通过上面的 `conda env config vars set` 写入后，每次从开始菜单启动 GRC 都会自动带上该路径。（如果你此前已在 Windows 环境变量中设好了 `GRC_BLOCKS_PATH`，也可以运行 `conda env config vars unset GRC_BLOCKS_PATH` 取消清空。）

5. **重启并验证 GNU Radio Companion**
   - 如果之前已经打开了 GNU Radio Companion，请先**完全关闭**；
   - 重新从 **开始菜单 → RadioConda → GNU Radio Companion** 启动；
   - 在右侧模块树中即可看到 **`OmniCore SDR`** 分类（包含 **`OmniCore Source`** 与 **`OmniCore Sink`**）。
   - （可选）在 **RadioConda Prompt** 中执行下面一行命令，可一次性验证 GNU Radio 与 OCH 动态库均加载正常：

     ```bat
     python -c "from gnuradio import gr; import omnicore_gr; print('GNU Radio:', gr.version(), '| OCH:', omnicore_gr._och.api().version_str)"
     ```

#### Linux（Ubuntu 24.04 / Debian 12+）

1. **在线安装插件**
   Ubuntu 24.04 对系统 Python 启用了 PEP 668 保护（直接 `pip install` 会报错 `externally-managed-environment`）。加入 `--user --break-system-packages --no-deps` 仅会把纯 Python 包安装到当前用户的 `~/.local/`，不会改动或覆盖任何 `apt` 系统包：

   ```bash
   python3 -m pip install --user --break-system-packages --no-deps \
     https://github.com/Liren66/OmniCore-SDR-GNURadio/releases/download/v0.5.0/omnicore_gr-0.5.0-py3-none-any.whl
   ```

2. **验证安装与动态库加载**

   ```bash
   python3 -c "from gnuradio import gr; import omnicore_gr; print('GNU Radio:', gr.version(), '| OCH:', omnicore_gr._och.api().version_str)"
   ```

3. **永久注册 GRC 模块路径**
   将块定义目录追加到 `~/.bashrc`（若使用 zsh，请将 `~/.bashrc` 改为 `~/.zshrc`）：

   ```bash
   cat << 'EOF' >> ~/.bashrc
   export GRC_BLOCKS_PATH="$(python3 -c 'import omnicore_gr; from pathlib import Path; print(Path(omnicore_gr.__file__).parent / "grc")'):${GRC_BLOCKS_PATH}"
   EOF
   source ~/.bashrc
   ```

4. **打开 GNU Radio Companion**
   在终端运行 `gnuradio-companion`，在右侧模块树即可看到 **`OmniCore SDR`** 分类。

<details>
<summary><b>Linux 虚拟环境（venv）与 macOS 用户说明</b></summary>

- **Linux 虚拟环境**：如果不想使用 `--break-system-packages`，创建虚拟环境时**必须**带上 `--system-site-packages` 以继承系统 `apt` 安装的 `gnuradio`：
  ```bash
  python3 -m venv --system-site-packages ~/omnicore-gr-venv
  ~/omnicore-gr-venv/bin/pip install --no-deps \
    https://github.com/Liren66/OmniCore-SDR-GNURadio/releases/download/v0.5.0/omnicore_gr-0.5.0-py3-none-any.whl
  ```
- **macOS（Homebrew / conda）**：先激活装有 `gnuradio` 的 Python/conda 环境，再运行：
  ```bash
  python3 -m pip install --no-deps https://github.com/Liren66/OmniCore-SDR-GNURadio/releases/download/v0.5.0/omnicore_gr-0.5.0-py3-none-any.whl
  ```
  并在 `~/.zshrc` 中按 Linux 第 3 步导出 `GRC_BLOCKS_PATH`（若使用 conda 版 GNU Radio，同样建议用 `conda env config vars set` 配置）。

</details>

<details>
<summary><b>其他安装与启动方式（从源码安装 / 临时启动器）</b></summary>

1. **从源码目录安装**：
   ```bash
   git clone https://github.com/Liren66/OmniCore-SDR-GNURadio.git
   cd OmniCore-SDR-GNURadio
   # Windows（在 RadioConda Prompt 中）：
   python -m pip install --no-build-isolation --no-deps .
   # Ubuntu 24.04：
   python3 -m pip install --user --break-system-packages --no-build-isolation --no-deps .
   ```
   安装完成后仍需按上方对应平台的步骤注册 `GRC_BLOCKS_PATH`。

2. **不配置环境变量、直接用自带启动器打开示例流图**：
   ```bat
   :: Windows（RadioConda Prompt，在源码目录内）
   python -m omnicore_gr.launcher examples/rx_dual_channel.grc
   ```
   ```bash
   # Linux / macOS（在源码目录内）
   python3 -m omnicore_gr.launcher examples/rx_dual_channel.grc
   # 或（若 ~/.local/bin 已在 PATH 中）
   omnicore-grc examples/rx_dual_channel.grc
   ```
   自带启动器仅会在本次启动进程内临时追加 `GRC_BLOCKS_PATH`，不会影响开始菜单快捷方式。

> **升级提示**：若此前手动在 `~/.grc_gnuradio/` 下复制或软链过旧版 `omnicore_*.block.yml`，升级后请删除旧副本改用上述 `GRC_BLOCKS_PATH` 方式，避免重复加载旧块定义。

</details>

### 动态库自动查找规则

`omnicore_gr` 会按以下顺序自动定位 OCH 共享库，通常无需手工配置：

1. 若设置环境变量 `OMNICORE_LIBRARY`，直接加载该绝对路径。
2. **Windows**：依次搜索 `PATH` 中 `och.exe` 所在目录和 `C:\Program Files\OmniCore Host\bin\omnicore.dll`，并调用 `os.add_dll_directory()` 注册目录以确保同目录下的 `libusbK.dll` 正常加载。
3. **Linux / macOS**：解析 `och` 命令软链（如 `/usr/local/bin/och` → `/opt/omnicore/1.0.2/bin/och`）定位同前缀下的 `lib/libomnicore.so.1`（Linux）或 `lib/libomnicore.1.dylib`（macOS），随后扫描 `/opt/omnicore/*/lib/`、`/opt/homebrew/lib`、`/usr/local/lib` 与动态链接器默认路径。

---

## 内置 GRC 与 Python 例程一览

工程的 `examples/` 目录提供 7 个可直接用 `grcc` 编译或在 GRC 中打开运行的 `.grc` 流图，以及 2 个命令行校验脚本：

| 文件 | 通道 / 采样率 | 功能与演示要点 |
| --- | --- | --- |
| [rx_spectrum.grc](examples/rx_spectrum.grc) | 1R / 4 MS/s | 入门单通道 RX1 频谱 + 瀑布图，带中心频率（47 MHz–6.2 GHz）、手动增益与 AGC 模式切换控件 |
| [rx_dual_channel.grc](examples/rx_dual_channel.grc) | 2R / 20 MS/s | 双通道 RX1+RX2 同步接收（默认 98 MHz FM 频段），同屏叠加频谱与双路时域基带波形 |
| [fm_receiver.grc](examples/fm_receiver.grc) | 1R / 2.5 MS/s | 实用 WBFM 调频广播接收机（默认 101.7 MHz）：低通抽取 → WBFM 鉴频 → 重采样 48 kHz 音频输出与波形显示 |
| [rx_wideband_24g.grc](examples/rx_wideband_24g.grc) | 1R / 40 MS/s | 2.4 GHz ISM 宽带实时频谱 + 瀑布图，演示通过 `QT GUI Message Edit Box` 向 `command` 端口发 PMT 消息动态改频/改增益 |
| [duplex_loopback.grc](examples/duplex_loopback.grc) | 1T1R / 4 MS/s | 同板全双工示例（1 GHz，TX 发射 250 kHz 单音，RX 观测回环频谱）；**默认 TX 衰减 89.75 dB，请在接好 30+ dB 衰减器回环后再调低衰减** |
| [timed_duplex_sync.grc](examples/timed_duplex_sync.grc) | 1T1R / 4 MS/s | 同板硬件时间同步验证流图（定时 RX + `omnicore_tx_ticks` 定时 Zadoff-Chu 突发发射与匹配滤波样点延迟监测，支持射频线缆回环与 `bist_digital` 内部数字回环） |
| [tx_tone.grc](examples/tx_tone.grc) | 1T / 4 MS/s | 无界面有限长发射例程（TX1 发射 1 秒 100 kHz 测试音，默认 LO 1 GHz、衰减 89.75 dB） |
| [rx_check.py](examples/rx_check.py) | 1R/2R / 可配采样率、频率、FIR 与位宽 | 接板验收脚本：核验有限样点数、数值有限性及双路首样点硬件时间戳一致性（支持 `--rate`、`--freq`、`--iq-bits 8\|12`、`--fir auto\|off`） |
| [file_stream_check.py](examples/file_stream_check.py) | 2R(+2T) / 61.44 MS/s | Linux NVMe 满速双通道连续录盘与可选 `--tx` 回放基准脚本，打印 fsync 吞吐、时间戳连续性与溢出统计 |

在命令行批量编译检查所有 `.grc` 例程：

```bash
GRC_BLOCKS_PATH=$(python3 -c "import omnicore_gr; from pathlib import Path; print(Path(omnicore_gr.__file__).parent / 'grc')") \
  grcc -o /tmp/grc_out examples/*.grc
```

---

## GRC 模块与参数说明

安装后可在 GRC 右侧模块树 **`[OmniCore SDR]`** 分类下找到两个模块：

### 1. `OmniCore Source`（接收）

| 参数 | 类型 / 选项 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `serial` | 字符串 | `''` | USB 序列号；单板留空即可，多板填写 `och find` 输出 |
| `sample_rate` | 整数（Hz） | `4000000` | 自动 FIR 模式下为 `520,834 .. 61,440,000` Hz（OCH ≥ 1.1.3）；关闭 FIR 时下限 `2,083,334` Hz；单通道 `1R1T` 超频最高 `122,880,000` Hz |
| `iq_bits` | `12` / `8` | `12` | USB 线格式；OCH 1.1.0+ 与 `iq8_all_modes=1` 固件下全通道模式均支持对称舍入 `8-bit` IQ（旧版固件限 `2T2R`） |
| `mask` | `1` / `2` / `3` | `1` | 通道选择：RX1、RX2、或双通道 RX1+RX2 |
| `frequency` | 整数（Hz） | `100000000` | RX 本振频率，内部 LO `47 MHz .. 6.2 GHz`（OCH ≥ 1.1.2 + 固件 v2026.12.26+；外部 LO 为 `70 MHz .. 4 GHz`，支持运行中热调参） |
| `bandwidth` | 整数（Hz） | `3000000` | 模拟射频带宽，`200 kHz .. 56 MHz`（支持运行中更新） |
| `agc` | `0` / `1` / `2` / `3` | `2` | 增益模式：Manual(0)、Fast(1)、Slow(2)、Hybrid(3) |
| `gain1` / `gain2` | 整数（dB） | `30` | 手动增益（`-3 .. 76`，按当前 LO 频段自动限幅，见下表） |
| `fir_mode` *(Advanced)* | `'auto'` / `'off'` | `'auto'` | AD9361 硬件抽取/插值 FIR 策略：`'auto'` 自动按采样率启用 4 档 Kaiser FIR（OCH ≥ 1.1.3）；`'off'` 强制旁路（要求 `>= 2.083 MS/s`） |
| `dc_correction` *(Advanced)* | `'default'` / `'on'` / `'off'` | `'default'` | AD9361 RX DC 跟踪校正开关 |
| `iq_correction` *(Advanced)* | `'default'` / `'on'` / `'off'` | `'default'` | AD9361 RX 正交 IQ 跟踪校正开关 |
| `lo_source` *(Advanced)* | `'internal'` / `'external'` | `'internal'` | RX LO 来源（外部输入需为 2× RF 频率，支持 70 MHz..4 GHz） |
| `reference_source` *(Advanced)* | `'internal'` / `'external'` | `'internal'` | 10 MHz 参考时钟源（J3） |
| `time_source` *(Advanced)* | `'none'`/`'external'`/`'internal'`/`'sync'` | `'none'` | 硬件时间基准 PPS 源 |
| `transfer_bytes` *(Advanced)* | 整数（字节，`0`=默认） | `0`（`196608` = 192 KiB） | 单次 USB 异步传输块大小；`0` 或 `16384 .. 1048576`（16 KiB 整数倍） |
| `usb_queue_depth` *(Advanced)* | 整数（`0`=默认） | `0`（`32`） | 同时挂起的 USB 异步 URB 请求深度；`0` 或 `2 .. 128` |
| `host_buffer_bytes` *(Advanced)* | 整数（字节，`0`=默认） | `0`（`67108864` = 64 MiB） | 主机侧环形缓冲容量；`0` 或 `4 * transfer_bytes .. 536870912`（512 MiB） |

- **端口**：可选输入消息端口 `command`（PMT dict 或 `(key . value)` pair）；1 或 2 路 `complex64` 输出（双通道时端口 0 = RX1，端口 1 = RX2；仅选通道 2 时端口 0 = RX2）。

### 2. `OmniCore Sink`（发射）

| 参数 | 类型 / 选项 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `serial` / `sample_rate` / `iq_bits` / `mask` | 同 Source | — | 同板双工时须填写相同序列号（或均留空）、采样率与位宽 |
| `frequency` | 整数（Hz） | `100000000` | TX 本振频率，内部 LO `47 MHz .. 6.2 GHz`（外部 LO 为 `70 MHz .. 4 GHz`） |
| `bandwidth` | 整数（Hz） | `3000000` | 发射射频带宽，`200 kHz .. 56 MHz` |
| `attenuation1` / `attenuation2` | 实数（dB） | `60` | 发射衰减，`0 .. 89.75 dB`（`0.25 dB` 步进自动量化） |
| `fir_mode` / `lo_source` / `reference_source` / `time_source` *(Advanced)* | 同上 | `'auto'` / `'internal'` / `'none'` | 硬件 FIR 策略、TX LO 源、10 MHz 参考源与 PPS 时间源 |
| `transfer_bytes` / `usb_queue_depth` / `host_buffer_bytes` *(Advanced)* | 同上 | `0`（默认 `192 KiB` / `32` / `64 MiB`） | USB 异步块大小、队列深度与主机环形缓冲（范围同上） |

- **端口**：1 或 2 路 `complex64` 输入（满量程为 `±1.0`）；可选输入消息端口 `command`（PMT dict 或 `(key . value)` pair）。

### 3. USB 传输与缓冲参数详解（`Advanced` 标签页）

在 GRC 双击 `OmniCore Source` 或 `OmniCore Sink`，切换到 **`Advanced`** 标签页即可调整以下 3 个底层参数（全部填 **`0`** 表示使用 OCH 默认值；鼠标切换至 **`Documentation`** 标签页也可随时查看完整说明）。数据在主机与 FPGA 之间的三级流水如下：

- **RX**：`FPGA -> USB 异步队列 (usb_queue_depth × transfer_bytes) -> 主机环形缓冲 (host_buffer_bytes) -> GNU Radio`
- **TX**：`GNU Radio -> 主机环形缓冲 (host_buffer_bytes) -> USB 异步队列 (usb_queue_depth × transfer_bytes) -> FPGA DAC`

| 参数 | 含义与作用 | 默认值（填 `0` 时） | 允许范围 | 调大 / 调小的影响 |
| --- | --- | --- | --- | --- |
| `transfer_bytes` | **单次 USB 异步传输块大小**（字节）：主机驱动每次与 CH32H417 交换的样本帧打包块 | `196608`（192 KiB） | `16384 .. 1048576`（16 KiB..1 MiB，必须是 **16384 的整数倍**） | **调小**（如 `32768`/`65536`）：降低交互延迟、缩小 TX 启动门限；**调大**（如 `262144`/`524288`）：降低 USB 中断频率，提升高采样率吞吐 |
| `usb_queue_depth` | **在途 USB 异步请求深度（URB 队列长度）**：同时预先提交给操作系统 USB 驱动的请求数；USB 侧总缓冲 ≈ `transfer_bytes × usb_queue_depth` | `32`（共 6 MiB） | `2 .. 128` | **调大**（`64..128`）：抗操作系统 USB 调度抖动能力更强，减少高采样率下的硬件 `device_overflows` / `device_underflows`；**调小**：减少内核锁定内存与队列排队延迟 |
| `host_buffer_bytes` | **主机端 SPSC 环形缓冲大小**（字节）：USB 工作线程与 GNU Radio 调度器/界面之间的隔离缓冲区 | `67108864`（64 MiB） | `4 × transfer_bytes .. 536870912`（`transfer_bytes=0` 时下限 `786432` = 768 KiB，上限 **512 MiB**） | **调大**（如 `134217728` = 128 MiB 或 `268435456` = 256 MiB）：吸收频谱/瀑布图重绘或写盘卡顿，避免 `host_dropped_samples` / `tx_starvation_events`（2R `61.44 MS/s` 线速 `368.64 MB/s` 下，64 MiB 约可缓冲 `174 ms`） |

**常见场景推荐配置**（无需改时保持 `0` 即可）：

| 使用场景 | `transfer_bytes` | `usb_queue_depth` | `host_buffer_bytes` |
| --- | --- | --- | --- |
| **日常通用（2.5–20 MS/s）** | `0`（192 KiB） | `0`（32） | `0`（64 MiB） |
| **低延迟窄带 / 短突发响应（2.5–8 MS/s）** | `32768` 或 `65536` | `16` | `16777216`（16 MiB） |
| **高采样率 / 双通道（40–61.44 MS/s）或 Windows 笔记本抗溢出** | `262144` 或 `524288` | `64`（或 `128`） | `134217728`（128 MiB）或 `268435456`（256 MiB） |

> **注**：`OmniCore Sink` 在累积够 1 个 `transfer_bytes`（或收到 `tx_eob`/停止流图）时才会触发硬件 `och_start()` 开始发射。

### 4. GRC 控制台日志与告警说明

`omnicore_gr` 默认以 `INFO` 级别向标准错误输出格式化日志（可通过环境变量 `OMNICORE_GR_LOG_LEVEL=DEBUG|INFO|WARNING|ERROR` 调整），在 **GNU Radio Companion 底部控制台（Console）** 可直接看到以下清晰状态：

| 日志标签 | 级别 | 含义 |
| --- | --- | --- |
| `[OmniCore][INFO] [DEVICE OPEN]` | `INFO` | 成功打开板卡，打印实际序列号、OCH 版本、共享采样率（MS/s）与 USB IQ 位宽 |
| `[OmniCore][INFO] [TX BUFFER]` | `INFO` | 自动将直连上游 TX 块（`Min Output Buffer` 为默认时）按当前采样率分档放大，消除高采样率小块调用瓶颈 |
| `[OmniCore][INFO] [RX START]` / `[TX START]` | `INFO` | RX/TX 流启动摘要：通道、采样率、中心频率、带宽、AGC/增益或 TX 衰减、实际生效的 USB `xfer / queue / ring`（RX 另附 `gr_buf`） |
| `[OmniCore][INFO] [RX RECONFIGURE]` / `[TX RECONFIGURE]` | `INFO` | 改带宽/采样率/AGC/TX LO 触发的**正常**短暂重配与自动续流（会明确提示清除了多少旧缓冲样点且**并非溢出**） |
| `[OmniCore][WARNING] [RX OVERFLOW]` | `WARNING` | 真实 RX 丢样告警：按增量给出 `device_overflows`（FPGA 侧溢出）和 `host_dropped_samples/channel`（主机环形缓冲满，附约算丢失毫秒数与排查提示） |
| `[OmniCore][WARNING] [TX UNDERFLOW]` | `WARNING` | TX 欠流告警：给出 `device_underflows`（FPGA DAC 断流）与 `host_starvation_events`（主机队列喂数断档）及提示 |
| `[OmniCore][WARNING/ERROR] [EVENT: ...]` | `WARNING`/`ERROR` | 来自 FPGA/OCH 的异步事件（如 `tx_late` 定时过晚、`tx_underflow`、`time_invalidated` 时间基准复位、`transport` USB 异常等） |
| `[OmniCore][INFO] [RX STOP]` / `[TX STOP]` | `INFO` | 流停止汇总：累计样点数、运行时长、平均吞吐速率以及累计溢出/欠流总数 |

---

## Python API 使用示例

### 1. 基础接收与双工流图

在同一张 `gr.top_block()` 中创建 `Source` 和 `Sink` 时，**务必传入 `graph=tb`**（多张流图并存时用于作用域隔离）：

```python
import time
from gnuradio import analog, blocks, gr
from omnicore_gr import Source, Sink

tb = gr.top_block()
rx = Source(mask=1, frequency=2_450_000_000, sample_rate=10_000_000, agc=0, gain1=40, graph=tb)
tx = Sink(mask=1, frequency=2_450_000_000, sample_rate=10_000_000, attenuation1=89.75, graph=tb)

tone = analog.sig_source_c(10_000_000, analog.GR_COS_WAVE, 1_000_000, 0.25)
rx_sink = blocks.null_sink(gr.sizeof_gr_complex)

tb.connect(tone, tx)
tb.connect(rx, rx_sink)
tb.start()
time.sleep(2.0)
tb.stop()
tb.wait()

print("实际采样率:", rx.actual_sample_rate)
print("RX 统计:", rx.last_stats)
print("TX 统计:", tx.last_stats)
```

### 2. 定时 / 定长接收（`start_time_ticks` & `num_samples`）

利用 OCH 的硬件时间基准与 0.9.1+ 连续定时 RX 192 KiB 传输支持：

```python
from gnuradio import blocks, gr
from omnicore_gr import Source

tb = gr.top_block()
src = Source(mask=1, sample_rate=10_000_000, time_source="internal", num_samples=1_000_000, graph=tb)
src.device.open()
now_ticks = src.device.get_time()["now"]
src._start_time_ticks = now_ticks + 5_000_000

vsink = blocks.vector_sink_c()
tb.connect(src, vsink)
tb.run()
print("采集样点数:", len(vsink.data()))
```

运行期间也可以对已启动的定时流下发命令：`src.rx_command(flags=_och.RX_NOW, num_samples=65536)` 或 `_och.RX_STOP`。

### 3. 定时突发发射（`tx_time` / `tx_sob` / `tx_eob` 标签）

`OmniCore Sink` 直接解析输入流端口 0 上的 GNU Radio 突发标签并通过 `och_send_burst` 发送：

- `tx_time`：`pmt.make_tuple(pmt.from_uint64(sec), pmt.from_double(frac))`（或整数 ticks），隐含触发 `OCH_TX_HAS_TIME | OCH_TX_START_OF_BURST`。
- `omnicore_tx_ticks`：`pmt.from_uint64(ticks)`，直接指定 64 位硬件样点时间。
- `tx_sob` / `tx_eob`：布尔 PMT，分别显式标记突发起始与结束（`tx_eob` 会立即封包关闭该突发并触发 TX 启动）。

```python
import numpy as np
import pmt
from gnuradio import blocks, gr
from omnicore_gr import Sink

tb = gr.top_block()
samples = (0.2 * np.exp(1j * 2 * np.pi * 0.05 * np.arange(4096))).astype(np.complex64)
tags = [
    gr.tag_utils.python_to_tag((0, pmt.intern("tx_time"), pmt.make_tuple(pmt.from_uint64(1), pmt.from_double(0.5)))),
    gr.tag_utils.python_to_tag((4095, pmt.intern("tx_eob"), pmt.PMT_T)),
]
src = blocks.vector_source_c(samples.tolist(), repeat=False, tags=tags)
tx = Sink(mask=1, sample_rate=10_000_000, attenuation1=89.75, time_source="internal", graph=tb)
tb.connect(src, tx)
tb.run()
```

### 4. 运行中通过 `command` PMT 消息端口调参

向 `Source` 或 `Sink` 的 `command` 端口发送 PMT 字典（`pmt.to_pmt({"freq": 2.4e9, "gain1": 35})`）或单个键值对（`pmt.cons(pmt.intern("freq"), pmt.from_double(2.4e9))`，可直接连接 GRC 的 `QT GUI Message Edit Box`）：

- 通用字段：`freq` / `frequency`、`rate` / `sample_rate`、`bandwidth` / `bw`、`fir_enabled`（布尔值或 `(rx_bool, tx_bool)`）、`hop_timing`（`{"dwell_us": 100.0, "guard_us": 20.0}`）、`hop_stop`（真值）。
- `Source` 专用：`agc`、`gain`（同时设置两路）、`gain1`、`gain2`。
- `Sink` 专用：`attenuation` / `atten`（同时设置两路）、`attenuation1`、`attenuation2`。

### 5. 硬件快速跳频（需要 OCH ≥ 0.9.0 与 `hop=1` 固件）

```python
from omnicore_gr import Device

dev = Device(sample_rate=30_720_000)
dev.open()
prep = dev.hop_prepare(
    rx_channels=[(1_000_000_000, 30), (2_400_000_000, 30)],
    tx_channels=[(1_000_000_000, 40)],
    steps=[(0, 0), (1, 0)],
    dwell_us=100.0,
    guard_us=20.0,
    readback=True,  # 返回预校准 32 字节 Fastlock 配置供下次快速加载
)
dev.hop_arm(now=True)
print("当前跳频状态:", dev.hop_status())
dev.hop_set_timing(dwell_us=50.0, guard_us=15.0)  # 运行中无毛刺热切换驻留时间
dev.hop_stop()
dev.close()
```

### 6. 多板同步（需要 OCH ≥ 0.7.0 与 `sync=1` 固件）

```python
import omnicore_gr

master = omnicore_gr.Device(serial="BOARD_0", sample_rate=30_720_000)
slave = omnicore_gr.Device(serial="BOARD_1", sample_rate=30_720_000)

# 菊花链（"chain"）或公共 10 MHz + PPS（"common"）；OCH 1.0.2 支持两模式下均经 1:N 扇出缓冲分发 TRIG
results = omnicore_gr.multi_sync([master, slave], mode="chain", mcs=True, start_time=0)
print(results)
```

### 7. AD9361 硬件 FIR 状态查询与自定义 `.ftr` 装载

默认 `fir_mode="auto"` 下，OCH 1.1.3+ 会在 `<= 61.44 MS/s` 自动装载匹配的线性相位 Kaiser FIR；若需旁路或装载 ADI Filter Wizard 生成的 `.ftr` / 自定义 `int16` 系数（调用后该设备句柄自动切为手动 FIR 策略）：

```python
from omnicore_gr import Device, read_ftr

dev = Device(sample_rate=1_000_000)  # OCH 1.1.3+ 自动启用 128-tap 4x FIR，支持低至 520,834 Hz
dev.open()
print("当前 RX FIR:", dev.get_fir("rx"))

# 解析并装载 ADI .ftr 滤波器文件（含 RTX/RRX 时钟行时可传 coefficients_only=True）
spec = dev.load_ftr("my_channel_filter.ftr", enable=True)
# 或直接上传自定义系数：dev.set_fir("rx", taps_i16, factor=2, gain_db=-6, enabled=True)
dev.close()
```

---

## 运行机制与边界细节

- **自动 4 档抽取/插值 FIR、采样率范围（`520.834 kS/s – 61.44 MS/s`）与 `122.88 MS/s` `1R1T` 超频**：
  - **自动 4 档线性相位 Kaiser FIR（OCH 1.1.3+，默认 `fir_mode='auto'`）**：当固件具备 `fir_upload=1` 与 `clock_config=1` 时，OCH 在 `<= 61.44 MS/s` 自动按采样率启用对称 RX+TX FIR 提升 ADC/DAC Σ-Δ 过采样比（消除低增益下约 `+16 dB` 的带边噪声隆起）：
    - `520,834 Hz .. 20 MS/s`：`128` 抽头 **`4×`**（`rx_gain = -6 dB`、`tx_gain = 0 dB`，同时解锁 **`520.834 kS/s .. 2.083 MS/s`** 低采样率段）；
    - `20 .. 40 MS/s`：`128` 抽头 `2×`；`40 .. 53.33 MS/s`：`96` 抽头 `2×`；`53.33 .. 61.44 MS/s`：`64` 抽头 `2×`。
    - 若需强制旁路芯片内 FIR，可在 GRC `Advanced` 中设 `fir_mode='off'`（此时无 FIR 硬件下限为 **`2,083,334` Hz**）；调用 `Device.set_fir()` / `load_ftr()` / `set_fir_enabled()` 则切为手动 FIR 策略。
  - **单通道 `1R1T` 超频（`> 61.44 .. 122.88 MS/s`）**：在 OCH **1.1.1+** 与固件 **v2026.12.25.1+**（`overclock_122m=1`）下，当收/发均不超过单通道（`mask` 为 `1` 或 `2`）时支持最高 **`122.88 MS/s`**（`1R`、`1T` `12-bit/8-bit` 及 `1T1R` `8-bit` 全双工），自动旁路 FIR 并保持 AD9361 宽带模拟基带滤波器（BBF / TIA）。
- **全模式对称舍入 `8-bit` USB IQ**：OCH **1.1.0+** 配合固件 **v2026.12.25+**（`CH32H417_IP 0x01030003`，`iq8_all_modes=1`）在所有通道组合（`1R/1T/2R/2T/1T1R/2R1T/2T1R/2T2R`）下均支持无直流偏置（奇偶舍入）`8-bit` USB IQ，将单样点 USB 线带宽从 `3 B` 降至 `2 B`；旧版 `iq8_2t2r=1` 固件仍保持 `2T2R` 兼容。
- **扩展内部本振频率范围（`47 MHz – 6.2 GHz`）**：OCH **1.1.2+** 配合固件 **v2026.12.26+**（或 Linux 镜像 **v1.5.2+**）将 AD9361 内部 RFPLL 可调范围（含收发与硬件快速跳频字典）由 `70 MHz – 6 GHz` 扩展至 **`47 MHz – 6.2 GHz`**；外部本振（`lo_source='external'`）仍严格按 UG-570 限制为 `70 MHz – 4 GHz`。
- **RX 增益频段限幅与 TX 衰减量化**：
  - AD9361 手动 RX 增益上限随本振频段变化：`≤ 1.3 GHz` 为 **`73 dB`**，`1.3–4 GHz` 为 **`71 dB`**，`> 4 GHz` 为 **`62 dB`**，下限 `-3 dB`。插件会在配置前自动限幅取整并打印 `WARNING`，防止 GRC 滑块或跨频段切频触发 OCH 错误停流。
  - TX 衰减自动钳位到 `[0.0, 89.75] dB` 并按 `0.25 dB` 步进量化。
- **RX 标签**：在起始、重配置或不连续位置写入 `omnicore_epoch`、`omnicore_flags`、`rx_freq`；具备硬件时间时写入 `omnicore_ticks`、`rx_rate`、`rx_time`；溢出/不连续附加 `omnicore_host_dropped` 与 `omnicore_device_dropped`（`-1` 表示未知）；突发尾与迟到分别写入 `omnicore_eob`、`omnicore_late`。
- **TX 零前缀行为变更（0.3.0）**：默认**不再**插入 1 个 USB 传输长度的强制零 IQ 前缀（如需旧版行为可传 `zero_prefill=True`）。Sink 在收齐 1 个 USB 传输块的真实数据、收到 `tx_eob` 或流图停止时才触发 `och_start()`，并用最后一个真实样点携带 `OCH_TX_END_OF_BURST` + `och_flush()` + 等待 `OCH_EVENT_TX_BURST_ACK` 收尾。
- **运行中改参行为与重配提示（0.3.1）**：
  - **不断流热调参**：修改 **RX LO 频率**、**RX 手动增益**（未切 AGC 模式）或 **TX 衰减** 时，OCH 走无缝热调参，不暂停流、不清缓冲；可放心绑定 GRC `QT GUI Range` 滑块。
  - **会短暂停流重配的参数**：修改 **RF 带宽**（`rx_bandwidth`/`tx_bandwidth`）、**采样率**（`sample_rate`）、**RX AGC 模式**、**TX 发射流运行中的 TX LO 频率**，以及切换外部 LO / 10 MHz 参考 / RX DC-IQ 校正开关时，OCH 会短暂停顿、清空旧配置遗留的宿主缓冲并自动重启数据流（`work()` 在 `OCH_TIMEOUT` 下自动退避 2 ms，并在 TX 未启动阶段复位预热计数）。这类参数在 GRC 中建议使用 `QT GUI Chooser` 或 `Entry` 控件，避免拖动连续滑块反复触发重配。
  - **溢出告警与正常重配分离**：`0.3.1` 起，上述正常重配导致的缓冲清理仅输出 `INFO: stream reconfigured ... cleared N buffered sample(s)/channel`，不再误报 `WARNING: RX overflow / sample loss`；只有发生实际设备溢出（`device_overflows`）或非重配期间丢样时才输出 `WARNING`。
- **GNU Radio `Min Output Buffer` 分档自动调整与监控**：
  GNU Radio 默认给信号源/普通处理块仅分配 `32 KiB`（`4,096` 个 `complex64` 样点）的输出环形缓冲；在 2T2R 45–61.44 MS/s 下会导致 `Sink.work()` 每秒被调用上万次、触及 Python/GIL 开销上限并出现 TX 欠流。插件现通过 `recommended_buffer_items(sample_rate)` 按采样率自动分档配置（若你在某模块 `Advanced → Min Output Buffer` 手动填写了非零值，则**完整保留你的手动值、绝不覆盖**）：

  | 采样率区间（`sample_rate`） | 自动 `Min Output Buffer`（样点/通道） | 每通道内存 | 对应时间深度 | 适用说明 |
  | --- | --- | --- | --- | --- |
  | `≤ 2 MS/s`（`520.8k..2`） | `32,768` | `256 KiB` | `16.4 .. 62.9 ms` | 低采样率 4× 自动 FIR 窄带流，兼顾吞吐与交互响应延迟 |
  | `2 .. 10 MS/s` | `65,536` | `512 KiB` | `6.6 .. 32.8 ms` | 常规窄带低延迟，避免低速下积累过久 |
  | `10 .. 32 MS/s` | `131,072` | `1 MiB` | `4.1 .. 13.1 ms` | 中宽带 12-bit 双工推荐，实测单块调度大于 OCH 192 KiB 传输单元 |
  | `32 .. 50 MS/s` | `262,144` | `2 MiB` | `5.2 .. 8.2 ms` | 兼容旧常量 `DEFAULT_BUFFER_ITEMS`，47 MS/s 2T2R 8-bit 稳跑 |
  | `50 .. 61.44 MS/s` | `524,288` | `4 MiB` | `8.5 .. 10.5 ms` | 61.44 MS/s 满速 2T2R 双工稳跑，显著压低调度次数 |
  | `> 61.44 .. 122.88 MS/s`（`1R1T` 超频） | `1,048,576` | `8 MiB` | `8.5 .. 17.1 ms` | 122.88 MS/s 单通道超频与 8-bit 1T1R 双工保持 ~8.5 ms 缓冲深度 |

  - `Source` 在初始化时自动设置自身输出端口缓冲；
  - `Sink`（当传入 `graph=self` 时，GRC 会自动传入）会在 `connect()` 时自动检查**直连上游块**的输出缓冲，未手工设置时按上表放大并打印 `[TX BUFFER]` 日志；
  - 统计监控线程每 0.5 秒按增量输出溢出/欠流 `WARNING`（若检测到上游仍在投喂极小块数据也会给出明确提示）；`Device` 后台线程持续消费 `och_poll_event` 并按级别输出硬件事件日志。

---

## 验证与实测记录

### 1. 无硬件 / 调度器回归测试

```console
# 仅需 Python + NumPy（含实库 ABI 结构体大小校验）
python3 -m unittest discover -v -s tests -p "test_och_abi.py"

# 在安装 GNU Radio 3.9/3.10 的环境中运行全部 20 项回归测试
python3 -m unittest discover -v -s tests
```

### 2. 接板实机校验

```console
python3 examples/rx_check.py --mask 3 --samples 65536
python3 examples/file_stream_check.py /path/to/nvme_dir --format cf32
```

- **实机验证环境**：Ubuntu 24.04 x86_64、GNU Radio `3.10.9.2`、Python `3.12.3`、OmniCore Host `1.0.2`、板卡 `OmniCore68AA950A`（USB 3.0 `5.0 Gbit/s`，固件 `SDK_CMD_1.3_20261202_HOP` / `CH32H417_IP 1.3`）：
  - `tests/` 全量 16 项回归测试全部通过；
  - 全部 6 个 `.grc` 例程通过 `grcc` 编译；
  - 双路 `4 MS/s` 接收（65,536 样点/路，双路时间戳对齐且 `host_dropped_samples=0`、`device_overflows=0`）、双路 `20 MS/s` FM 频段实时频谱、单路 `2.5 MS/s` WBFM 广播解调与单路 `40 MS/s` 2.4 GHz 宽带瀑布图均已实机运行验证。
- 若在双路 `61.44 MS/s` 极限速率下出现 UHSIF 采样边缘误差，可先在终端运行 OCH 1.0.1+ 自带的 `och uhsif-train` 进行自动时序校准。

---

## 常见问题排查

| 现象 | 排查与处理 |
| --- | --- |
| Windows 普通 PowerShell 报 `ModuleNotFoundError: No module named 'gnuradio'` | 不要在普通 PowerShell / CMD 中运行；请从 **开始菜单 → RadioConda → RadioConda Prompt** 打开专用终端后再执行安装和 `python` 命令 |
| Windows 已设置用户环境变量 `GRC_BLOCKS_PATH`，但从开始菜单打开 GRC 仍找不到 `OmniCore SDR` | RadioConda 默认通过 `conda-meta\state` 在激活环境时清空 `GRC_BLOCKS_PATH`。请在 **RadioConda Prompt** 中运行 `conda env config vars set GRC_BLOCKS_PATH=<你的 omnicore_gr\grc 路径>`（或 `conda env config vars unset GRC_BLOCKS_PATH`），然后重启 GNU Radio Companion |
| Ubuntu 24.04 报错 `externally-managed-environment` | 使用 `python3 -m pip install --user --break-system-packages --no-deps ...` 或带 `--system-site-packages` 的 `venv` |
| `Cannot load omnicore.dll / libomnicore.so.1` | 确认已安装 64 位 OCH，且 `och` 在 `PATH` 中；非标准路径可设置环境变量 `OMNICORE_LIBRARY` 指向共享库绝对路径 |
| `Expected 64-bit OmniCore Host >= 0.7.0` | 运行的 Python 不是 64 位，或系统加载了旧版 0.6.x OCH 动态库 |
| Linux / macOS 下 GRC 找不到 OmniCore Source / Sink | 检查 `~/.bashrc`（或 `~/.zshrc`）是否已正确导出 `GRC_BLOCKS_PATH`，或先用 `omnicore-grc` 启动 |
| 全双工报 `Use at most one Source and one Sink` 或采样率冲突 | 同一流图共板收发时，两个块必须使用相同的 `sample_rate`、`iq_bits` 与 `serial`；同一进程多流图需传 `graph=tb` |
| `< 2.083 MS/s` 低采样率、`47..70 MHz` / `6.0..6.2 GHz` 频段、`8-bit USB IQ` 或 `> 61.44 MS/s` 超频报错 | `520.834 kS/s .. 2.083 MS/s` 需 `fir_mode='auto'` 与 **OCH ≥ 1.1.3**；`47 MHz – 6.2 GHz` 扩展本振需 **OCH ≥ 1.1.2** 与固件 **v2026.12.26+**（推荐 **v2026.12.29+** / Linux **v1.6.0+**）；非 `2T2R` `8-bit` 与 `122.88 MS/s` 超频需 **OCH ≥ 1.1.1** |
| Windows `och find` 找不到板卡 | 运行 `och-driver check`，需要时以管理员执行 `och-driver install` |

---

## 相关仓库

| 仓库 | 说明 |
| --- | --- |
| [OmniCore-SDR-Host](https://github.com/Liren66/OmniCore-SDR-Host) | OmniCoreSDR 主机端 C++17 运行库、`och` CLI、C/C++ SDK、SoapySDR 与 MATLAB 工具箱 |
| [OmniCore-SDR-Firmware](https://github.com/Liren66/OmniCore-SDR-Firmware) | Zynq-7020 / AD9361 FPGA 与 no-OS 固件、CH32H417 USB 3.0 桥接固件 |
| [OmniCore-SDR-Linux](https://github.com/Liren66/OmniCore-SDR-Linux) | 板端 Linux 镜像（支持 USB 3.0 / OCH 与以太网 libiio） |
| [OmniCore-SDR-Hardware](https://github.com/Liren66/OmniCore-SDR-Hardware) | Altium Designer 硬件原理图、PCB 与外壳工程 |
| [OmniCore-SDR-OnAir](https://github.com/Liren66/OmniCore-SDR-OnAir) | 基于 OCH 的 OnAir 原生支持分支 |
| [OmniCore-SDR-SDRPlusPlus](https://github.com/Liren66/OmniCore-SDR-SDRPlusPlus) | 基于 OCH 的 SDR++ 原生支持分支 |

---

## 许可证

Copyright (C) 2026 OmniCoreSDR contributors. 本工程源码采用 [GNU 通用公共许可证第 3 版或更新版本](LICENSE)（`SPDX-License-Identifier: GPL-3.0-or-later`）。
