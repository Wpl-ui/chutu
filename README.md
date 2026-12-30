# chutu · 线束出图

用于读图、核对 BOM 和分段尺寸、整理工序、辅助 CAD 制图。初始规则库为空，每个团队可以使用自己的样图和纠正记录。智能体按需调用本机已有工具，安装包不含厂商驱动、CAD 程序、图框或客户图纸。

## 一条命令安装

先安装 Node.js 和 Git。将本页顶部的 GitHub 仓库地址代入 `REPO_URL`，运行后选择智能体。仓库简介也提供可直接复制的完整命令。

```sh
npx skills@1.13.1 add REPO_URL --skill chutu -g --copy
```

已下载源码时，在解压后的项目根目录中执行以下命令，可同时安装给 Codex、Claude Code 和 Cursor。删除 `-g` 可改为仅当前项目。已有同名自定义技能时，先保留原件或改用独立项目，避免覆盖。

```sh
npx skills@1.13.1 add . --skill chutu -a codex claude-code cursor -g --copy
```

其他支持 Agent Skills 的工具可在安装时选择，或将完整的 [chutu 目录](skills/chutu) 复制到该工具的技能目录。安装后重新加载技能或启动新会话。不同客户端的调用方式有差异，详见 [skills CLI](https://github.com/vercel-labs/skills)、[Codex 技能](https://developers.openai.com/codex/skills/) 和 [Claude Code 技能](https://code.claude.com/docs/en/skills)。

## 开始使用

| 客户端 | 示例 |
| --- | --- |
| Codex | `$chutu 对照我指定的两份图，只核对接线和 BOM` |
| Claude Code | `/chutu 把这份图整理为工序表，先给我核对` |
| 其他兼容客户端 | 从技能菜单选择 chutu，或明确要求使用 chutu 核对本次附件 |

### 建立自己的规则

安装 Python 3.9+ 后，向智能体依次提出以下任务。

1. “用 chutu 给项目 demo 学习这两份已定稿样本的标注单位和布局，列出提取依据与候选规则。”
2. “仅启用我刚确认的那一项，列出仍有冲突的值。”
3. “在项目 demo 中按已启用规则检查新图，给出差异和位置。”

[本地规则指南](skills/chutu/references/learning.md)提供 CSV 示例及导入、审核、启用和停用命令。规则按项目存于本机用户目录，更新技能时保留。脚本汇总证据，不训练模型参数。原始附件仅交给有权处理它们的服务。不要将业务样本或数据库提交到本仓库。

开发者在项目根目录执行 `python -B -m unittest discover -s tests -v` 可用合成数据验证。
