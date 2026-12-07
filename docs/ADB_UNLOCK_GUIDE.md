# 开启搜狗糖猫词典笔 S10 (`TR205`) 的 ADB Root 调试权限

> [!IMPORTANT]
> 本项目仅使用标准 USB ADB 权限读写 `/userdata` 并执行无损双系统挂载，**不需要拆机、不需要短接 MaskROM、不要求关机按音量键进刷机口，也不修改原厂 `/oem` 或根分区**。  
> `TR205` (`TMOS 1.5.1`) 启用 ADB 后，默认即为 **`uid=0(root)` Buildroot Shell**，一条线即可完成备份与改造。

---

## 一、踩坑前置提醒（务必先看）

1. **线材与 USB 口（最常见坑）**：
   - 必须使用**带数据传输能力（D+/D-）的 USB-C 数据线**，并**直连电脑主板或 Mac 本体 USB 口**；
   - 经实测，部分廉价 USB Hub / 扩展坞会导致 Windows 设备管理器报错 **`代码 10`（设备无法启动）** 或反复掉线，更换直连主板口后立刻恢复正常。
2. **不要关机按音量键**：
   - `TR205` 关机状态下按住 `音量+` 或 `音量-` 插线不会弹出常规 ADB，开启 ADB 必须在开机状态下从原厂设置菜单进入。
3. **未解锁 vs 已解锁 USB ID 对照**：
   - **未开启 ADB**：枚举为 `USB\VID_2207&PID_0001`（`MTP USB Device` / `TEEMO DICPEN`），只能看到 MTP 盘符；
   - **已开启 ADB**：切换为 **`USB\VID_2207&PID_0011`（`ADB Interface`）**。

---

## 二、词典笔端开启 ADB 的真实步骤（含通用工程密码）

1. 词典笔正常开机，等待进入搜狗原厂主界面；
2. 进入 **「设置」 → 「关于本机」**（核对型号 `TR205`、系统版本 `TMOS 1.5.1`）；
3. 找到 **「序列号」** 条目，**连续快速点击「序列号」多次**，屏幕会弹出一个 **9 位纯数字密码键盘**；
4. 输入 **`TR205` 全同型号通用工程/Root 密码**：
   ```text
   741258963
   ```
   > 记忆技巧：九宫格数字键盘从上到下**竖着三列依次输入**（`7-4-1`、`2-5-8`、`9-6-3`）。该密码为 `TR205` 原厂统一工程口令，无需按设备序列号单独算号。
5. 密码验证通过后进入隐藏工程调试界面，**打开「ADB 调试 / USB 调试」开关**。
6. 用 USB-C 数据线直连电脑，系统硬件指纹会从 `VID_2207&PID_0001` 自动切换为 **`VID_2207&PID_0011`**。

---

## 三、电脑端验证 ADB（Windows & macOS 通用）

### 方式 1：Windows 10 / 11

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check_adb.ps1
```

- **若 `adb devices` 为空**：打开 **设备管理器**，确认已从 `PID_0001` 变为 `PID_0011`；若看到带黄色感叹号的 `ADB Interface`，通过 **Windows 更新 → 可选更新 → 驱动程序更新** 安装 Google WinUSB / Android ADB 驱动，或换直连主板 USB 口。

### 方式 2：macOS (Apple Silicon / Intel)

```bash
bash ./scripts/check_adb.sh
```
（也可预先执行 `brew install android-platform-tools` 安装 `adb`。）

- `check_adb.sh` 会自动拉取 Google 官方 macOS 版 `platform-tools`（若未安装），并用 `ioreg -p IOUSB` 检测 `VID_2207`：若仍停留在 `PID 0x0001` 会提示你在笔端输入密码 `741258963` 切换。

### 通过标准

探测脚本输出 JSON 中满足以下三项即算彻底打通：
- `"ok": true`
- `"arch": "aarch64"`
- `"sg_launch_hook_present": true`

---

## 四、常见问题 FAQ

- **Q：为什么 `adb shell getprop` / `wm` / `adb reverse` 提示 `not found` 或 `error: closed`？**  
  A：完全正常！`TR205` 跑的是 **Rockchip RK3326 Buildroot Linux 4.4.189 (`aarch64`)** 配合原生 Qt5，并非标准 Android 框架，因此没有 Android 的 `getprop`/`wm` 命令，其精简版 `/usr/bin/adbd` 也不支持 `adb reverse`。日常部署只使用 `adb push` 与 `adb shell`，无线通信通过同一局域网 **Wi-Fi（UDP 零配置自动发现）** 与 **经典蓝牙 SPP（Channel 1）** 完成。
- **Q：刷完想 2 秒退回纯原厂查词模式怎么办？**  
  A：插上 USB 数据线运行：
  - Windows：`.\scripts\flash_pen.ps1 -UninstallHook`
  - macOS：`bash ./scripts/flash_pen.sh --uninstall-hook`
  删除 `/userdata/system/dicpen` 并重启，立即回到 100% 原厂系统。
