# Azure 公网演示操作手册

最后更新：2026-11-18

## 1. 演示地址

公网地址：

https://patient-pathway-demo-azure.azurewebsites.net/

登录信息：

- 用户名：`admin`
- 密码：`admin123`

这是概念演示账号，不是正式医疗系统账号。不要在这个演示环境中放入真实患者资料。

## 2. 登录方式

打开上面的地址后，浏览器会弹出登录框。输入用户名和密码即可。

如果页面显示 `401 Unauthorized`，说明尚未通过登录，不代表应用宕机。重新输入上面的账号即可。

应用健康检查地址是：

https://patient-pathway-demo-azure.azurewebsites.net/api/health

返回包含 `"status":"ok"` 时，表示服务已经启动。

## 3. 医护端演示

医护端地址：

https://patient-pathway-demo-azure.azurewebsites.net/clinician

常用操作顺序：

1. 打开医护端，选择病例。
2. 点击接收下一条来源记录。
3. 阅读来源记录和系统整理出的患者内容。
4. 确认或修改患者可见的标题、说明和行动提示。
5. 点击发布。
6. 打开患者端并刷新，确认患者页面已经出现这次发布的内容。

医护端的发布才会改变患者端。只查看来源、只打开提案或只编辑草稿，都不会直接改变患者页面。

## 4. 两个患者端入口

### 流感病例

https://patient-pathway-demo-azure.azurewebsites.net/patient/syn-patient-flu-001

适合演示：

- 初次联系和预约准备；
- 鼻拭子采样；
- 等待报告；
- 甲型流感报告；
- 医生电话解释；
- 居家护理和护士随访；
- 护理结束。

### 1 型糖尿病伴糖尿病足病例

https://patient-pathway-demo-azure.azurewebsites.net/patient/syn-patient-t1d-foot-001

适合演示：

- 糖尿病长期护理；
- 足部问题和检查；
- 住院与清创术；
- 抗菌药物和出院安排；
- 家庭换药和伤口门诊；
- 急性足部问题结束后继续长期糖尿病护理。

## 5. 患者端页面

打开任一患者页后，顶部导航包含：

- `Home`：当前阶段、下一步和近期完成事项；
- `My care`：当前护理内容；
- `Appointments`：预约时间、地点、准备事项和变更；
- `Reports`：检查报告及其状态；
- `History`：按时间查看完整历史；
- `Health profile`：患者档案中目前有记录的健康情况；
- `New information`：最近发布的新内容；
- `Contact`：记录中提供的联系和回电入口。

患者首页优先显示当前要做的事或正在等待的事。已经结束的历史记录仍然保留，可以在对应页面查看。

页面中的时间按芬兰本地时间显示，并会注明 `All times are local to Finland.`。

## 6. 手动回看每个阶段

无需同时操作医护端和患者端。打开患者回放地址即可：

- 流感：<https://patient-pathway-demo-azure.azurewebsites.net/patient/syn-patient-flu-001/playback?mode=source&step=0>
- 糖尿病：<https://patient-pathway-demo-azure.azurewebsites.net/patient/syn-patient-t1d-foot-001/playback?mode=source&step=0>

底部独立的 `Read-only review` 工具条用于检查，普通患者地址不显示它。

1. `Next` 前进一步；`Previous` 后退一步。不提供自动播放。
2. 点 `Options` 展开选项；在 `Choose a source record` 中直接跳到某条来源。
3. 可在上方患者导航打开 `Reports`、`Appointments` 或 `History`，继续查看选中步骤在各页的内容。
4. 检查工具条会说明当前页面相比刚才的步骤是否有可见变化。部分预约或补充记录不会改变首页，此时可打开相应页面或详情；没有变化不代表切换失败。
5. `Exit review` 回到当前正式患者页面。

`What are you reviewing?` 有两种明确不同的模式：

- `Published versions (what patients saw)`：实际保存过的发布版本。一次完整历史导入后只发布一次，就只有一个版本；不能据此判断病例只有一步。
- `Source records (reconstructed)`：根据已批准事实，按来源截止点重建的完整步骤，适合检查记录逐渐到达时页面怎样变化；它不是患者真实发布历史，也不会重新调用AI生成。

上述直达链接明确选择来源重建。未指定模式的回放链接默认打开真实发布版本。只读回放不接收记录、不发布、不调用AI，也不能提交回电请求。真正逐条生成新内容，应在医护端选择逐步模拟，再接收、审核和发布。

## 7. 知识库页面

知识库入口：

https://patient-pathway-demo-azure.azurewebsites.net/knowledge

知识库内容用于解释一般健康知识。它不替代病例中的医生记录，也不自动改变患者的诊断、药物或治疗安排。

## 8. 常见问题

### 页面打不开或显示 401

先确认浏览器已经输入 `admin / admin123`。401 表示认证未通过。

### 页面显示 503

先等待一到两分钟后刷新。Azure App Service 在重启或发布后需要重新启动应用。如果持续 503，打开健康检查地址确认是否返回 `status: ok`，然后检查 Azure Web App 的日志。

### 患者页没有新内容

确认医护端已经完成“接收 → 审核 → 发布”，然后在患者页点击刷新。只有发布后的内容才会显示给患者。

### 糖尿病病例看不到某个具体时间

这是有意保留的事实边界。如果原记录只有月份、日期或“待确认”，页面不会自行补出具体时间。

### 页面看起来像旧版本

先强制刷新浏览器，再确认访问的是 Azure 地址，而不是旧的 Render 地址或本地 `127.0.0.1:8782` 地址。

## 9. Azure 管理注意事项

- 当前 Web App：`patient-pathway-demo-azure`。
- 当前资源组：`Hao`。
- 当前区域：Sweden Central。
- 当前计划：Linux App Service B1。
- 演示数据库和知识库数据库位于 Azure 的 `/home/pathway-data` 持久目录。
- `PATHWAY_API_KEY`、用户名和密码保存在 Azure 应用设置中，不要提交到 GitHub。
- 不要删除 `/home/pathway-data`，否则会丢失当前演示进度和知识库管理状态。
- Render 服务暂时保留作为迁移期间的备用入口；确认 Azure 长期稳定后，再决定是否暂停 Render。
