# <img src=".github/autopilot.svg" width="36" height="36" align="absmiddle" alt=""> autopilot

[English](README.md) · 简体中文 · [日本語](README.ja.md) · [한국어](README.ko.md)

[![CI](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml/badge.svg)](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/johnsonlee/autopilot)](https://github.com/johnsonlee/autopilot/releases/latest)
[![License](https://img.shields.io/github/license/johnsonlee/autopilot)](LICENSE)

**Turn user intent into deliverable outcomes without a human in the loop**

把用户的意图变成可交付的成果，全程无需人工介入

autopilot 是一个通用的工具。用一句话说出你的意图，不限工作领域，它就会把这个意图一路推进到经过它自己验证的成果。它是专门为重复性的、多版本迭代的长程任务而设计的。

autopilot 会记录障碍及其造成的时间损耗。对于反复出现的工作，supervisor 可以把经过测试的脚本和相关指引存入 playbook，供后续任务复用。报告会显示哪些障碍再次出现，哪些得以规避。

你在终端里通过 agent CLI 启动它。[快速开始](#快速开始)带你拿到第一个结果；之后，[工作原理](#工作原理)和[如何进化](#如何进化)会解释背后的机制。

## 快速开始

下文有两种输入。标着 **shell** 的代码块在终端里输入；标着 **agent 会话**的代码块在 agent CLI 里、在它自己的提示符下输入。

### 1. 检查所需环境

- 一个 macOS 或 Linux 上的终端（CI 在 macOS 和 Ubuntu 上运行测试）。
- **一个已安装并已登录的 agent CLI**。autopilot 自带从受监督的会话中记录下来的 Claude Code（`claude`）、Codex（`codex`）和 Devin for Terminal（`devin`）启动配方；每条配方实际运行到了哪一步，以及其他 CLI，见[支持的 CLI](#支持的-cli)。先启动一次，确认它能回复消息，再继续。
- **Python 3.9 或更高版本、tmux 和 git**。autopilot 自己的 CLI 只用到 Python 标准库。
- **npx**，随 Node.js 和 npm 一起提供。只有第 2 步的安装程序需要它。

Shell，查看已经具备哪些：

```sh
python3 --version
tmux -V
git --version
npx --version
```

哪条命令找不到，就说明需要安装什么。例如在装有 Homebrew 的 macOS 上，执行 `brew install tmux`。

### 2. 安装 skill

Shell：

```sh
npx skills add johnsonlee/autopilot --skill autopilot -g -a claude-code
npx skills list -g
```

autopilot 是一个 skill：一个由你的 agent CLI 加载的文件夹，里面是指令和一个 CLI。第一条命令把它放到 agent CLI 查找 skill 的位置：`-g` 表示为你的用户账户安装，这样无论在哪个目录启动 agent CLI 都能用到它；`-a claude-code` 表示为 Claude Code 安装（请换成你自己的 agent CLI）。第二条命令列出为你的用户账户安装的 skill；列表里出现 `autopilot` 后再继续。

不带 `-g` 时，安装程序会把 skill 放进当前目录所在的项目，只有在同一目录启动的 agent CLI 才能用到它；这种安装方式用 `npx skills list` 检查。既不带 `-a` 也不带 `-g` 时，它会询问要安装到哪些 agent CLI、采用哪种范围。`npx skills --help` 列出全部选项。以后用 `npx skills update autopilot` 更新已安装的副本。

`--skill autopilot` 表示只安装这一个 skill。仓库里还有 `report`，它是一个独立的 skill，用于撰写、改写和评审报告，不依赖 autopilot 的任何内容。用 `npx skills add johnsonlee/autopilot --skill report -g -a claude-code` 安装它，然后让你的 agent CLI 写一份报告或评审一份报告：它会在动笔前先读 [skills/report/SKILL.md](skills/report/SKILL.md)。

### 3. 运行第一个任务

> **首次运行之前**：默认情况下，执行任务的 agent 会跳过权限确认提示，因此你的用户账户在那个终端里能做的事，它都能做。详情和更保守的替代方式见[安全](#安全)。

Shell，启动你的 agent CLI（这里是 Claude Code；已经打开的会话可能需要重启才能看到新安装的 skill）：

```sh
claude
```

Agent 会话，作为一条消息发送：

```
/autopilot create the folder ~/autopilot-demo and write glossary.md in it: 20 terms a first-time sailor should know, in alphabetical order, each defined in one sentence of at most 25 words
```

这个任务不需要你提供任何文件、仓库或数据：它会自己创建文件夹，并在里面写入一个文件。`/autopilot` 是 Claude Code 调用已安装 skill 的方式；在其他 CLI 中，请按该 CLI 调用 skill 的方式来调用。本文档里的请求保留英文原文，以便与文中展示的输出对应；你自己的请求可以用任何语言来写。

### 4. 观察运行并找到结果

输入请求的会话会准备并派发任务。派发后，由共享 supervisor 接手。

1. 检查这台机器（`autopilot doctor`），缺少什么会告诉你。你的 CLI 可能会请你批准 supervisor 自己的 `autopilot` 命令；supervisor 会提供一条允许规则，让这些提示不再出现（[详情](skills/autopilot/references/agent-clis.md#running-the-cli-without-approvals)）。
2. 把你的请求变成一个带有可度量验收标准的目标，并按一个固定的模板为执行任务的 agent 组装提示词：先是目标，后面是有内容的各个部分，顺序为 Policy、Tips、Acceptance criteria。如果某条标准无法做到可度量，它会在开始之前问你。对于上面的请求，提交给 Claude Code 的消息是下面这个样子。这个代码块是一份节选的示意：它不是某次运行的实际记录，也不是完整的常设策略，`[...]` 表示省略的内容。

   ```
   /goal Create the folder ~/autopilot-demo and write glossary.md in it: 20 terms a first-time sailor should know, in alphabetical order, each defined in one sentence of at most 25 words.

   ## Policy
   - Do not start native subagents.
   - Never print, store, commit or send credentials or PII. [...]
   - Keep a journal in ~/.local/state/autopilot/tasks/TASK-ID/JOURNAL.md: append one line per milestone, obstacle (`OBSTACLE: ...`) and workaround as they happen.
   - [...]

   ## Tips
   - Run one plain command per call from the working directory: [...]
   - [...]

   ## Acceptance criteria
   - The folder ~/autopilot-demo exists and holds the file glossary.md.
   - glossary.md holds exactly 20 terms, each with its definition, and no term twice.
   - Every term is one a first-time sailor should know: parts of the boat, points of sail, basic manoeuvres or safety, not racing or celestial-navigation jargon.
   - The terms are in alphabetical order.
   - Each definition is exactly one sentence.
   - No definition is longer than 25 words.
   - Keep watching the deliverable until every criterion above holds; prove each one with evidence, not expectation.
   ```

   这是实际提交的消息：supervisor 自己输入 `/goal`，然后粘贴组装好的文本（目标以及有内容的各个部分）。其他 CLI 使用其启动配方指定的目标输入方式（[具体机制](skills/autopilot/references/agent-clis.md#what-the-mechanisms-need-from-you)）。

   这个例子以英文原样展示，好让它在 README 的每个语言版本里完全相同。它的各个部分依次是：目标（你的请求）；Policy，执行任务的 agent 必须遵守的规则；Tips，以往执行留下的、与这个任务相匹配的经验；Acceptance criteria，验收标准，这里是：文件夹和文件位于请求指定的路径，恰好 20 个术语且不重复，每个术语都是初次出海的人应该知道的，按字母顺序排列，每条定义恰好一句话，没有任何定义超过 25 个词。你只需要说出意图，不必自己写验收标准：请求里没有写明标准时，supervisor 会从你的意图推导出可度量的标准，推导不出来就在开始之前问你。`autopilot prompt` 只负责把目标、策略、技巧和标准拼装在一起，并不负责把它们想出来；你不用运行它，也不用填写任何字段。这里展示的那一条 Tips，是 playbook 中与这个任务相匹配的指引的一个例子；没有匹配的指引时，提示词里就没有 Tips 这一部分。之后，supervisor 会用自己的命令亲自检查每一条标准。

3. 在一个独立的 tmux 会话里启动第二个 agent，并把目标交给它。这个会话的名称以 `autopilot-` 开头。Shell，在另一个终端里列出会话：

   ```sh
   tmux ls
   ```

   想观看那个 agent 工作，或者向它输入内容，就运行 `tmux attach -t SESSION-NAME`，把 `SESSION-NAME` 换成列表里的名称。按 `Ctrl-b d` 可以重新脱离会话。

4. 共享 supervisor 处理 worker 的事件。打开任务报告可以查看干预记录和进展。
5. 它用自己的命令检查每一条标准，然后关闭任务。报告从任务创建时就已存在，并在任务运行期间保持最新，你随时可以打开它。按需生成报告的命令 `autopilot report` 会在以 `report:` 开头的一行里打印出文件路径。

当 supervisor 报告任务已达成，并且交付物和报告都已就位时，就说明成功了。Shell，查看交付物并列出这台机器上的任务：

```sh
cat ~/autopilot-demo/glossary.md
ls ~/.local/state/autopilot/supervisor
```

报告是每个任务一个 HTML 文件，默认位于 `~/.local/state/autopilot/supervisor/TASK-ID/reports/index.html`。`TASK-ID` 代表你的任务 id：不要照原样输入。任务 id 或完整路径，可以从 supervisor 的汇报里取得，也可以从第二条命令打印的列表里取得（那里除 `playbook`、`retro` 和 `archive` 之外的每个文件夹都以任务 id 命名）。这些是默认路径：如果你自己设置了 XDG 变量，请改用 supervisor 汇报的路径（`autopilot doctor` 会打印四个根目录）。用浏览器打开这个文件：在 macOS 上是 `open` 加路径，在 Linux 上是 `xdg-open`。

如果情况不是这样，见[帮助](#帮助)。

## 示例

一个请求只有一行：`/autopilot`，然后是针对执行任务的 agent 的可选项，最后是用你自己的话描述的任务。

```
/autopilot [--agent <cli>] [--model <model>] [--effort <level>] <task>
```

除非你另行指定，执行任务的 agent 运行在你机器上安装的另一个 agent CLI 中：恰好只有一个时直接使用它，有多个时会询问你选哪一个。一个都没有时，它使用与你当前会话相同的 CLI 和模型。effort 为 `medium`。

下面这些展示了不同领域里请求的样子。每一条都提到了需要你自己具备的文件或仓库：

```
/autopilot translate each chapter in book/en/ into Japanese under book/ja/, keeping every heading, figure and link
/autopilot reconcile exports/2026-11.csv against ledger.csv and list every unmatched row in reports/2026-11.md
/autopilot migrate each service in services/ to the new logging API, one pull request per service
/autopilot --agent codex --effort high make the test suite pass on Python 3.13
```

### 批量处理文档

重复性的工作常常成批出现：很多个条目，每个条目做同样的事。这个例子把一个文件夹的会议记录变成每场会议一份行动项列表。它是完整的：下面的命令会创建输入。

**输入**是某个文件夹里的每一个 `.txt` 文件，一个文件一份文档。可以用你自己的会议记录，也可以创建四份小样例。第四份故意留空，好让你看到失败是怎样被处理的。文件夹 `~/autopilot-batch` 必须尚不存在：只有这样，这一批才恰好包含这四个文件，且每个文件的内容都如下所示。下面的代码块是一条串联起来的命令，要整段粘贴：如果文件夹已经存在，它的第一步会以“File exists”失败，不会写入或改动任何东西。那时请换一个名称，这里和请求里都要换。Shell：

```sh
mkdir ~/autopilot-batch &&
mkdir ~/autopilot-batch/in &&
cd ~/autopilot-batch/in &&
printf 'Venue call, 3 March. Ana sends the signed venue contract by 7 March. Ben asks the venue for a second projector. The room holds 80 people.\n' > 01-venue.txt &&
printf 'Catering call, 4 March. The budget is 1200 euros. Chen collects dietary needs from attendees by 10 March. The coffee supplier is the same as last year.\n' > 02-catering.txt &&
printf 'Speaker call, 5 March. Dana confirms the three speakers by 12 March. Ana drafts the schedule. Slides are due one week before the event.\n' > 03-speakers.txt &&
touch 04-empty.txt
```

**请求**。Agent 会话，作为一条消息粘贴：

```
/autopilot Process every .txt file in ~/autopilot-batch/in/ in alphabetical order of file name, one file at a time.
Before the first file, write ~/autopilot-batch/out/status.md with one row per input file, each in the state remaining. That list is the inventory of the batch; it does not change afterwards.
For each file NAME.txt, write ~/autopilot-batch/out/NAME.md with two parts: a one-sentence summary of the meeting, then a list of its action items, each with its owner and its due date.
A file has succeeded when its output exists and has both parts, every action item in the source notes is in the list exactly once, the list holds no item that is not in the notes, and each owner and each due date is as the notes state it, with "none stated" written where the notes name no owner or no date.
If a file cannot be processed, an empty or unreadable one for example, do not stop and do not retry it: write no output for it, record it as failed with the reason, and go on to the next file.
After each file, update its row in status.md to succeeded or failed, with the reason for a failure.
The batch is complete when no file remains: every file in the inventory was attempted exactly once and is either succeeded or failed. End status.md with one summary line giving how many files succeeded, failed and remain; the three numbers must add up to the number of files in the inventory.
```

请求的每一行分别确定了什么：

| 问题 | 请求中的回答 |
|---|---|
| 处理哪些条目？ | `~/autopilot-batch/in/` 里的每一个 `.txt` 文件，开始时一次性列为清单：用样例输入时，是四个可以逐一辨认的条目。 |
| 按什么顺序？ | 按文件名的字母顺序，一次一个。 |
| 每个条目产出什么？ | `~/autopilot-batch/out/` 下一个同名的 Markdown 文件：一句摘要和行动项。 |
| 每个条目怎样检查？ | 双向检查：源文件里的每个行动项在输出里恰好出现一次，输出里也没有源文件中不存在的行动项。负责人和日期与原文一致，缺失的标为“none stated”。 |
| 某一个失败了怎么办？ | 不为它产生输出，写一行 `failed` 并注明原因，不重试，接着处理下一个文件。 |
| 怎样算结束？ | 没有剩余的文件：每个文件都恰好尝试过一次。状态文件里每个条目一行，外加成功、失败、剩余的计数，三者之和等于清单的总数。 |

**验收清单**。supervisor 从这个请求推导出验收标准，并亲自验证其中的每一条。对于四个样例文件，这些标准就是下面这份清单。它是从请求推导出来的，不是某次运行的实际记录：

- [ ] `~/autopilot-batch/out/status.md` 里的清单就是这四个输入文件，每个文件一行。清单写好之后，它包含哪些文件名、每个文件恰好对应一行，这两点不再改变；会更新的是每一行的状态和原因。
- [ ] 清单里的每个文件都恰好尝试过一次，并且是按文件名的字母顺序处理的。最终的计数证明不了这两点：supervisor 会对照这次运行留下的记录来检查，例如执行任务的 agent 的日志，以及状态文件中各行发生变化的先后顺序。
- [ ] 每一行最终都是 `succeeded` 或 `failed`，并且与磁盘上的实际情况一致：成功的行有对应的输出，失败的行有原因、没有输出。
- [ ] 三个有内容的文件，各自在 `~/autopilot-batch/out/` 下有一个同名的输出：一句话的摘要，然后是行动项列表。
- [ ] 在每个输出里，源记录中的每个行动项都恰好出现一次，没有任何一项是凭空添加的。
- [ ] 每个负责人和每个截止日期都与记录中写的一致；缺失的标为“none stated”。
- [ ] 空文件 `~/autopilot-batch/in/04-empty.txt` 的状态是 `failed` 并注明了原因，而且没有输出：`~/autopilot-batch/out/04-empty.md` 不存在。
- [ ] 汇总行给出 3 个成功、1 个失败、0 个剩余，三个数字之和等于清单里的 4 个文件。

**请求所要求的结果**。下面两个代码块用四个样例文件演示请求自身的规则。它们不是某次运行的实际记录，真实输出的措辞会有所不同。一个符合请求的状态文件：

```
| File            | State     | Reason            |
|-----------------|-----------|-------------------|
| 01-venue.txt    | succeeded |                   |
| 02-catering.txt | succeeded |                   |
| 03-speakers.txt | succeeded |                   |
| 04-empty.txt    | failed    | the file is empty |

4 files: 3 succeeded, 1 failed, 0 remaining
```

以及第三个文件的一份正确输出。它的会议记录里有三个行动项：一个有负责人和日期，一个没有日期，一个没有负责人。三个都出现了一次，除此之外没有别的：

```
Summary: the speaker call of 5 March settled who confirms the speakers, who drafts the schedule and when slides are due.

Action items:
- Confirm the three speakers. Owner: Dana. Due: 12 March.
- Draft the schedule. Owner: Ana. Due: none stated.
- Deliver the slides. Owner: none stated. Due: one week before the event.
```

Shell，查看真实的输出：

```sh
cat ~/autopilot-batch/out/status.md
cat ~/autopilot-batch/out/03-speakers.md
```

**哪些是你的指令，哪些是 autopilot 做的**。清单、顺序、失败文件的处理规则、状态文件和最终计数，都是你在请求里给出的指令。autopilot 没有批处理选项，没有自动重试，也没有恢复命令；它的 CLI 帮助（`-h`）里一个也没有列出。autopilot 所增加的，是它对任何任务都会做的事：supervisor 把这些指令变成验收标准，用自己的命令去检查，而不是听信执行任务的 agent 的说法，并且让执行任务的 agent 一直做到这些标准成立为止。

提前结束的运行会留下状态为 `remaining` 的行。接着做下去，是一个由你来写的新请求，它必须说明第一个请求已经确定的内容：`~/autopilot-batch/out/status.md` 里的清单保持原样，已经成功或失败的文件的行和输出予以保留，只处理仍然剩余的文件，最终计数仍然以整个清单为准。

## 你会得到什么

运行期间原本要由人来做的事，以及取而代之的做法：

| 原本由人来做的事 | 取而代之的做法 |
|---|---|
| 决定“完成”意味着什么 | 在任何工作开始之前，你的请求会变成一个带有量化验收标准的目标。 |
| 回答提示、发现停滞、纠正方向 | 一个负责监督的 agent 盯着执行任务的 agent 的终端。出现阻塞性的提示，或者屏幕不再产生文字时，它会被唤醒，去回答对话框；当工作受阻或走偏时，它会发出具体的指引。 |
| 检查工作成果 | supervisor 用自己的命令验证每一条标准。执行任务的 agent 说的“完成”不被当作证据。 |
| 把交付物跟到底 | supervisor 会一直盯到每条标准都成立。例如一个 pull request 会被一直盯到合并为止，并保持与基线分支同步、没有冲突、没有未解决的评审意见、所有检查全绿。 |
| 交代发生过什么 | 每个动作和每次观察都会记入一条哈希链账本，每个任务从第一条命令起就有一份报告，并在运行期间保持最新。 |

任务结束时磁盘上留下的东西：

- **交付物**，在你的请求指定的位置。
- **一份进化报告**：每个任务一个自包含的 HTML 文件，有自动、浅色和深色三种主题。它总是包含英文，外加你的区域设置所对应的语言。它不从外部加载任何东西，唯一的一段内联脚本只用来记住你选择的语言和主题。它的章节有：执行摘要、障碍（多轮任务是一张“障碍 × 轮次”矩阵）、共性原因与临时原因、按杠杆排序的复利方案、已发生的复利，以及一个附录，内含每轮耗时、障碍燃尽图和证据链。更多内容见 [references/report.md](skills/autopilot/references/report.md)。
- **一条证据链**：supervisor 做过的一切，都记在一条哈希链账本里，并附有脱敏后的证据文件。`autopilot ledger` 负责验证它：这条链能发现被修改、被调换顺序和被删除的记录，一条头部记录能发现尾部被截断。每份报告都会打印链尾的哈希；把它保存在别处，日后用 `autopilot ledger <task> --expect <hash>` 就能证明这条链仍然包含它。
- **一份跨任务报告**：覆盖最近 10 个已关闭任务的一个自包含 HTML 文件，默认位于 `~/.local/state/autopilot/supervisor/retro/all/index.html`，它展示过的每一个状态都在旁边留有一份带日期的快照。每关闭一个任务，它就刷新一次。它把机械计算出的事实（结果、“障碍 × 任务”矩阵、记录的成本、重复与复发的障碍、未解决的行动项）与 supervisor 自己的综合分析分开陈述，读不到的内容显示为未知，绝不显示为零。更多内容见 [references/report.md](skills/autopilot/references/report.md#the-cross-task-report)。
- **一个归档**：已经离开所有窗口的已关闭任务，其原始记录被压缩存放在 `~/.local/state/autopilot/supervisor/archive/` 下（默认路径），只有在每个文件都按哈希校验通过之后，原始文件才会被删除。`autopilot ledger` 和 `autopilot report` 对已归档的任务照常可用，`autopilot retro restore <task>` 会把它的记录写回原处。
- **经验**，供之后的执行使用；见[如何进化](#如何进化)。

没有人值守这次运行。这些决定仍然由你来做：

- **意图**。由你来说明。如果某条验收标准无法做到可度量，supervisor 会在开始之前问你。
- **机密和登录**。supervisor 从不读取机密。它会从钥匙串条目、环境变量或文件里把机密输入到会话中，或者请你接入会话，自己完成登录。
- **任务之外的信任**。CLI 的“信任此文件夹”对话框，只有当文件夹是你的或者是你指定的时，才会回答“是”。超出任务策略的提示会交给你处理。
- **合并、强制推送和删除**。除非你的目标另有说明，这些都由你决定。在那之前，pull request 会保持在可合并的状态，留给你的仓库规则或你本人来处理。

## 工作原理

与你对话的 agent 准备任务，并在独立的 tmux 会话里启动**内层 agent**。内层 agent 按目标执行。任务派发后，共享的**外层 supervisor** 接手监督和验收。

```mermaid
flowchart LR
    you(["你"])
    outer["外层 agent<br/>监督并验证"]
    inner["内层 agent<br/>在 tmux 里完成工作"]
    playbook[("Playbook<br/>经验")]

    you -- "/autopilot TASK" --> outer
    outer -- "目标、指引、<br/>对话框的回答" --> inner
    inner -- "屏幕和日志" --> outer
    outer -- "进展，最后是报告" --> you
    outer -- "可复用的解法" --> playbook
    playbook -- "选用的经验" --> outer
```

外层 agent 通过 `autopilot` CLI 完成这一切，共六步：

1. **预检**。`autopilot doctor` 检查工具、`gh` 的登录状态和 MCP 服务器；`autopilot playbook list` 把经验和该 CLI 的启动配方交给 supervisor。
2. **定义**。`autopilot task new` 创建任务。指定了仓库的任务会在共享克隆上得到自己的 worktree。
3. **启动**。`autopilot prompt` 组装目标：先是你的目标，然后是 Policy、Tips 和 Acceptance criteria，其中包含为本轮选定的经验。`autopilot launch` 先用 `autopilot resources` 确认机器没有饱和，再在 tmux 里启动内层 CLI；`autopilot dispatch` 把目标交给它，一轮就此开始。
4. **监督**。第一次启动任务时会启动共享 supervisor。派发后，它通过共享收件箱处理每个任务的事件。如需直接观察 worker，运行 `autopilot watch`。它会一直阻塞，直到内层 agent 需要关注：出现阻塞性的提示，或者屏幕有一段时间没有新的文字（计时器或转圈动画不算进展）。supervisor 读取屏幕并采取行动：对话框用 `autopilot choose`，指引用 `autopilot send`，需要机密时用 `autopilot secret`。
5. **验证并报告**。supervisor 检查每一条标准，用 `autopilot round` 记录结果，用 `autopilot stop` 关闭任务。从任务创建到关闭，每条改变任务记录的命令执行后报告都会重新生成；`autopilot report` 则按需生成。关闭任务的同时还会刷新跨任务报告，并把已经离开其窗口的任务的原始记录归档。
6. **复利**。障碍及其解法在发生时就被记录下来；下一节讲的是它们之后的去向。

这些命令不用你来输入，由外层 agent 输入。它遵循的流程是 [skills/autopilot/SKILL.md](skills/autopilot/SKILL.md)，它怎样读取会话写在 [references/session.md](skills/autopilot/references/session.md) 里，怎样决定介入则写在 [references/supervision.md](skills/autopilot/references/supervision.md) 里。

## 如何进化

[任务评测](skills/autopilot/references/evaluation.md)保留用户目标、验收标准、失败条件，以及交付质量、耗时和实测成本。
用 `autopilot eval search` 查历史证据，加 `--golden` 取出经复核的样本。用 `autopilot eval record` 补充实际用量、用过的工具等信息。
创建重复任务时用 `--cohort FAMILY DIFFICULTY RUBRIC` 标明任务类型、难度和验收标准版本。
`autopilot eval compare` 对比前后两个窗口内同类任务的首次检查通过率、耗时、美元费用和 Token 用量中位数，并列出样本数。

写工具前先查 playbook。`autopilot playbook search gh json` 默认按关键词搜索当前生效的脚本，可以找到从 GitHub CLI 输出中提取字段的内置工具。加上 `--kind tip` 可搜索技巧。搜索是只读操作，不计为应用经验或规避障碍。

1. **记录障碍**。用 `autopilot obstacle` 记录耽误的时间和问题是否可能重现。一次性事件只记在任务里，不生成经验。
2. **保存可复用的解法**。对于可重复的操作，优先编写 Python 脚本并配套测试。`autopilot lesson add <key> --title ... --body ... --script tool.py --test test_tool.py` 会自动识别脚本类型。需要判断的情形用 `tip` 给出指引，必须遵守的约束用 `policy`。
3. **为本轮选择指引**。`autopilot prompt` 会保留匹配的策略、内置技巧和针对特定 CLI 或标签的技巧。脚本按需查找，不自动列出。未限定 CLI 或标签的本地候选技巧也按需选用。supervisor 可以用 `--lesson <key>` 将指定条目加入本轮提示词。脚本不会自动运行。
4. **核查证据**。`--applies` 和 `--detect` 分别从屏幕内容识别适用场景和障碍。只有结果为 `achieved` 的轮次才能记为规避。对于脚本，还要确认它确实执行过，并帮助规避了障碍。
5. **验证**。同一条经验的当前修订版必须在至少两个不同任务中帮助规避障碍，并且从首次规避起就没有复发。
6. **写回**。`autopilot playbook promote` 把通过验证的经验写入 skill 的 [playbook](skills/autopilot/playbook/INDEX.md)，放在它自己的分支上；如果对本仓库有推送权限，还会发起一个 pull request。合并之后，它会随下一个带版本号的发布一起发出，并记录在[更新日志](skills/autopilot/CHANGELOG.md)里。没有推送权限时，经验保留在本地，仍可供自己的任务使用。

你可以在报告里看到这个过程。一个任务可以运行很多轮，比如每章一轮、每张工单一轮或每个版本一轮；它的报告以“障碍 × 轮次”矩阵的形式展示障碍，并给出每一轮的耗时和障碍燃尽图，让你看出后面的轮次是否比前面的更顺利。

完整的规则，包括什么算一次命中、什么算一次规避，见 [references/compounding.md](skills/autopilot/references/compounding.md)。

## 支持的 CLI

autopilot 没有针对各个 CLI 的适配器。supervisor 根据 CLI 的 `--help` 摸索出启动它的方式，而一条曾把任务带到终点的命令，会作为启动配方保存在 playbook 里。playbook 自带以下配方：

| CLI | 配方 | 实际运行到哪一步 |
|---|---|---|
| Claude Code（`claude`） | [launch-claude](skills/autopilot/playbook/entries/launch-claude.md) | 已把任务带到终点 |
| Codex（`codex`） | [launch-codex](skills/autopilot/playbook/entries/launch-codex.md) | 到就绪提示符和 goal 交接为止 |
| Devin for Terminal（`devin`） | [launch-devin](skills/autopilot/playbook/entries/launch-devin.md) | 在一次性的 home 里完成一个冒烟任务和一轮评审检查点。Devin 会话还将一个带仓库的任务推进到 PR 可评审，合并后的发布由监督者验证。 |

Devin 的配方最初是根据该 CLI 的帮助信息和文档推导出来的，随后由实际会话加以修正。它为每条说法标明了出处，凡是没有任何会话展示过的内容，仍然标为未验证。

对于其他任何 CLI，用 `--agent` 指定它；supervisor 会按 [references/agent-clis.md](skills/autopilot/references/agent-clis.md) 的说明推导出启动命令。这些机制靠读取 tmux 屏幕和输入按键来工作，所以不依赖任何特定的 CLI。没有 goal 命令的 CLI 会以普通消息的形式收到提示词。

## 配置

**环境要求**。`autopilot doctor --agent <cli>` 会检查全部要求；加上 `--fix`，它会用 Homebrew 安装缺失的 tmux。

- Python 3.9 或更高版本。CLI 只用到标准库。
- tmux 和 git。
- 一个在终端里运行的 agent CLI。
- `gh`，可选：pull request 关卡（`autopilot pr status`）和把经验贡献回来都靠它。

**请求的选项**。`--agent <cli>`、`--model <model>` 和 `--effort <level>` 选择内层 agent 的 CLI、模型和 effort。默认情况下，CLI 是本机安装的、带有启动配方的唯一另一个 agent CLI；有多个时会请你选择，一个都没有时则是你当前会话的 CLI 和模型。effort 默认为 `medium`。

**东西放在哪里**。autopilot 遵循 XDG Base Directory 布局：autopilot 所做之事的记录属于状态，你的任务所处理的代码属于数据，你自己添加的词典属于配置，可以重新获取的内容属于缓存。`XDG_STATE_HOME`、`XDG_DATA_HOME`、`XDG_CONFIG_HOME` 和 `XDG_CACHE_HOME` 设为绝对路径时各自移动一个根目录，`autopilot doctor` 会打印全部四个。随版本发布的内容（CLI、playbook、报告模板、内置词典）不属于以上任何一类：它们只从已安装的 skill 自身读取，克隆绝不会被用来顶替它：克隆是用来贡献经验的工作区。

```
~/.local/state/autopilot/
  supervisor/<task-id>/               外层 agent 的状态：task.json、ledger.jsonl、evidence/、prompts/
  supervisor/<task-id>/reports/index.html
  supervisor/retro/                   跨任务报告、带日期的快照及其索引
  supervisor/archive/                 已关闭任务的压缩原始记录及其清单
  supervisor/playbook/                试用中的候选经验
  tasks/<task-id>/                    内层 agent 的目录：JOURNAL.md、scripts/
~/.local/share/autopilot/             你的代码
  repositories/<owner>/<repository>/  任务所用仓库的共享克隆；本仓库的那一个也是贡献经验的地方（autopilot origin sync）
  worktrees/<task-id>/<repository>/   每个任务各自的 worktree
~/.config/autopilot/locales/          你自己添加的报告词典
~/.cache/autopilot/                   共享缓存
```

**存储维护。** 用 `autopilot --json maintenance --dry-run` 查看符合条件的存储数据，再用
`autopilot --json maintenance` 执行清理。到期时，监督器会启动后台清理，监看安静的会话时也会触发。
默认保留期为受管理的缓存 7 天、已关闭任务的工作树 30 天、闲置共享克隆 60 天、任务原始归档 180 天。
原始记录到期后，报告网址和历史事实仍可访问。如果保留原始 HTML 会抵消净节省，系统可用精简的历史报告替代。
如果两种报告版本都无法节省空间，系统会保留原始归档并说明原因。配置、清理条件和保护检查见
[存储维护策略](skills/autopilot/references/layout.md#storage-maintenance)。

没有指定仓库的任务在 `~/.local/state/autopilot/tasks/<task-id>/` 里运行（以上都是默认路径），这就是快速开始里的请求要写明写入哪个文件夹的原因。

**机器负载**。`autopilot resources` 读取负载、内存、磁盘和网络，并报告一个级别：`green`、`yellow` 或 `red`。`autopilot launch` 会先检查它，在已经饱和的机器上拒绝再启动一个内层 agent（supervisor 可以用 `--force` 强制启动）。负载高时，停滞检测会等待更久，并且会让正在运行的 agent 把繁重的工作串行执行。

**共享监督**。同一状态目录下启动的任务共用一个 supervisor。首次运行 `autopilot serve` 或 `autopilot launch` 时可用 `--agent codex|claude|devin` 选择 supervisor，默认是 Codex。后续会话沿用该选择。启动 worker 时将其参数放在 `--` 后。用 `autopilot supervisor status` 查看 tmux 会话、线程 ID、分配的任务及 watchdog 日志。直接交办任务时，supervisor 处理启动对话框和首次派发。之后，独立 watchdog 将需要关注的提示、评审检查点、静默画面和 worker 退出写入收件箱。supervisor pane 退出或会话消失时，watchdog 会重新打开原来的 CLI 会话和保存的 goal。任务记录和未确认的事件在恢复后仍可读取。watchdog 也会恢复 supervisor 启动的助手。Supervisor 默认带一名[全局副手](skills/autopilot/references/assistants.md)和一名[只读复盘助手](skills/autopilot/references/monitoring.md#dedicated-supervisor-review)。用 `autopilot supervisor deputy list` 查看副手。Supervisor 可以增开副手，也可以在任务验收通过时将仍在线的 Codex Worker 或助手转为副手，保留原会话上下文。用 `autopilot supervisor rsi stop` 停用复盘，用 `autopilot supervisor rsi start` 恢复。即使没有打开浏览器，控制台也会每 15 秒检查一次 watchdog，发现它退出就重新启动。用 `autopilot supervisor pause` 暂停监督，worker 可以继续运行。用 `autopilot supervisor resume` 恢复。所选 supervisor CLI 必须在 PATH 中。通过 `autopilot supervisor track` 登记交付 PR，即使 worker 空闲也会继续检查 GitHub。记录达成前需用 `--pr` 提供 PR URL，或事先登记。GitHub 必须确认已合并。

监督者在派发前准备[本地验收检查](skills/autopilot/references/acceptance-authority.md)，并在交付时复验。 底线不明确时，两个 agent 对标成熟的同类交付物；在定义问题、执行和评审阶段用覆盖模型查漏补缺，并用反例检验最终结论。

**报告语言**。总是包含英文，外加你的区域设置所对应的语言；中文、日文和韩文的词典已经内置，其他语言可以自行添加（[references/report.md](skills/autopilot/references/report.md)）。

**supervisor 的审批提示**。为 `autopilot` 可执行文件加一条允许规则就能消除它们；这条规则信任该 CLI 所做的一切。见 [references/agent-clis.md](skills/autopilot/references/agent-clis.md#running-the-cli-without-approvals)。

## 安全

首次运行之前请先读这一节。

- **内层 agent 默认跳过权限确认运行**。它在运行命令之前不会停下来询问，因此你的用户账户在那个终端里能做的事，它都能做。这是有意为之：无人值守的 agent 一旦停下来询问，就是在等待，而不是在工作。约束它的是整套安排的其余部分，而不是沙箱：它自己的任务目录和 worktree、提示词里的策略，以及一个盯着并记录一切的 supervisor。如果你要求保守运行，supervisor 会改用该 CLI 的自动审查模式；任务涉及生产系统时请这样做。
- **你自己设置的硬性限制仍然有效**。跳过权限确认并不会关闭你在 CLI 设置里的限制；这类提示仍会出现，supervisor 只回答任务策略允许的部分。
- **子 agent 默认关闭**，这是针对内层 agent 的。应你的要求，在 `autopilot task new` 上加 `--allow-subagents` 可以解除这个限制。
- **autopilot 保存的内容里，凭据和个人信息都经过脱敏**：账本、证据快照和报告。脱敏不作用于流向内层 agent 的内容；提示词和指引会原样到达它那里。不透明的系统标识符（UUID，设备、账户和订单 id）不被视为个人信息，永远不会被脱敏。
- **supervisor 从不读取机密**。`autopilot secret` 会从钥匙串（`--keychain`）、环境变量（`--env`）或文件（`--file`）里把机密输入到内层会话中；日志里只记录来源的名称。需要交互式登录时，请接入 tmux 会话自己完成。
- **合并、强制推送和删除仍然由你决定**，除非目标另有说明。

详情见 [references/security.md](skills/autopilot/references/security.md)。

## 帮助

运行 `autopilot serve --open` 打开本机控制台 `http://127.0.0.1:8765/`。控制台在单独的 tmux 会话中运行，就绪后打印地址。重复运行会复用同一会话。临时端口用 `--port 0`。运行 `autopilot --json serve` 可查看地址和会话名。只停止控制台时，将 `tmux kill-session -t =NAME` 中的 NAME 替换为该会话名。需要在前台运行并用 `Ctrl+C` 停止时，使用 `serve --foreground`。

新标签页默认打开 **Briefing**。进度告警显示在对应的任务行，展开可查看判断依据和最近采样时间。如果看到[采集器未运行](skills/autopilot/references/monitoring.md#missing-samples)的提示，请用 `autopilot version` 核对版本，并确认 supervisor 正在轮询 `autopilot supervisor inbox`。从 0.21 版起，下次读取收件箱即可启动采样，旧版 watchdog 可继续运行。刷新页面不会启动采样。

需要你决策时，**Needs you** 显示在最上方。点击 **Reply** 进入对应对话。展开任务可查看工作清单、阻塞原因和相关证据。

简报显示所跟踪 PR 的状态和验收进度。只有证据充分的验收项才计为通过。所有未关闭的任务排成一列，运行中的任务在前。每行显示进度、状态和已有的时间预估。Worker 尚未启动或已退出时，任务行会直接标明。**Updated** 取待办、阻塞事项和跟踪中的 PR 里最近的更新时间，**Checked** 显示上次健康采样时间。

在 **Briefing** 展开的任务行、任务的 **Details → Overview** 或项目共享对话中，点击 **Initial prompt** 可查看并复制脱敏后的 Worker 首轮派发指令。默认渲染 Markdown 并列出验收要求。点代码图标查看源码，复制时始终保留脱敏原文。通过文件派发时显示完整任务书。没有记录时，控制台会明确提示。

打开 **Supervisor** 即可私聊，无需先选任务。提问和讨论不会创建任务。说“修复登录问题”，Supervisor 就会着手处理。说“只建个任务记录登录问题”，它就会建好任务，暂不开工。Supervisor 只在缺少影响交付的关键信息时追问，建好任务后会回复任务 ID 和状态。

控制台会检查当前 Supervisor 会话是否[支持私聊](skills/autopilot/references/direct-conversation.md)。会话未运行时则检查负责唤醒它的 watchdog。若不支持或无法核实，输入区会显示 **Draft only**。此时可以查看历史消息、保留草稿，暂时无法发送。

侧栏按项目列出任务，每个任务下并列显示 Worker 和助理。可搜索项目或任务，侧栏收起时点击搜索图标。手机上打开导航抽屉切换成员。

点击项目名会展开列表，并打开首个可用的 Worker 与 Supervisor 的共享对话。旁边的箭头只展开或收起列表。没有可用的 Worker 频道时，点击项目名也只会展开或收起列表。点击任务名可与 Supervisor 私聊该任务。

没有登记仓库的独立技能任务，如果当前验收目标和任务工作副本中的技能名一致，就按技能名分组。

点击助理可查看派工方、最近一次派工和结果，过长或敏感的内容会隐藏。Supervisor 确认收到结果和验收结果是两个独立步骤。

点击 Worker 可查看其与 Supervisor 的对话，不会替双方标记已读。点击 **Join conversation** 起草消息，再选 **Send to both**，仅将这条消息以你的身份发给双方。Worker 的消息服务须支持接收共享消息。

在任意消息框中按 Enter 发送，按 Shift+Enter 换行。也可以按 Command+Enter 或 Ctrl+Enter 发送。

任务对话显示回复和已读回执。每个 Worker 有独立的收件箱，只能收取自己任务的消息。日常进展记在待办里。Supervisor 会在需要决策、出现新阻塞、达到关键里程碑或任务完成时通知你，也会遵守你指定的汇报频率。

对话按日期和较长的时间间隔分段，相邻的同一话题或同类事件归为一组。长消息可展开阅读全文。

同一轮的验收消息连续到达、间隔不足 15 分钟时，共用一个轮次标题。每项列出验收结论及相应的证据、差距或待验证内容。展开 **Details** 可查看更多信息。

任务标题旁分段显示完成进度，已取消事项和持续监控不计入。**Acceptance** 列出全部验收项，未达标和待验证的排在前面。展开单项可查看证据和改进方案。

已关闭的任务和已结束的会话仍在原项目下。点击 **Show older tasks** 可加载更早的任务。要删除非活跃任务，请点击任务旁的垃圾桶，核对要删除的路径，确认时须输入完整任务 ID。两条消息通道的记录、待办、报告和任务目录内的 worker 脚本等文件都会永久删除，任务 ID 不能复用。

同一次确认会删除列出的工作树。**已跟踪文件的本地修改、未跟踪文件和被忽略的文件都会永久丢失，不留备份。** 本地分支会保留其上的提交。仅由 `FETCH_HEAD` 引用的提交会保留在共享仓库中。工作树仍在使用或无法确认历史记录可保留时，[安全检查](skills/autopilot/references/layout.md#deleting-an-inactive-task)会阻止清理。自动维护仍只清理干净的工作树。

焦点在输入框外时，按 `/` 搜索项目或任务。控制台默认使用深色主题，已保存的主题设置会保留。方块组成的进度环显示步骤完成比例，已取消的步骤和持续监控不计入总数。验收结果单独显示。

桌面端点击侧栏右上角靠近分隔线的按钮可展开或收起侧栏，Autopilot 标志始终可见。手机端点击右上角菜单可打开导航。使用 **Conversation** 和 **Report** 切换当前任务的对话和沙箱报告。拖动分隔线，或聚焦后使用方向键、Home、End 调整面板宽度。报告未变时，轮询会保留阅读位置。**Settings** 将主题和布局保存在当前浏览器中。消息连接中断时，对话中会显示提示。

展开侧栏的 **System resources** 可查看 CPU、内存和磁盘用量。上传（↑）和下载（↓）速率并排显示，不计回环流量。任务在等待资源时，**Briefing** 会在对应任务行说明。展开逻辑核心数可查看每个核心的使用率。Linux 使用 `MemAvailable` 获取可用内存，macOS 则根据空闲、非活跃及推测性内存页估算。CPU 与网络速率需两次采样。

疑问和问题请提交到本仓库的 [issues](https://github.com/johnsonlee/autopilot/issues)：先搜索一下，然后新建一个 issue，附上你输入的请求、你的 agent CLI 及其版本，以及你看到的现象。不要包含凭据和个人数据。

常见问题：

**它能配合我的 agent CLI 使用吗？**
它就是为此而设计的：见[支持的 CLI](#支持的-cli)。对于还没有配方的 CLI，第一个任务会根据它的 `--help` 推导出一条配方。

**我能看到内层 agent 在做什么，或者介入吗？**
可以。`tmux ls` 会列出那个会话，它的名称以 `autopilot-` 开头；用这个名称运行 `tmux attach -t SESSION-NAME`，就能实时看到它，并且可以输入内容。

**Worker 可以找助理协作吗？**
共享 Supervisor 派发的每个任务默认配有[两名只读助理](skills/autopilot/references/assistants.md)，由 Worker 和 Supervisor 共用。每名助理收到第一项分工时才启动。每个 Worker 都可以通过 `assistant` 工具为自己的任务申请增派助理，由 Supervisor 决定是否批准。

**内层 agent 会启动原生子 agent 吗？**
默认不会。见[安全](#安全)。

**内层 agent 说做完了，其实没有做完，会怎样？**
supervisor 会亲自检查每一条标准。如果有一条不成立，它会告诉内层 agent 还缺什么，或者把这一轮以 `partial` 或 `failed` 关闭。只有以 `achieved` 关闭的轮次，才会为相应的经验记作一次对障碍的规避。

**我的经验会离开我的机器吗？**
只会以 pull request 的形式提交到本仓库，而且前提是已登录的 GitHub 用户对它有推送权限。否则，被提升的经验会留在本地克隆里。不会有任何内容被推送到默认分支，也没有 fork 这条退路。经验是为一类情形而写的，从不只为它出自的那一个任务：其中不出现人名、项目名、路径或 id，规则能识别出的这类内容会在记录经验时被遮蔽。

**所有东西都保存在哪里？**
autopilot 自己的状态默认在 `~/.local/state/autopilot` 下；见[配置](#配置)。指定了仓库的任务，会在 `~/.local/share/autopilot` 下的共享克隆上用它自己的 worktree 工作。

## 参与贡献

```sh
python3 -m venv .venv && .venv/bin/pip install coverage
make check     # 带覆盖率门槛的测试，然后是 skill lint；存在 .venv 时使用它
```

- **测试**位于 [tests/](tests)，用 `unittest` 运行。覆盖率门槛是 100% 的行覆盖和分支覆盖（[.coveragerc](.coveragerc)）。
- **Pull request** 遵循 [.github/pull_request_template.md](.github/pull_request_template.md)：问题、证据、验证方式、通用性、用数字表达的复利杠杆，以及这项改动由什么产生。CI 会对照模板检查描述。
- **版本**由发布工作流设定，绝不由 pull request 设定。请在更新日志的 `[Unreleased]` 下描述你的改动，不要动版本号。

[CONTRIBUTING.md](CONTRIBUTING.md) 里有详细说明，包括仓库结构、经验怎样贡献回来，以及给维护者的说明。

## 许可证

autopilot 基于 [Apache License, Version 2.0](LICENSE)（`Apache-2.0`）授权。

## 更新日志

[skills/autopilot/CHANGELOG.md](skills/autopilot/CHANGELOG.md) 里每个版本一节，最新的在前。发布列表见 [github.com/johnsonlee/autopilot/releases](https://github.com/johnsonlee/autopilot/releases)。
