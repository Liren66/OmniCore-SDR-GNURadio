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
- **原生覆盖 OCH 高级特性**：支持 `tx_time` / `tx_sob` / `tx_eob` 硬件定时突发发射、定时/定长接收、标准 PMT `command` 消息端口、10 MHz 参考/外部 LO/DC-IQ 校正控制、**硬件快速跳频**（`hop_prepare`/`hop_arm`/`hop_set_timing`/`hop_stop`）与 **多板同步**（`multi_sync`）。

---

## 环境兼容性

| 组件 | 要求与支持范围 | 说明 |
| --- | --- | --- |
| **操作系统** | **Windows 10/11 x64** / **Linux x86_64** / **macOS 12+** | 与 OmniCore Host 保持一致，不支持 32 位系统 |
| **GNU Radio** | **3.10.x**（主力支持）、**3.9.x**（兼容） | 不支持 3.7（Python 2 / XML）及 GNU Radio 4.0（GR4 请使用 OCH `bindings/soapy`） |
| **Python** | **64 位 Python ≥ 3.8**（与 GNU Radio 同一解释器） | 启动时强制检查 64 位指针 |
| **Python 依赖** | `numpy` | 无其他第三方依赖；GRC 使用 GNU Radio 自带环境 |
| **OmniCore Host (OCH)** | **≥ 0.7.0（推荐 1.0.2+，ABI 1）** | 1.0.2 修复了成帧 RX 环形块对齐（消除 ~16.76 s 周期锯齿卡顿） |
| **板端固件** | **Zynq 固件 ≥ v2026.11.07** | 硬件跳频需要 `hop=1`，多板同步需要 `sync=1` |

---

## 安装与快速上手

### 第一步：安装并验证 OmniCore Host（OCH）

从 [OmniCore-SDR-Host Releases](https://github.com/Liren66/OmniCore-SDR-Host/releases) 下载并安装对应平台的最新 OCH 运行库（推荐 `1.0.2+`）：

<details>
<summary><b>Windows x64（安装向导 + libusbK 驱动）</b></summary>

1. 运行 `OmniCoreHost-<版本>-win64-setup.exe`（默认安装至 `C:\Program Files\OmniCore Host` 并加入 `PATH`）。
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
tar -xzf OmniCoreHost-1.0.2-linux-x86_64.tar.gz
sudo mkdir -p /opt/omnicore && sudo mv OmniCoreHost-linux /opt/omnicore/1.0.2
sudo ln -sfn /opt/omnicore/1.0.2/bin/och /usr/local/bin/och
sudo install -m 0644 /opt/omnicore/1.0.2/share/omnicore/60-omnicore.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
och find
```

运行时需要系统已安装 `libusb-1.0-0`。

</details>

<details>
<summary><b>macOS 12+（通用二进制）</b></summary>

```bash
tar -xzf OmniCoreHost-1.0.2-macos-universal.tar.gz
xattr -dr com.apple.quarantine OmniCoreHost-macos
sudo mkdir -p /opt/omnicore && sudo mv OmniCoreHost-macos /opt/omnicore/1.0.2
sudo ln -sfn /opt/omnicore/1.0.2/bin/och /usr/local/bin/och
och find
```

</details>

### 第二步：在 GNU Radio 的 Python 环境中安装 `omnicore-gr`

> **重要**：必须在**运行 GNU Radio 的同一个 Python 环境**中安装本包。Windows 下请打开 **radioconda Prompt**；Linux / macOS 下使用安装有 `gnuradio` 的终端环境。

#### 方式 A：直接安装 Release 预编译包（推荐）

从 [Releases](https://github.com/Liren66/OmniCore-SDR-GNURadio/releases) 下载 `omnicore_gr-0.3.0-py3-none-any.whl` 后执行：

```console
python -c "from gnuradio import gr; print(gr.version())"
python -m pip install --no-deps omnicore_gr-0.3.0-py3-none-any.whl
```

#### 方式 B：从源码安装

```console
git clone https://github.com/Liren66/OmniCore-SDR-GNURadio.git
cd OmniCore-SDR-GNURadio
python -m pip install --no-build-isolation --no-deps .
```

### 第三步：运行首次接收示例

使用自带启动器打开频谱示例（启动器仅对本次进程追加块路径）：

```console
omnicore-grc examples/rx_spectrum.grc
```

已安装包时也可以运行 `python -m omnicore_gr.launcher examples/rx_spectrum.grc`。在 GNU Radio Companion（GRC）中点击 **Execute**（▶），默认以 `4 MS/s` 从 `RX1` 接收并显示 `100 MHz` 中心频谱（可将中心频率改为当地已知信号频点验证）。

#### 可选：永久注册到 `GRC_BLOCKS_PATH`

如果你希望直接从桌面快捷方式、原有 `gnuradio-companion` 命令或 `grcc` 使用 `[OmniCore SDR]` 分类下的模块，打印块目录并添加到用户环境变量 `GRC_BLOCKS_PATH`，重启 GRC 即可：

```console
python -c "import omnicore_gr; from pathlib import Path; print(Path(omnicore_gr.__file__).parent / 'grc')"
```

- **Windows（PowerShell）**：
  ```powershell
  $grc = python -c "import omnicore_gr; from pathlib import Path; print(Path(omnicore_gr.__file__).parent / 'grc')"
  [Environment]::SetEnvironmentVariable("GRC_BLOCKS_PATH", $grc, "User")
  ```
- **Linux / macOS（`~/.bashrc` 或 `~/.zshrc`）**：
  ```bash
  export GRC_BLOCKS_PATH="$(python3 -c 'import omnicore_gr; from pathlib import Path; print(Path(omnicore_gr.__file__).parent / "grc")'):${GRC_BLOCKS_PATH}"
  ```

### 动态库自动查找规则

`omnicore_gr` 会按以下顺序自动定位 OCH 共享库，通常无需手工配置：

1. 若设置环境变量 `OMNICORE_LIBRARY`，直接加载该绝对路径。
2. **Windows**：依次搜索 `PATH` 中 `och.exe` 所在目录和 `C:\Program Files\OmniCore Host\bin\omnicore.dll`，并调用 `os.add_dll_directory()` 注册目录以确保同目录下的 `libusbK.dll` 正常加载。
3. **Linux / macOS**：解析 `och` 命令软链（如 `/usr/local/bin/och` → `/opt/omnicore/<版本>/bin/och`）定位同目录前缀下的 `lib/libomnicore.so.1`（Linux）或 `lib/libomnicore.1.dylib`（macOS），随后扫描 `/opt/omnicore/*/lib/`、`/opt/homebrew/lib`、`/usr/local/lib` 与动态链接器默认路径。

---

## GRC 模块与参数说明

安装后可在 GRC 右侧模块树 **`[OmniCore SDR]`** 分类下找到两个模块：

### 1. `OmniCore Source`（接收）

| 参数 | 类型 / 选项 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `serial` | 字符串 | `''` | USB 序列号；单板留空即可，多板填写 `och find` 输出 |
| `sample_rate` | 整数（Hz） | `4000000` | 采样率，范围 `2,083,334 .. 61,440,000` Hz（见下方说明） |
| `iq_bits` | `12` / `8` | `12` | USB 线格式；`8` bit 模式要求双路收发同时开启（`mask=3`） |
| `mask` | `1` / `2` / `3` | `1` | 通道选择：RX1、RX2、或双通道 RX1+RX2 |
| `frequency` | 整数（Hz） | `100000000` | RX 本振频率，`70 MHz .. 6 GHz`（支持运行中回调/消息更新） |
| `bandwidth` | 整数（Hz） | `3000000` | 模拟射频带宽，`200 kHz .. 56 MHz`（支持运行中更新） |
| `agc` | `0` / `1` / `2` / `3` | `2` | 增益模式：Manual(0)、Fast(1)、Slow(2)、Hybrid(3) |
| `gain1` / `gain2` | 整数（dB） | `30` | 手动增益（`-3 .. 76`，按当前 LO 频段自动限幅，见下表） |
| `dc_correction` *(高级)* | `default` / `on` / `off` | `'default'` | AD9361 RX DC 跟踪校正开关 |
| `iq_correction` *(高级)* | `default` / `on` / `off` | `'default'` | AD9361 RX 正交 IQ 跟踪校正开关 |
| `lo_source` *(高级)* | `internal` / `external` | `'internal'` | RX LO 来源（外部输入需为 2× RF 频率，支持 70 MHz..4 GHz） |
| `reference_source` *(高级)* | `internal` / `external` | `'internal'` | 10 MHz 参考时钟源（J3） |
| `time_source` *(高级)* | `none`/`external`/`internal`/`sync` | `'none'` | 硬件时间基准 PPS 源 |
| `transfer_bytes` / `usb_queue_depth` / `host_buffer_bytes` *(高级)* | 整数（`0`=默认） | `0` | 覆盖底层 OCH USB 传输块大小（16384 倍数）、队列深度（2..128）与环形缓冲 |

- **端口**：可选输入消息端口 `command`（PMT dict）；1 或 2 路 `complex64` 输出（双通道时端口 0 = RX1，端口 1 = RX2；仅选通道 2 时端口 0 = RX2）。

### 2. `OmniCore Sink`（发射）

| 参数 | 类型 / 选项 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `serial` / `sample_rate` / `iq_bits` / `mask` | 同 Source | — | 同板双工时须填写相同序列号（或均留空）、采样率与位宽 |
| `frequency` | 整数（Hz） | `100000000` | TX 本振频率，`70 MHz .. 6 GHz` |
| `bandwidth` | 整数（Hz） | `3000000` | 发射射频带宽，`200 kHz .. 56 MHz` |
| `attenuation1` / `attenuation2` | 实数（dB） | `60` | 发射衰减，`0 .. 89.75 dB`（`0.25 dB` 步进自动量化） |
| `lo_source` / `reference_source` / `time_source` / USB 参数 *(高级)* | 同上 | `'internal'` / `'none'` / `0` | TX LO 源、参考源、时间源与 USB 队列参数 |

- **端口**：1 或 2 路 `complex64` 输入（满量程为 `±1.0`）；可选输入消息端口 `command`（PMT dict）。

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
tx = Sink(mask=1, frequency=2_450_000_000, sample_rate=10_000_000, attenuation1=50.0, graph=tb)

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
# 先读取当前板卡时间，在 0.5 秒后的精确硬件样点时刻开始采集 1,000,000 个样点后自动结束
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
tx = Sink(mask=1, sample_rate=10_000_000, attenuation1=60.0, time_source="internal", graph=tb)
tb.connect(src, tx)
tb.run()
```

### 4. 运行中通过 `command` PMT 消息端口调参

向 `Source` 或 `Sink` 的 `command` 端口发送 PMT 字典（如 `pmt.to_pmt({"freq": 2.4e9, "gain1": 35})`）：

- 通用字段：`freq` / `frequency`、`rate` / `sample_rate`、`bandwidth` / `bw`、`hop_timing`（`{"dwell_us": 100.0, "guard_us": 20.0}`）、`hop_stop`（真值）。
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

---

## 运行机制与边界细节

- **默认关闭 FIR 与采样率下限**：OCH 0.9.0+ 在首次配置时默认关闭 AD9361 硬件 FIR（`fir_enable=0,0`），此时硬件最低采样率为 **`2,083,334` Hz**（推荐 **`≥ 2.5 MS/s`**），最高 **`61.44 MS/s`**。
- **RX 增益频段限幅与 TX 衰减量化**：
  - AD9361 手动 RX 增益上限随本振频段变化：`≤ 1.3 GHz` 为 **`73 dB`**，`1.3–4 GHz` 为 **`71 dB`**，`> 4 GHz` 为 **`62 dB`**，下限 `-3 dB`。插件会在配置前自动限幅取整并打印 `WARNING`，防止 GRC 滑块或跨频段切频触发 OCH 错误停流。
  - TX 衰减自动钳位到 `[0.0, 89.75] dB` 并按 `0.25 dB` 步进量化。
- **RX 标签**：在起始、重配置或不连续位置写入 `omnicore_epoch`、`omnicore_flags`、`rx_freq`；具备硬件时间时写入 `omnicore_ticks`、`rx_rate`、`rx_time`；溢出/不连续附加 `omnicore_host_dropped` 与 `omnicore_device_dropped`（`-1` 表示未知）；突发尾与迟到分别写入 `omnicore_eob`、`omnicore_late`。
- **TX 零前缀行为变更（0.3.0）**：默认**不再**插入 1 个 USB 传输长度的强制零 IQ 前缀（如需旧版行为可传 `zero_prefill=True`）。Sink 在收齐 1 个 USB 传输块的真实数据、收到 `tx_eob` 或流图停止时才触发 `och_start()`，并用最后一个真实样点携带 `OCH_TX_END_OF_BURST` + `och_flush()` + 等待 `OCH_EVENT_TX_BURST_ACK` 收尾。
- **运行中改参退避**：更改采样率、带宽或 TX 运行中改 TX LO 时，OCH 会短暂暂停流并立即返回 `OCH_TIMEOUT`；`work()` 在极短超时下会自动退避 2 ms，避免空转抢占 Python GIL，并在 TX 未启动阶段发生重配置时自动复位预热计数。
- **缓冲与监控**：`Source` 每个输出端口默认设置 GNU Radio 最小缓冲 `DEFAULT_BUFFER_ITEMS = 262,144` 个复样点（2 MiB）。统计监控线程每 0.5 秒按增量输出溢出/欠流 `WARNING`；`Device` 后台线程持续消费 `och_poll_event` 并按级别输出硬件事件日志。

---

## 验证与性能测试

### 1. 无硬件测试

```console
# 仅需 Python + NumPy（不依赖 GNU Radio），含实库 ABI 结构体大小校验（若本机已安装 OCH）
python -m unittest discover -v -s tests -p "test_och_abi.py"

# 在已安装 GNU Radio 3.10 的环境中运行完整调度器回归测试
python -m unittest discover -v -s tests
```

### 2. 接板实机校验

```console
# 双通道 RX 检查（核验样点数、有限值与双路首样点硬件时间戳一致）
python examples/rx_check.py --mask 3 --samples 65536

# Linux 双通道 NVMe 61.44 MS/s 连续录盘基准（加 --tx 可进行实际回放测试，默认衰减 89.75 dB）
python examples/file_stream_check.py /path/to/nvme_dir --format cf32
```

- `examples/tx_tone.grc` 默认从 TX1 发射 1 秒 100 kHz 基带音（LO 1 GHz，衰减 89.75 dB），做射频台架测试时请先接负载或衰减器。
- 若在双路 61.44 MS/s 极限速率下出现 UHSIF 采样边缘误差，可先在终端运行 OCH 1.0.1+ 自带的 `och uhsif-train` 进行自动时序校准。

---

## 常见问题排查

| 现象 | 排查与处理 |
| --- | --- |
| `Cannot load omnicore.dll / libomnicore.so.1` | 确认已安装 64 位 OCH，且 `och` 在 `PATH` 中；非标准路径可设置环境变量 `OMNICORE_LIBRARY` 指向共享库绝对路径 |
| `Expected 64-bit OmniCore Host >= 0.7.0` | 运行的 Python 不是 64 位，或系统加载了旧版 0.6.x OCH 动态库 |
| GRC 找不到 OmniCore Source / Sink | 使用 `omnicore-grc` 启动，或将 `omnicore_gr/grc` 路径加入用户环境变量 `GRC_BLOCKS_PATH` |
| 全双工报 `Use at most one Source and one Sink` 或采样率冲突 | 同一流图共板收发时，两个块必须使用相同的 `sample_rate`、`iq_bits` 与 `serial`；同一进程多流图需传 `graph=tb` |
| `8-bit USB IQ` 报错 | 8 位线格式要求 `mask=3` 且 Source 与 Sink 同时配置双通道 |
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
