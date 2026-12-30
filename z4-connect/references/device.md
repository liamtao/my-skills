# 家中极空间 Z4 设备档案

2026-12-30 在家庭局域网核对。以下参数仅适用于 Ben 的这台设备。

| 项目 | 记录 |
| --- | --- |
| 型号与主机名 | 极空间 Z4，`Z4-9S2X` |
| CPU | Intel Celeron J4125 @ 2.00 GHz，系统可见 4 个逻辑处理器 |
| 内存 | Linux 报告 MemTotal 3,845,632 KiB，约 3.67 GiB |
| 系统 | ZOS GNU/Linux，Debian 系，内核 5.8.18-z4-generic+ |
| 平台 | x86_64，容器镜像选择 linux/amd64 |
| 局域网 | `192.168.5.28`，HTTPS 443、SMB 445、SSH 10000 |
| Mac 个人共享 | `smb://192.168.5.28/135XXXX9330`，用连接脚本返回的挂载点访问 |
| Btrfs 数据卷 | `/data_2CKXWVGT`、`/data_VDGA7GPD` |

在 Mac 复核设备身份和卷挂载情况：

```sh
python3 "$HOME/.skills-manager/skills/z4-connect/scripts/z4_connect.py" ssh 'hostname; uname -mr; nproc; grep MemTotal /proc/meminfo; findmnt -t btrfs -no TARGET'
```

主机名与预期不符时先确认连接对象。个人共享可聚合不同卷上的目录。容器挂载来源以 NAS 上的 Docker 查询为准，不能把 Mac 的 /Volumes 路径或脱敏共享名拼成 NAS 绝对路径。
