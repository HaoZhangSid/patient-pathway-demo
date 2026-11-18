# Azure 公网演示维护说明

最后更新：2026-11-18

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
- 更新前分别对两个数据库做 SQLite 一致性备份，放到 `/home/pathway-data/backups/` 下带时间的目录，并在当前进度表记录备份位置。不要直接复制仍在写入的数据库文件。
- 最新一次已记录的发布前备份：`/home/pathway-data/backups/before-deploy-032fb7f-20261118T085440Z`。它是当时的备份，不代替下一次发布前的新备份。
- 部署完成后检查健康接口、实际页面及本次修改的资源，不能只看部署命令退出码。不要为一次部署重复提交多个部署任务。
- Windows打包时须保留 `.gitattributes` 对 `*.sh` 的LF换行约束，并检查ZIP内的 `deploy/azure-startup.sh` 不含CRLF。否则Linux会将 `pipefail` 后的回车当成参数，导致服务启动失败。
- 发布通常不需要重置病例、重新生成内容或重新发布患者资料；页面代码更新和病例进度是两件事。

## 无法访问时

- `401 Unauthorized` 表示登录未通过，重新输入负责人提供的账号。
- `503` 可能发生在部署或重启期间；稍候刷新。持续出现时，先查健康接口，再查看 Azure 应用日志。
- 页面仍像旧版时，确认访问的是上方 Azure 地址，再强制刷新。

当前环境只使用合成病例做概念演示，不连接真实医院系统。
