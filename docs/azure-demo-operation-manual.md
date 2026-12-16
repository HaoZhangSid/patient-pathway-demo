# Azure 公网演示维护说明

最后更新：2026-11-19

## 使用说明入口

队友实际操作请直接看产品内手册：[中文](https://patient-pathway-demo-azure.azurewebsites.net/help?lang=zh) / [English](https://patient-pathway-demo-azure.azurewebsites.net/help?lang=en)。手册覆盖逐步生成、审核发布、只读回看、患者页面和知识库；两种语言随产品操作变化一起更新。

本文件只保留部署和维护信息，不另存一套操作教程。

## 当前服务

- 公网地址：<https://patient-pathway-demo-azure.azurewebsites.net/>
- Azure Web App：`patient-pathway-demo-azure`。
- 资源组：`Hao`；区域：Sweden Central；计划：Linux App Service B1。
- 健康检查：<https://patient-pathway-demo-azure.azurewebsites.net/api/health>。返回 `"status":"ok"` 表示应用已启动。
- 登录账号和模型密钥保存在 Azure 应用设置：`PATHWAY_DEMO_ACCESS_USERNAME`、`PATHWAY_DEMO_ACCESS_PASSWORD`、`PATHWAY_API_KEY`。不要把具体值写入手册或提交到 GitHub；访问者向演示负责人领取账号。

## 数据保留与发布

- 病例库：`/home/pathway-data/demo.sqlite3`；知识库：`/home/pathway-data/knowledge-admin.sqlite3`。这是持久目录，不能删除，也不能在发布时被演示种子覆盖。
- 当前合成测试阶段按用户2026-11-19要求不自动备份；更新、测试和重启不复制整库，不另存测试数据库副本。
- 部署完成后检查健康接口、实际页面及本次修改的资源，不能只看部署命令退出码。不要为一次部署重复提交多个部署任务。
- Windows打包时须保留 `.gitattributes` 对 `*.sh` 的LF换行约束，并检查ZIP内的 `deploy/azure-startup.sh` 不含CRLF。否则Linux会将 `pipefail` 后的回车当成参数，导致服务启动失败。
- 发布通常不需要重置病例、重新生成内容或重新发布患者资料；页面代码更新和病例进度是两件事。

## 无法访问时

- `401 Unauthorized` 表示登录未通过，重新输入负责人提供的账号。
- `503` 可能发生在部署或重启期间；稍候刷新。持续出现时，先查健康接口，再查看 Azure 应用日志。
- 页面仍像旧版时，确认访问的是上方 Azure 地址，再强制刷新。

当前环境只使用合成病例做概念演示，不连接真实医院系统。

## 甲骨文云演示（2026-12-08 新增）

- 地址：<https://pathmate.129-151-208-3.nip.io/>（医护端 `/clinician`，患者端 `/patient/syn-patient-flu-001`，手册 `/help?lang=zh`）。需要登录，账号写在服务器配置里，不写进仓库。
- 服务器：甲骨文免费 Ubuntu 24.04 小机器（1GB 内存），`ssh -i ~/.ssh/oracle_ielts ubuntu@129.151.208.3`。
- 同一台机器上还跑着英文测试网站 IELTS Final Test（`/opt/ielts-final`，服务 `ielts-final`，内部端口 3000，地址 <https://129-151-208-3.nip.io/>）。维护 PathMate 时不能改动它的目录、服务和 Caddy 配置块。
- PathMate 的文件：代码在 `/opt/pathway/app`，Python 环境在 `/opt/pathway/venv`，病例库和知识库在 `/opt/pathway/data`（持久保存，更新代码时不覆盖），配置在 `/opt/pathway/.env`（模型密钥和登录账号，权限 600）。
- 运行方式：系统服务 `pathway`，只监听服务器内部的 `127.0.0.1:8782`，内存上限 450MB；由 Caddy 在 `/etc/caddy/Caddyfile` 末尾的 `pathmate.129-151-208-3.nip.io` 配置块转发，并自动申请 HTTPS 证书。加这个配置块之前的原文件保存在 `/etc/caddy/Caddyfile.before-pathway`。
- 查看登录账号：`sudo grep DEMO_ACCESS /opt/pathway/.env`。
- 更新页面代码：把 `pathway_generator` 打包上传，解压到 `/opt/pathway/app`，再执行 `sudo chown -R pathway:pathway /opt/pathway/app`。只改了前端文件时不用重启；改了 Python 代码要执行 `sudo systemctl restart pathway`。之后检查 `/api/health`、实际页面，以及英文网站仍返回 200。
- 更新病例库（本地重新生成了流感过程、需要线上同步时）：先用 `VACUUM INTO` 从本地病例库导出一份副本到 `E:/Temp/patient-pathway-tests/`，再在副本里删掉 `syn-patient-flu-001` 以外的病人数据（各表 `patient_id`，`demo_branches` 用 `branch_patient_id`），然后再执行一次 `VACUUM`，副本大约 60MB。上传后停止 `pathway` 服务，替换 `/opt/pathway/data/demo.sqlite3`，同时删掉同名的 `-wal`/`-shm` 文件，再改所有者并启动服务。这样做会清掉线上的已读状态和语言偏好；知识库 `knowledge-admin.sqlite3` 不动。
- 修改 Caddy 配置后，先运行 `sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile`，再用 `sudo systemctl reload caddy` 平滑重载，不要用 restart。
