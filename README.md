# LEDE x86-64 · AdGuard Home

[![Build LEDE x86-64](https://github.com/xuncv/LEDE-x86-64/actions/workflows/build.yml/badge.svg)](https://github.com/xuncv/LEDE-x86-64/actions/workflows/build.yml)

基于固定版本的 [Lean LEDE](https://github.com/coolsnowwolf/lede) 构建 `x86/64 generic`，包含中文 LuCI、AdGuard Home、SSR Plus、SQM 和 WireGuard。保留 BIOS、UEFI 两种启动方式，以及 ext4、SquashFS 两种根文件系统。内核分区 64 MiB，根分区 512 MiB。

**测试镜像，不是正式发行版。** 自动构建通过不表示已完成虚拟机启动验证。组合镜像是整盘镜像，不要向存有数据的磁盘写入。首次启动请使用隔离网络，先确认密码、管理地址和 DHCP 设置。

## 下载和选镜像

[查看成功构建](https://github.com/xuncv/LEDE-x86-64/actions/workflows/build.yml?query=is%3Asuccess) · [6.18.69 验证记录](https://github.com/xuncv/LEDE-x86-64/actions/runs/50606382839)

登录 GitHub，选择含 **Upload test images** 成功步骤的运行，在 **Summary → Artifacts** 下载 `x86-64-…-test-…`。没有上游变化时，定时检查可能成功但没有产物；找上一次完整构建或手动重建。测试包保留 7 天。不要下载绿色 Code 菜单里的源码 ZIP 作为镜像。

| 用途 | BIOS / Legacy | UEFI |
| --- | --- | --- |
| 物理机，SquashFS 只读基础系统 + 可写 overlay | `*-squashfs-combined.img.gz` | `*-squashfs-combined-efi.img.gz` |
| 物理机，ext4 可写根文件系统 | `*-ext4-combined.img.gz` | `*-ext4-combined-efi.img.gz` |
| VMware，SquashFS 磁盘 | `*-bios.vmdk` | `*-uefi.vmdk` |

先验证外层下载摘要（若提供），解包后在包内运行 `sha256sum -c SHA256SUMS`。VMDK 为 streamOptimized，按虚拟化平台要求导入或转换为运行磁盘，选择匹配的固件启动模式。`qemu-img compare` 验证的是磁盘内容，不是虚拟机启动或网卡顺序。先用隔离的虚拟交换机确认 LAN/WAN，切勿直接桥接到生产网络。

本项目显式选择 OPKG/IPK。`adguardhome-ipks-x86_64.zip` 是附加软件包，不是磁盘镜像。只在架构、软件源、依赖和包格式匹配的系统使用，不要强装到 APK 系统。

## GitHub Actions

在 **Actions → Build LEDE x86-64 → Run workflow** 选择 `mode`：

- `stable`（默认）：按仓库里的 `SOURCES.sha256` 和 `ADGUARD.sha256` 构建，内核固定为 6.18.66。
- `latest`：一次锁定 Lean 和四个 feeds 默认分支的提交，核对 GitHub 源归档的提交标识，记录首次获取的 SHA256；从对应配方读取 Linux 6.18.y、Go、AdGuard Home 和前端的预期哈希。内核跨系列或配方无法识别时中止。首次记录归档散列不等于独立审核上游代码。

每天北京时间 02:17 检查更新（GitHub 可能延迟）。定时任务遇到与稳定版相同的输入，或当前项目提交最近成功检查过的相同 Latest 组合时跳过；手动运行不跳过。候选清单只写入临时工作副本，不提交、不自动晋升为 Stable。

成功后登录 GitHub，在该次运行的 **Summary → Artifacts** 下载测试包（保留 7 天）。解压后运行 `sha256sum -c SHA256SUMS`。`build.json` 记录仓库、提交、运行和内核版本，另附实际源码清单、配置种子和 `packages.manifest`。不创建 Release，不上传私钥。签名密钥每次独立生成，不构成长期升级信任链。

仅支持 GitHub 托管的 Ubuntu 24.04 临时环境，工作流会按需移除预装的无关 SDK。无需配置 Secrets。

## 本地构建

使用 Linux x86_64 普通用户、Python 3.11 以上、区分大小写且不含空格的全新工作目录，建议至少 50 GiB 可用空间。依赖见 [工作流](.github/workflows/build.yml) 的 `apt-get install` 列表。不要在本机执行工作流的空间清理命令。

```bash
bash scripts/fetch.sh list
JOBS=4 bash build.sh all
(cd output && sha256sum -c SHA256SUMS)
```

也可依次执行 `bash build.sh prepare`、`bash build.sh download`、`bash build.sh compile`、`bash build.sh verify`。`download` 显式获取宿主 Go 编译器和引导源码，因为普通 `make download` 可能略过仅用于构建的依赖。`compile` 在首次运行时会自动补做未完成的下载步骤，并在编译前重新校验归档。

准备失败请检查 `logs/feeds.log`、`logs/config.log`，换干净目录重新准备。下载失败请检查 `logs/golang.log` 和 `logs/download.log`，修正后重跑 `download`；编译失败请查看 `logs/world.log`，修正后重跑 `compile`。脚本不覆盖已有 `output/`。

- [SOURCES.sha256](SOURCES.sha256)：Lean、四个 feeds 的提交与归档校验值，以及 Linux 6.18.66。默认从 GitHub 和 kernel.org 获取，可用 `KERNEL_BASE` 指定包含 `v6.x/` 的 HTTPS 内核镜像根地址。校验不符时停止，不能跳过。
- [x86.config](x86.config)：源自 AdGuard Home 版的 `config.buildinfo`，不是完整 `.config`。`make defconfig` 后检查选项和关键依赖。仅对 `fortify-headers` 修正 `.tar.zst` 文件名并校验修改后配方。
- [ADGUARD.sha256](ADGUARD.sha256)：额外核对 AdGuard Home 0.107.79、前端及 Go 源归档。软件包编译仍需联网。这些固定输入不保证两次构建的镜像字节完全一致。

## 本地输出

| `output/` 中的文件 | 内容 |
| --- | --- |
| `*-combined.img.gz`、`*-combined-efi.img.gz` | BIOS、UEFI 下的 ext4 和 SquashFS 组合镜像，共四份 |
| `lean-x86_64-adguard-{bios,uefi}.vmdk` | 两份由 SquashFS 整盘镜像转换的 streamOptimized 磁盘，使用 LSI Logic |
| `adguardhome-ipks-x86_64.zip` | AdGuard Home 及 LuCI 插件 IPK，未包含完整依赖树 |
| `packages.manifest`、`SHA256SUMS` | 软件包版本和产物校验值 |

校验包含镜像散列、本次构建公钥验签、分区类型、文件系统标记、EFI 引导文件、SquashFS 关键文件及 `qemu-img compare`。不挂载磁盘，不测试启动、联网、AdGuard Home Web 服务或在线升级。

## 来源与许可

**二进制再分发复核尚未完成。** 6.18.69 的测试清单含 [AdGuard Home 0.107.79-1](https://github.com/coolsnowwolf/packages/blob/aee39188ccfcf997dba0fd46b66fda0186f139aa/net/adguardhome/Makefile)（配方声明 GPL-3.0-only，另下载前端）、`intel-microcode`、`amd64-microcode`、`bnx2-firmware` 和 `bnx2x-firmware`。须核对每种微码和固件的许可文本及通知，保留包含前端、补丁和构建脚本的对应源码，并检查完整包清单。公开 Artifact 也可能构成分发，7 天保留期及校验表不能代替许可和源码义务。未完成复核前不要转发镜像或创建正式 Release。

本仓库的原创构建脚本、测试和文档采用 [GPL-2.0-or-later](LICENSE)。下载脚本改自 [xuncv/TB-RK3399ProD-LEDE](https://github.com/xuncv/TB-RK3399ProD-LEDE/blob/a3fd70f3e748479668e151eb4cece8190b4b360b/scripts/fetch.sh)，沿用相同许可。上游 LEDE、feeds、Linux 和软件包各自保留适用许可。分发固件时另需处理第三方许可、对应源码及构建材料义务。
