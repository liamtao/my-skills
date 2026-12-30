# Z4 Docker 管理

2026-12-30 核对。Docker Engine 20.10.2。SSH 提权环境中未找到 `docker compose` 和 `docker-compose`。可用 Docker CLI 查看运行配置。有 Compose 项目的服务，先确认原项目和管理入口，以免创建重复实例。

## 在 Mac 查实时配置

```sh
Z4="$HOME/.skills-manager/skills/z4-connect/scripts/z4_connect.py"
python3 "$Z4" ssh --sudo 'docker ps -a --format "{{.Names}}  {{.Status}}  {{.Ports}}"'
python3 "$Z4" ssh --sudo 'docker inspect --format "{{.Config.Image}} {{.Image}} {{.HostConfig.RestartPolicy.Name}} {{json .NetworkSettings.Ports}} {{range \$k, \$v := .NetworkSettings.Networks}}{{\$k}} {{end}}" ezbookkeeping'
python3 "$Z4" ssh --sudo 'docker inspect --format "{{range .Mounts}}{{println .Type .Source .Destination .RW}}{{end}}" ezbookkeeping' | sed -E 's|/([0-9]{11})/|/<用户>/|g'
```

将示例中的 ezbookkeeping 换成清单中核实过的容器名。最后一列 RW 为 false 表示只读。只查询任务需要的字段，避免输出完整 inspect、环境变量、密钥或订阅内容。输出中的脱敏路径不能直接用于创建挂载。

## 运行中容器快照

端口按宿主机 → 容器列出。LAN 表示绑定 192.168.5.28，通配表示所有 IPv4 接口。host 网络直接使用宿主机网络。目录为定位线索，大小写须保留。

| 容器 | 端口或网络 | 挂载与用途 |
| --- | --- | --- |
| ezbookkeeping | LAN 58092 → 8080 | 个人 docker/ezbookkeeping 下的 data、storage 和只读 secret_key，独立网络 ezbookkeeping-net |
| musiccenter-songloft | LAN 58091 → 58091 | docker/Songloft/data → /app/data，Music → /app/music |
| z4-mihomo | LAN 7890、9090 同端口 | docker/z4-mihomo/config → /root/.config/mihomo |
| crontab-ui-service | 通配 8073 → 8000 | docker/crontab-ui 下的 crontabs、db、scripts |
| cookiecloud-app | 通配 8088 → 8088 | docker/cookiecloud/data → /data/api/data |
| minio | 通配 39000–39001 同端口 | 第二个卷 /data_VDGA7GPD 上的 docker/minio-hdd → /data |
| wolweb | host | docker/wolweb/devices.json → /wolweb/devices.json |
| gdy666_lucky | host | docker/goodluck → /goodluck |
| videodownloader | z4-video-internal，未发布端口 | /inbox 来自公共 Local/LocalVideo/0_inbox，另挂载 /session 和配置文件 |
| videodownloader-mihomo | z4-video-egress，未发布端口 | 独立配置卷和 /state，与 z4-mihomo 分开管理 |

快照中 wolweb、cookiecloud-app、minio、gdy666_lucky 使用 always，其余六个使用 unless-stopped。未列出已停止或仅创建的容器，命名和端口规划前查看完整清单。

## 变更与验收

1. 确认用户指定的服务和操作。先核对镜像摘要或 ID、网络、绑定地址、挂载读写权限、重启策略和原部署文件。检查宿主机监听端口时也要考虑 host 网络服务。
2. 新部署先确认目标卷和目录属主，按应用要求准备持久化目录。仅供家庭局域网访问的服务优先显式绑定 NAS 的 LAN 地址。选定版本，按需设置日志轮转、健康检查和重启策略。已有目录或命名卷先核对用途。
3. 仅重启时使用 `docker restart 容器名`。更换镜像或改变端口和挂载需要按原配置重建。重建前保留旧镜像、可复现配置及一致的数据副本。数据库按应用要求暂停写入或使用原生备份。不要顺带清理卷或其他容器。
4. 变更后核对目标容器状态、端口和挂载，验证对应业务入口。以 ezBookkeeping 为例，在 Mac 执行 `curl -fsS http://192.168.5.28:58092/healthz.json`。若版本涉及数据迁移，回退前确认旧版能读取当前数据，必要时使用配套备份。
