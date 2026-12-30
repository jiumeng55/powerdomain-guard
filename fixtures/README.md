# 测试夹具说明（全部由官方嘉立创EDA专业版 CLI 在赛事期间真实生成）

本目录中的 3 个 `.eprj3` 工程不是手工伪造的 JSON 拼图，而是通过 `scripts/build_fixtures.py` 调用官方桌面客户端 `lceda-pro` 的 `open` 和 `invoke`（内部使用 `dmt_Project.createProject` / `dmt_Board.createBoard` / `sch_SourcePrimitiveComponent.add` / `sch_SourcePrimitiveWire.add` / `sch_SourcePin.setNoConnect` 等 Source API）实时放置立创商城真实器件并连线生成。

每个夹具目录下的 `baseline_cli_netlist.json` 是官方 `sch_ManufactureData.getNetlistFile` 导出的原始 JSON 网表。`parser_verification.json` 记录了离线解析器与这些官方基准网表的逐引脚核对结果（当前全部 **0 差异**）。

## 目录与电路说明

> 各工程目录遵循官方 `.eprj3` 文件夹格式：目录名 = `.eprj3` 清单文件名 = 工程内部名称。

### A — `A_typec_liion_fault/`：Type-C 锂电充电多电源板（正样本，含注入缺陷）

- 拓扑：Type-C `TYPE-C-31-M-12`（CC1/CC2 各 5.1kΩ 下拉，`VBUS_5V` 输出）→ TP4056 充电（PROG 2kΩ，BAT 输出到 `BAT+`）→ XB7608A 锂电保护（VDD 经 1kΩ 接 `BAT+`、0.1µF 到电池负极 `B_MINUS`；VM 为保护后系统地 `GND`）+ 锂电池 PH2.0 连接器 `J`（`BAT+` / `B_MINUS`）。
- 后级稳压：ME6211C33M5G（`VIN` 与 `CE` 接 `VBUS_5V`）输出 `+3V3`；MCU `ATTINY13A-SSU`（VCC=`+3V3`）与 EEPROM `AT24C02`（VCC=`+3V3`）组成 I²C 总线 `SDA`/`SCL`。
- **注入缺陷 1**：I²C 上拉电阻（`r_pu_sda`、`r_pu_scl` 角色，1kΩ）上拉端接到了 **`VBUS_5V`** 而非 `+3V3`。当 3.3V 稳压器未建立输出（如 LDO 关断/过流保护）而 USB 5V 仍供电时，电流经上拉电阻与 MCU/EEPROM 的 IO ESD 二极管向未上电的 `+3V3` 倒灌。
- **注入缺陷 2**：`VBUS_5V` 与电池正极 `BAT+` 之间跨接了 **0Ω 桥接电阻** `r_usb_bridge`（角色），绕过了 TP4056 充电管理。插 USB 时 5V 直接加在电池正极（过压/失控充电风险）；拔 USB 时电池电压反向倒灌 USB VBUS。

### B — `B_uart_5v_3v3_fault/`：CH340C 5V USB 串口与 3.3V MCU 通信板（正样本，含注入缺陷）

- 拓扑：Type-C `VBUS_5V` 直接给 `CH340C`（USB 转串口）的 `VCC` 供电，`V3` 脚按手册外接 0.1µF 电容到 `GND`，D+/D- 连接 USB-C 数据脚。电池接口 `VBAT` 经 ME6211 LDO 输出 `+3V3` 给 `ATTINY13A` MCU 供电。CH340C 的 `TXD`（5V 电平推挽输出）连接 MCU 的串口接收输入网络 `UART_RX`。
- **注入缺陷 1（推挽跨域倒灌）**：当电池供电 LDO 未建立 `+3V3`（或 3.3V 电源轨关断），而 USB 已插入使 CH340C 上电时，CH340C `TXD` 输出高电平经 MCU 输入脚 ESD 二极管向未上电的 `+3V3` 倒灌。该类问题需电平转换或限流/钳位方案，本作品将其作为人工建议案例（不虚报为可一键改网修复）。
- **注入缺陷 2（上拉跨域）**：MCU `RESET#` 网络 `RST_N` 的上拉电阻 `r_pu_rst`（1kΩ）接到了 `VBUS_5V`（5V），而非 MCU 的供电轨 `+3V3`。属于可自动修复的「跨域上拉改轨」类型。

### C — `C_protected_ok/`：负样本正确设计板

- 与 A 相同的器件与电源树，但：
  - `SDA`/`SCL` 上拉电阻正确接到目标电源轨 **`+3V3`**；
  - **没有** VBUS 与 BAT+ 之间的桥接电阻，锂电池正极只经 TP4056 的 `BAT` 脚充电（TP4056 在 VBUS 掉电时反向阻断，仅 µA 级静态电流，不构成 USB VBUS 倒灌）；
  - 锂电池负极与系统地分别接在 XB7608A 的保护 MOS 两侧，未被短接。
- 期望结果：在全部预设供电工况下，倒灌检测器输出 **0 条风险**，正常供电连通性保持 100%。

## 重新生成方法

```bash
# 需本机已安装嘉立创EDA专业版桌面客户端 v4.1.118+（无需登录在线账号，半离线模式即可）
python scripts/build_fixtures.py
```
