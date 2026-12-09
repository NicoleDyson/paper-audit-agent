# 论文实验一致性核查 Agent

## 项目目的

论文表格里写的“五次实验平均准确率”，能从原始记录中算出来吗？这个工具面向正在撰写或复核论文的学生和研究者。给它一行 LaTeX 表格和对应的实验记录，它会重新计算均值和标准差，指出有出入的数字，并列出对应的运行编号和文件行号。遇到缺失的记录，它会标明需要补哪次实验；遇到多组候选配置，会请作者选择要核查的一组。

## 使用方法

**1. 运行第一个示例**

已验证环境：Windows x64、Python 3.10.11、Rust 1.90。仓库自带示例数据，安装依赖后即可核查：

```powershell
git clone https://github.com/NicoleDyson/paper-audit-agent.git
cd paper-audit-agent
python -m pip install -r requirements-audit.txt
cargo build --locked -p paper-audit-harness
python audit.py check C02 --brief
```

`C02` 用真实训练记录演示了一处人为设置的填表错误。表中填写的平均准确率是 **95.33%**，五次运行的实际平均值是 **95.02%**。沿着输出的证据打开 `runs.csv` 第 8 行，可以看到 **95.33%** 来自 `scaled-23` 这一次运行。

**2. 核查自己的表格**

参照 `audit_demo/cases/C02/`，在仓库旁新建 `my-cases/MyCase/`，放入三个文件：

| 文件 | 内容 |
| --- | --- |
| `table.tex` | 待核查的 LaTeX 表格 |
| `runs.csv` | 每次实验的运行编号、配置、随机种子和结果 |
| `spec.json` | 表格行对应的实验配置，以及预期使用的随机种子 |

回到仓库根目录，运行以下命令。自己的实验材料和核算过程都留在本机。

```powershell
python audit.py check MyCase --root ../my-cases --brief
```

**3. 通过已有 Harness 调用**

如果你使用的 Harness 支持执行终端命令，可以在已有会话里直接提出任务：

> 请在仓库根目录运行 `python audit.py check C02 --brief`，告诉我表中的平均准确率应该填多少，并指出对应的运行编号和行号。

核查进程返回结果后自动退出，原会话可以继续处理其他任务。

以项目已实测的 Codex CLI 为例，也可以单独启动一次临时会话。安装并登录 Codex CLI 后，先预览本次会发送给模型的示例字段，确认后再发起核查：

```powershell
python audit.py preview --only C02
python audit.py host --only C02 --approve-public-demo --brief
```

这次核查结束后，Agent 和临时 Codex 会话都会退出。
