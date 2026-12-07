# 搜狗糖猫词典笔 S10 (`TR205`) 原厂全量备份与无损恢复手册

## 一、为什么改造前必须先运行备份

运行 `.\scripts\backup_factory.ps1` 会从**你自己的这支词典笔**提取以下分区与系统配置归档到本机 `backups/`（已加入 `.gitignore`，切勿上传公开仓库）：
- GPT 与 Bootloader：`mmcblk1_gpt_idbloader.img`、`p01_uboot.img`、`p02_trust.img`、`p03_misc.img`
- 内核与恢复分区：`p04_boot.img`、`p05_recovery.img`、`p06_backup.img`
- 系统关键分区：`p07_oem.img`、`rootfs_etc.tar.gz`、`oem_scripts_and_sogou_etc.tar.gz`、`userdata_cfg_and_state.tar.gz`、`dicpen.factory.bin`
- 全量校验清单一并写入 `backups\SHA256SUMS.txt`。

---

## 二、级别 1：2 秒无损退回原厂模式（最常用）

Vibe Coding 魔棒**不修改 `/oem`、`/boot` 或根分区系统二进制**，仅在 `/userdata/vibewand/` 存放程序，并通过原厂 `/oem/bin/sg_launch.sh` 预留的 `/userdata/system/dicpen` 挂载启动。

随时执行以下命令（或运行 `.\scripts\flash_pen.ps1 -UninstallHook`）即可 **100% 恢复纯原厂开机状态**：

```powershell
.\tools\platform-tools\adb.exe shell "rm -f /userdata/system/dicpen && sync && reboot"
```

---

## 三、级别 2：还原 `/etc`、`/userdata/cfg` 或单个原厂分区

还原任意分区前，务必先校验 `backups\SHA256SUMS.txt`：

```powershell
python -X utf8 -u -c "import hashlib, pathlib; b=pathlib.Path('backups'); lines=(b/'SHA256SUMS.txt').read_text('utf-8').strip().splitlines(); bad=[l for l in lines if hashlib.sha256((b/l.split()[1]).read_bytes()).hexdigest()!=l.split()[0]]; print('ALL OK!' if not bad else bad)"
```

若曾开启过 `sogou-revival` 修改过 `/etc/hosts` 与本地自签根证书，可运行：

```powershell
python -X utf8 -u sogou-revival\pen_revival_ctl.py --mode off
```
