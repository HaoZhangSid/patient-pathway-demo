# 患者就医路径可视化

这是一个只面向芬兰场景的概念原型。它把两份自编的病例资料整理成患者能看懂的就医路径：

- 流感；
- 伴有糖尿病足清创术的 1 型糖尿病。

它没有连接真实医院，也不是正式的患者门户、临床决策系统或真实医院记录的等价物。

## 运行

安装依赖后，只启动一个服务：

```powershell
python -m pip install -r requirements.txt
python -m uvicorn pathway_generator.app:app --host 0.0.0.0 --port 8782
```

医护工作区：

<http://127.0.0.1:8782/clinician>

患者页面使用同一个服务：

- 流感：<http://127.0.0.1:8782/patient/syn-patient-flu-001>
- 1 型糖尿病：<http://127.0.0.1:8782/patient/syn-patient-t1d-foot-001>

同一 Wi-Fi 下的另一台设备，把 `127.0.0.1` 换成这台电脑的局域网 IPv4 地址即可。不要为预览、测试或另一位测试人员再开端口。

项目只有一个运行服务。医护页和患者页只是同一服务上的不同路径，共用已经确认的病例状态，所以不需要启动两个服务器。过去出现的其他端口只是隔离测试留下的旧做法，现在已经禁止。

服务配置放在 `.env.local`，示例见 `.env.example`。病例原始资料在 `data/synthetic/`，派生的 FHIR R4 输入在 `data/fhir-r4/`，维护中的知识内容在 `data/knowledge/`。

## 发布概念演示

仓库包含一个给 Render 免费 Web Service 使用的 `Dockerfile` 和 `render.yaml`。部署前先把 `deploy/demo.sqlite3` 作为合成病例的演示种子提交；它是活动数据库的压缩副本，不包含真实患者资料。Render 控制台中的环境变量至少要填写：

- `PATHWAY_API_BASE_URL`：模型服务地址；
- `PATHWAY_API_KEY`：模型服务密钥；
- `PATHWAY_DEMO_ACCESS_USERNAME` 和 `PATHWAY_DEMO_ACCESS_PASSWORD`：队友访问演示站的共享账号。

密钥只填写在 Render 的私有环境变量中，不能写入 GitHub。配置了共享账号后，医护端、患者端和知识管理端都会要求登录；`/api/health` 保持公开，供 Render 检查服务是否启动。

Render 免费实例没有持久磁盘，会休眠，重新部署或重启后可能恢复到 `deploy/demo.sqlite3` 的初始演示状态，知识库草稿和上传的图片也可能恢复或丢失。因此它只用于合成数据概念演示，不能放真实病例，也不能当作正式医疗系统。

新的来源记录先经过提取、医护审核和发布，才会显示在患者页。医疗解释来自维护中的知识目录。

## 医护端怎样推进演示

- “Current demo”显示真正运行的演示及已接收位置。刷新网页、切换病例或重启服务后，继续使用保存的位置。
- 主按钮只继续当前演示，每次真正接收一份来源；一份医生或护理记录可以包含多项事实。相同接收时间的资料也按原有顺序分别进入审核，不编造新的时间。
- 进度按来源份数计算；基础故事为流感 17 份、糖尿病 79 份。变化演示按实际来源位置推进，不能沿用原来的 7／36 包计数。糖尿病新增的MRI排期责任说明独立到达，当前基础包为37批；这与79份来源是不同的计数。处方分支里的错误抄录与之后的更正是两份不同来源。
- 有待审提案时，先发布或选择保留患者当前内容，再接收下一次更新。拒绝发布不会倒退接收位置，也不删除原始来源。
- “Other demo options”只用于准备另一个演示。选择本身不会切换；点击开始才执行。需要重新开始时，会明确确认清空和重播；符合前置资料条件时可以接续。
- 处理失败或中断后，用“Retry this record”重试原份资料。重复收到已经处理的资料时，明确显示无需新的审核或发布。暂时取不到状态时先刷新，不猜进度或重复启动。
- 审核页分开列出本次新收到的资料和此前尚未发布、但本次提案也包含的资料。发布会确认完整提案，不只是新收到的一份。
- 旧版按包推进的演示会保留已发布内容及待审提案，并明确提示重新开始。先完成当前处理或审核，再在“Other demo options”明确重开，才启用逐份推进；不能直接把旧游标当作新份数，也不会自动清空患者页面。
- 整份导入只导入基础历史，与下拉选择的变化演示分开。

## 当前规则

先阅读 [AGENTS.md](AGENTS.md)。产品目标和验收门槛在 [产品演示目标](docs/product-demo-plan.md)，当前状态和下一项工作只看 [患者体验进度表](docs/patient-consistency-progress.md)。团队 Figma 的研究和三端统一的视觉、组件、布局及语言约定见[三端界面与语言规范](docs/interface-design-system.md)。页面实现、主代理实际复核和独立全流程验收在进度表中分别记录，不能互相替代。

两患者全部128个来源版本的逐份信息研究、当前生成链缺陷、通用事件组织和分类型提示词方案见[患者信息组织与事件关系层设计](docs/patient-information-design.md)。这是调查与设计结果，尚未据此重构生成器，不代表旧发布内容已经重新生成。

当前两个病例都必须按 [病例完整性标准](docs/case-fidelity-standard.md) 检查。不能用 JSON 行数、回放成功或导出成功证明病例完整，也不能把 AI 检查说成临床人员审核。

## 检查

代码检查在进程内运行，不启动第二个服务器：

运行测试的进程应在导入应用前，将 `PATHWAY_DATABASE` 和 `PATHWAY_KNOWLEDGE_ADMIN_DATABASE` 指向操作系统临时目录。应用导入时会初始化数据库，不能让测试使用 `.env.local` 中的活动数据库。测试结束后删除临时目录。

```powershell
python -m unittest discover -s tests -v
python scripts/validate_fixtures.py
python scripts/validate_patient_views.py
python scripts/validate_lifecycle_fixtures.py
python scripts/export_fhir_fixtures.py
python scripts/validate_knowledge_catalog.py
```

前端检查包括 `tests/test_patient_detail_updates.cjs` 和 `tests/test_demo_controls.cjs`。它们用 Node.js 和 jsdom（在内存中模拟网页的工具）执行实际的 `app.js`、`patient-ui.js`，点击真实前端按钮，检查详情更新、返回、联系表单、逐份推进和医护审核范围。不启动服务或浏览器，也不接触活动数据库。Python 的 `unittest` 不会自动发现它们，需要单独运行。

在项目根目录执行以下 PowerShell 命令。jsdom 只安装到操作系统临时目录，通过 `NODE_PATH` 告诉 Node.js 去哪里找；结束后恢复原配置并删除临时依赖，不把依赖加入仓库：

```powershell
$detailCheckTempDir = [IO.Path]::GetFullPath((Join-Path ([IO.Path]::GetTempPath()) ("pathway-detail-check-" + [guid]::NewGuid().ToString("N"))))
$detailCheckPreviousNodePath = $env:NODE_PATH
try {
    npm install --prefix $detailCheckTempDir --no-save --package-lock=false jsdom@26
    if ($LASTEXITCODE -ne 0) { throw "安装临时前端检查依赖失败。" }
    $env:NODE_PATH = Join-Path $detailCheckTempDir "node_modules"
    node --test tests/test_patient_detail_updates.cjs tests/test_demo_controls.cjs
    if ($LASTEXITCODE -ne 0) { throw "患者详情前端检查未通过。" }
}
finally {
    $env:NODE_PATH = $detailCheckPreviousNodePath
    if ((Test-Path -LiteralPath $detailCheckTempDir) -and ((Resolve-Path -LiteralPath $detailCheckTempDir).Path -eq $detailCheckTempDir)) {
        Remove-Item -LiteralPath $detailCheckTempDir -Recurse -Force
    }
}
```

这项检查能防止详情更新行为退步，但不能判断患者是否读得懂，也不能代替真实手机上的布局、阅读和操作验收。

检查通过只说明程序检查通过，不代表患者一定看得懂。仍需按产品演示目标中的患者页面和买家演示门槛走查。
