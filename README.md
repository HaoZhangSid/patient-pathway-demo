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

服务配置放在 `.env.local`，示例见 `.env.example`。本机当前病例库与知识库放在 `E:/PatientPathwayDemo/data/`，分别由 `PATHWAY_DATABASE` 和 `PATHWAY_KNOWLEDGE_ADMIN_DATABASE` 指向；不能因重启另建空库。病例原始资料在 `data/synthetic/`，派生的 FHIR R4 输入在 `data/fhir-r4/`，维护中的知识内容在 `data/knowledge/`。

## 操作手册

面向演示和检查人员的操作说明直接放在产品内，中文和英文可在同一页切换：

- [中文版](https://patient-pathway-demo-azure.azurewebsites.net/help?lang=zh)
- [English guide](https://patient-pathway-demo-azure.azurewebsites.net/help?lang=en)
- 本地入口：<http://127.0.0.1:8782/help>

医护端和知识库的 `User guide · 使用说明`，以及回看工具的 `How to use` 中都能找到手册。流程或按钮变化时，同次修改两种语言的内容和更新日期；维护位置为 `pathway_generator/web/ui/user-guide.js`。仓库不再另存一份面向使用者的操作教程。

## 发布概念演示

当前公网演示运行在 [Azure](https://patient-pathway-demo-azure.azurewebsites.net/)。服务、持久数据库、备份和部署检查见 [Azure 公网演示维护说明](docs/azure-demo-operation-manual.md)。服务器环境变量至少包括：

- `PATHWAY_API_BASE_URL`：模型服务地址；
- `PATHWAY_API_KEY`：模型服务密钥；
- `PATHWAY_DEMO_ACCESS_USERNAME` 和 `PATHWAY_DEMO_ACCESS_PASSWORD`：队友访问演示站的共享账号。

密钥和共享账号只填写在服务器应用设置中，不能写入 GitHub。配置了共享账号后，医护端、患者端、知识管理端和手册都会要求登录；`/api/health` 保持公开，用于检查服务是否启动。

这是合成数据概念演示，不能放真实病例，也不能当作正式医疗系统。线上病例库和知识库保存在持久目录，不能用演示种子覆盖当前数据库。当前测试阶段按用户要求不自动备份，临时测试数据用完清理。

新的来源记录先经过提取、医护审核和发布，才会显示在患者页。医疗解释来自维护中的知识目录。

## 医护端怎样推进演示

实际操作请看[逐步模拟说明](https://patient-pathway-demo-azure.azurewebsites.net/help?lang=zh#simulate)；只想检查已有过程时，看[回看说明](https://patient-pathway-demo-azure.azurewebsites.net/help?lang=zh#review)。以下只保留维护时需要知道的边界：

- 每次接收一份来源；一份来源可以包含多项医疗事实。基础故事为流感17份、糖尿病79份；糖尿病基础包37批是另一个计数，不能与来源份数混用，旧版7／36批也不能作为当前进度。
- 未发布的提案不改变患者当前页面；发布确认的是完整提案，包括此前尚未发布但本次仍包含的来源。拒绝发布不倒退接收位置，不删除来源。
- 刷新、切换病例和重启保留当前进度；重新开始需要明确确认清空。旧版按包推进的游标不能直接当作逐份进度。
- 变化场景按自身前置来源推进；整份导入只导入基础历史，不使用下拉选择的变化场景。
- 完整过程回看按已批准记录还原；发布页面存档才是实际发布过的页面。两者都不调用AI或发布新内容，不能混称为实际发布历史。

## 当前规则

先阅读 [AGENTS.md](AGENTS.md)。产品目标和验收门槛在 [产品演示目标](docs/product-demo-plan.md)，当前状态和下一项工作只看 [患者体验进度表](docs/patient-consistency-progress.md)。团队 Figma 的研究和三端统一的视觉、组件、布局及语言约定见[三端界面与语言规范](docs/interface-design-system.md)。页面实现、主代理实际复核和独立全流程验收在进度表中分别记录，不能互相替代。

两患者全部128个来源版本的逐份信息研究、当前生成链缺陷、通用事件组织和分类型提示词方案见[患者信息组织与事件关系层设计](docs/patient-information-design.md)。这是调查与设计结果，尚未据此重构生成器，不代表旧发布内容已经重新生成。

当前两个病例都必须按 [病例完整性标准](docs/case-fidelity-standard.md) 检查。不能用 JSON 行数、回放成功或导出成功证明病例完整，也不能把 AI 检查说成临床人员审核。

## 检查

代码检查在进程内运行，不启动第二个服务器：

本机所有测试产物统一放在 `E:/Temp/patient-pathway-tests/` 的本轮子目录，不能写C盘。运行测试的进程应在导入应用前，将两个数据库变量指向这个子目录，并设置临时目录及下载缓存。应用导入时会初始化数据库，不能让测试使用 `.env.local` 中的活动数据库。以下命令只改变本次检查进程的环境，结束后恢复并清理。

```powershell
$pathwayCheckRoot = 'E:/Temp/patient-pathway-tests'
$pathwayCheckDir = Join-Path $pathwayCheckRoot ([guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $pathwayCheckDir -Force | Out-Null
$pathwayCheckEnvironment = @{
    TEMP = $pathwayCheckDir; TMP = $pathwayCheckDir; SQLITE_TMPDIR = $pathwayCheckDir
    PYTHONDONTWRITEBYTECODE = '1'
    PIP_CACHE_DIR = (Join-Path $pathwayCheckDir 'pip-cache')
    PATHWAY_DATABASE = (Join-Path $pathwayCheckDir 'patient.sqlite3')
    PATHWAY_KNOWLEDGE_ADMIN_DATABASE = (Join-Path $pathwayCheckDir 'knowledge.sqlite3')
}
$pathwayCheckPrevious = @{}
try {
    foreach ($key in $pathwayCheckEnvironment.Keys) {
        $pathwayCheckPrevious[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $pathwayCheckEnvironment[$key], 'Process')
    }
    python -B -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) { throw '程序检查未通过，先核对失败范围。' }
}
finally {
    foreach ($key in $pathwayCheckPrevious.Keys) {
        [Environment]::SetEnvironmentVariable($key, $pathwayCheckPrevious[$key], 'Process')
    }
    $pathwayCheckResolved = (Resolve-Path -LiteralPath $pathwayCheckDir).Path
    if ([IO.Path]::GetFullPath((Split-Path $pathwayCheckResolved -Parent)) -ne [IO.Path]::GetFullPath($pathwayCheckRoot)) {
        throw '临时目录超出指定的E盘测试目录，停止清理。'
    }
    Remove-Item -LiteralPath $pathwayCheckResolved -Recurse -Force
}
```

只核对某个问题时，把 `unittest discover` 换成对应专项。病例、患者页、变化场景及知识目录的校验脚本也在以上环境内运行；`scripts/export_fhir_fixtures.py` 会重写维护中的派生输入，只在确实需要重新导出时执行。

前端检查包括 `tests/test_patient_detail_updates.cjs` 和 `tests/test_demo_controls.cjs`。它们用 Node.js 和 jsdom（在内存中模拟网页的工具）执行实际的 `app.js`、`patient-ui.js`，点击真实前端按钮，检查详情更新、返回、联系表单、逐份推进和医护审核范围。不启动服务或浏览器，也不接触活动数据库。Python 的 `unittest` 不会自动发现它们，需要单独运行。

在项目根目录执行以下 PowerShell 命令。jsdom及下载缓存只写到E盘，通过 `NODE_PATH` 告诉 Node.js 去哪里找；结束后恢复原配置并删除临时依赖，不把依赖加入仓库：

```powershell
$detailCheckRoot = 'E:/Temp/patient-pathway-tests'
$detailCheckTempDir = Join-Path $detailCheckRoot ('frontend-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $detailCheckTempDir -Force | Out-Null
$detailCheckPrevious = @{}
try {
    foreach ($key in @('NODE_PATH', 'TEMP', 'TMP', 'npm_config_cache')) {
        $detailCheckPrevious[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
    }
    $env:TEMP = $detailCheckTempDir
    $env:TMP = $detailCheckTempDir
    $env:npm_config_cache = Join-Path $detailCheckTempDir 'npm-cache'
    npm install --prefix $detailCheckTempDir --no-save --package-lock=false jsdom@26
    if ($LASTEXITCODE -ne 0) { throw "安装临时前端检查依赖失败。" }
    $env:NODE_PATH = Join-Path $detailCheckTempDir "node_modules"
    node --test tests/test_patient_detail_updates.cjs tests/test_demo_controls.cjs
    if ($LASTEXITCODE -ne 0) { throw "患者详情前端检查未通过。" }
}
finally {
    foreach ($key in $detailCheckPrevious.Keys) {
        [Environment]::SetEnvironmentVariable($key, $detailCheckPrevious[$key], 'Process')
    }
    $detailCheckResolved = (Resolve-Path -LiteralPath $detailCheckTempDir).Path
    if ([IO.Path]::GetFullPath((Split-Path $detailCheckResolved -Parent)) -ne [IO.Path]::GetFullPath($detailCheckRoot)) {
        throw '临时目录超出指定的E盘测试目录，停止清理。'
    }
    Remove-Item -LiteralPath $detailCheckResolved -Recurse -Force
}
```

这项检查能防止详情更新行为退步，但不能判断患者是否读得懂，也不能代替真实手机上的布局、阅读和操作验收。

检查通过只说明程序检查通过，不代表患者一定看得懂。仍需按产品演示目标中的患者页面和买家演示门槛走查。
