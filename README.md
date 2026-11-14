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

新的来源记录先经过提取、医护审核和发布，才会显示在患者页。医疗解释来自维护中的知识目录。

## 当前规则

先阅读 [AGENTS.md](AGENTS.md)。产品目标和验收门槛在 [产品演示目标](docs/product-demo-plan.md)，当前状态和下一项工作只看 [患者体验进度表](docs/patient-consistency-progress.md)。

当前两个病例都必须按 [病例完整性标准](docs/case-fidelity-standard.md) 检查。不能用 JSON 行数、回放成功或导出成功证明病例完整，也不能把 AI 检查说成临床人员审核。

## 检查

代码检查在进程内运行，不启动第二个服务器：

```powershell
python -m unittest discover -s tests -v
python scripts/validate_fixtures.py
python scripts/validate_patient_views.py
python scripts/validate_lifecycle_fixtures.py
python scripts/export_fhir_fixtures.py
python scripts/validate_knowledge_catalog.py
```

检查通过只说明程序检查通过，不代表患者一定看得懂。仍需按产品演示目标中的患者页面和买家演示门槛走查。
