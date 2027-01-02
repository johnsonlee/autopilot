# <img src=".github/autopilot.svg" width="36" height="36" align="absmiddle" alt=""> autopilot

[English](README.md) · [简体中文](README.zh.md) · [日本語](README.ja.md) · 한국어

[![CI](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml/badge.svg)](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/johnsonlee/autopilot)](https://github.com/johnsonlee/autopilot/releases/latest)
[![License](https://img.shields.io/github/license/johnsonlee/autopilot)](LICENSE)

**Turn user intent into deliverable outcomes without a human in the loop**

사람의 개입 없이, 사용자의 의도를 전달 가능한 결과물로

autopilot은 범용 도구입니다. 어떤 업무 분야든 의도를 한 줄로 말하면, autopilot이 그 의도를 스스로 검증한 결과물이 될 때까지 끌고 갑니다. 특히 여러 버전에 걸쳐 반복되는, 반복적인 장기 작업을 위해 설계되었습니다.

autopilot은 장애물과 그로 인해 소요된 시간을 기록합니다. 반복 작업에 쓸 수 있도록 supervisor가 테스트를 거친 스크립트와 지침을 플레이북에 저장할 수 있습니다. 어떤 장애물이 재발했고 어떤 장애물을 피했는지는 보고서에서 확인할 수 있습니다.

autopilot은 터미널의 에이전트 CLI에서 시작합니다. [빠른 시작](#빠른-시작)은 첫 결과까지 안내하고, 그다음 [작동 방식](#작동-방식)과 [진화 방식](#진화-방식)이 메커니즘을 설명합니다.

## 빠른 시작

아래에는 두 가지 입력이 나옵니다. **shell**이라고 표시된 블록은 터미널에 입력합니다. **에이전트 세션**이라고 표시된 블록은 에이전트 CLI 안에서, 그 CLI의 프롬프트에 입력합니다.

### 1. 필요한 것 확인하기

- macOS 또는 Linux의 터미널(CI는 macOS와 Ubuntu에서 테스트를 실행합니다).
- **설치되어 있고 로그인된 에이전트 CLI.** autopilot에는 감독하에 진행한 세션에서 기록한 Claude Code(`claude`), Codex(`codex`), Devin for Terminal(`devin`)의 시작 레시피가 들어 있습니다. 각 레시피를 어디까지 실행했는지, 그리고 다른 CLI에 대해서는 [지원하는 CLI](#지원하는-cli)를 참고하세요. 계속하기 전에 한 번 실행해서 메시지에 응답하는지 확인하세요.
- **Python 3.9 이상, tmux, git.** autopilot 자체의 CLI는 Python 표준 라이브러리만 사용합니다.
- **npx.** Node.js와 npm에 함께 들어 있습니다. 2단계의 설치 프로그램에만 필요합니다.

Shell, 무엇이 설치되어 있는지 확인합니다:

```sh
python3 --version
tmux -V
git --version
npx --version
```

찾을 수 없다고 나오는 명령이 곧 설치해야 할 항목입니다. 예를 들어 Homebrew를 쓰는 macOS에서는 `brew install tmux`입니다.

### 2. 스킬 설치하기

Shell:

```sh
npx skills add johnsonlee/autopilot --skill autopilot -g -a claude-code
npx skills list -g
```

autopilot은 스킬입니다. 스킬은 에이전트 CLI가 불러오는, 지침과 CLI가 담긴 폴더입니다. 첫 번째 명령은 에이전트 CLI가 스킬을 찾는 위치에 autopilot을 설치합니다. `-g`는 사용자 계정 단위로 설치하므로 어느 디렉터리에서 에이전트 CLI를 시작하든 사용할 수 있고, `-a claude-code`는 Claude Code용으로 설치합니다(사용하는 에이전트 CLI의 이름으로 바꾸세요). 두 번째 명령은 사용자 계정에 설치된 스킬을 나열합니다. 목록에 `autopilot`이 있으면 다음으로 넘어갑니다.

`-g`가 없으면 설치 프로그램은 현재 디렉터리의 프로젝트에 스킬을 넣고, 같은 디렉터리에서 시작한 에이전트 CLI만 그 스킬을 사용할 수 있습니다. 이 방식은 `npx skills list`로 확인합니다. `-a`와 `-g`가 모두 없으면 어떤 에이전트 CLI에, 어떤 범위로 설치할지 묻습니다. `npx skills --help`는 모든 옵션을 보여 줍니다. 설치된 스킬은 나중에 `npx skills update autopilot`으로 업데이트합니다.

`--skill autopilot`은 이 스킬만 설치합니다. 이 저장소에는 `report`도 있습니다. 보고서를 작성하고 고쳐 쓰고 검토하기 위한 별도의 스킬이며, autopilot의 어떤 것도 필요로 하지 않습니다. `npx skills add johnsonlee/autopilot --skill report -g -a claude-code`로 설치한 다음 에이전트 CLI에 보고서 작성이나 검토를 요청하세요. 에이전트 CLI는 쓰기 전에 [skills/report/SKILL.md](skills/report/SKILL.md)를 읽습니다.

### 3. 첫 작업 실행하기

> **첫 실행 전에:** 기본적으로 작업을 수행하는 에이전트는 권한 확인 프롬프트를 건너뛰고 실행되므로, 그 터미널에서 사용자 계정이 할 수 있는 일은 무엇이든 할 수 있습니다. 자세한 내용과 더 보수적인 대안은 [보안](#보안)에 있습니다.

Shell, 에이전트 CLI를 시작합니다(여기서는 Claude Code입니다. 이미 열려 있던 세션은 새 스킬을 인식하려면 다시 시작해야 할 수 있습니다):

```sh
claude
```

에이전트 세션, 메시지 하나로 입력합니다:

```
/autopilot create the folder ~/autopilot-demo and write glossary.md in it: 20 terms a first-time sailor should know, in alphabetical order, each defined in one sentence of at most 25 words
```

이 작업에는 여러분의 파일, 저장소, 데이터가 필요하지 않습니다. 스스로 폴더를 만들고 그 안에 파일 하나를 씁니다. `/autopilot`은 Claude Code가 설치된 스킬을 호출하는 방식입니다. 다른 CLI에서는 그 CLI가 스킬을 호출하는 방식으로 호출하세요. 이 문서의 요청은 함께 실린 출력과 일치하도록 영어 원문 그대로 두었습니다. 여러분의 요청은 원하는 언어로 작성해도 됩니다.

### 4. 지켜보고 결과 확인하기

요청을 입력한 세션이 작업을 준비하고 디스패치합니다. 이후에는 공유 supervisor가 이어받습니다.

1. 머신을 점검하고(`autopilot doctor`) 빠진 것이 있으면 알려 줍니다. 사용 중인 CLI가 supervisor 자신의 `autopilot` 명령을 승인해 달라고 요청할 수 있습니다. supervisor는 그런 프롬프트를 없애는 허용 규칙 하나를 제안합니다([자세히](skills/autopilot/references/agent-clis.md#running-the-cli-without-approvals)).
2. 요청을 측정 가능한 인수 기준이 있는 목표로 바꾸고, 작업을 수행하는 에이전트에게 줄 프롬프트를 정해진 템플릿에 따라 구성합니다. 템플릿은 목표 다음에, 내용이 있는 섹션을 Policy, Tips, Acceptance criteria 순으로 둡니다. 측정 가능하게 만들 수 없는 기준이 있으면 시작하기 전에 여러분에게 묻습니다. 위 요청의 경우 Claude Code에 제출되는 메시지는 다음과 같은 모습입니다. 이 블록은 축약한 예시입니다. 실제 실행을 캡처한 것도, 상시 정책의 전문도 아니며, `[...]`는 생략한 부분을 나타냅니다.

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

   이것은 실제로 제출되는 메시지입니다. supervisor가 `/goal`을 직접 입력한 다음 구성한 텍스트(목표와 내용이 있는 섹션)를 붙여 넣습니다. 다른 CLI는 그 실행 레시피가 지정하는 목표 입력 방식을 사용합니다([동작 방식](skills/autopilot/references/agent-clis.md#what-the-mechanisms-need-from-you)).

   이 예시는 README의 모든 언어 버전에서 동일하도록 영어 그대로 실었습니다. 각 부분은 차례로 목표(여러분의 요청), Policy(작업을 수행하는 에이전트가 지켜야 하는 규칙), Tips(이전 실행에서 얻은, 이 작업에 해당하는 교훈), Acceptance criteria(인수 기준)입니다. 여기서 인수 기준은 폴더와 파일이 요청에서 지정한 경로에 있을 것, 용어가 중복 없이 정확히 20개일 것, 모든 용어가 요트를 처음 타는 사람이 알아야 할 용어일 것, 알파벳순일 것, 각 정의가 정확히 한 문장일 것, 25단어를 넘는 정의가 없을 것입니다. 여러분은 의도만 말하면 됩니다. 인수 기준을 직접 쓸 필요가 없습니다. 요청에 기준이 적혀 있지 않으면 supervisor가 여러분의 의도에서 측정 가능한 기준을 도출하고, 도출할 수 없으면 시작하기 전에 여러분에게 묻습니다. `autopilot prompt`는 목표, 정책, 팁, 기준을 하나로 모을 뿐이며, 그것들을 생각해 내지는 않습니다. 여러분이 그 명령을 실행하거나 어떤 항목을 채울 필요도 없습니다. 여기에 보인 Tips 한 줄은 이 작업에 해당한 플레이북 안내의 한 예입니다. 해당하는 것이 없으면 프롬프트에 Tips 섹션이 없습니다. 그 뒤 supervisor는 각 기준을 자신의 명령으로 직접 확인합니다.

3. 별도의 tmux 세션에서 두 번째 에이전트를 시작하고 목표를 넘겨줍니다. 세션 이름은 `autopilot-`으로 시작합니다. Shell, 다른 터미널에서 세션을 나열합니다:

   ```sh
   tmux ls
   ```

   그 에이전트가 일하는 모습을 보거나 직접 입력하려면 `tmux attach -t SESSION-NAME`을 실행하되, `SESSION-NAME` 자리에 목록에 나온 이름을 넣으세요. `Ctrl-b d`로 세션에서 다시 빠져나옵니다.

4. 공유 supervisor가 워커의 이벤트를 처리합니다. 개입 내역과 진행 상황은 작업 보고서에서 확인할 수 있습니다.
5. 모든 기준을 자신의 명령으로 확인하고 작업을 닫습니다. 보고서는 작업이 만들어질 때부터 있고 작업이 실행되는 동안 최신 상태로 유지되므로 언제든 열어 볼 수 있습니다. 필요할 때 보고서를 생성하는 명령 `autopilot report`는 `report:`로 시작하는 줄에 파일 경로를 출력합니다.

supervisor가 작업을 달성했다고 보고하고, 결과물과 보고서가 제자리에 있으면 성공한 것입니다. Shell, 결과물을 읽고 이 머신의 작업 목록을 봅니다:

```sh
cat ~/autopilot-demo/glossary.md
ls ~/.local/state/autopilot/supervisor
```

보고서는 작업마다 HTML 파일 하나이며, 기본적으로 `~/.local/state/autopilot/supervisor/TASK-ID/reports/index.html`에 있습니다. `TASK-ID`는 여러분의 작업 id를 뜻하므로 그대로 입력하지 마세요. id 또는 전체 경로는 supervisor가 보고한 내용에서, 또는 두 번째 명령이 출력하는 목록에서 가져옵니다(거기서 `playbook`, `retro`, `archive`를 제외한 모든 폴더는 작업 id가 이름입니다). 이것은 기본 경로입니다. XDG 변수를 직접 설정했다면 supervisor가 보고하는 경로를 사용하세요(`autopilot doctor`가 네 개의 루트를 출력합니다). 파일은 브라우저로 엽니다. macOS에서는 `open` 뒤에 경로를 붙이고, Linux에서는 `xdg-open`을 씁니다.

다르게 흘러간다면 [도움말](#도움말)을 참고하세요.

## 예시

요청은 한 줄입니다. `/autopilot`, 작업을 수행하는 에이전트에 대한 선택 옵션, 그리고 여러분의 말로 쓴 작업 순입니다.

```
/autopilot [--agent <cli>] [--model <model>] [--effort <level>] <task>
```

따로 지정하지 않으면 작업을 수행하는 에이전트는 이 컴퓨터에 설치된 다른 에이전트 CLI에서 실행됩니다. 정확히 하나면 그것을 사용하고, 여러 개면 어느 것을 쓸지 묻습니다. 하나도 없으면 현재 세션과 같은 CLI와 모델을 사용합니다. effort는 `medium`입니다.

다음은 여러 분야에서 요청이 어떤 모습인지 보여 줍니다. 각 요청은 여러분이 갖고 있어야 하는 파일이나 저장소를 지정합니다:

```
/autopilot translate each chapter in book/en/ into Japanese under book/ja/, keeping every heading, figure and link
/autopilot reconcile exports/2026-11.csv against ledger.csv and list every unmatched row in reports/2026-11.md
/autopilot migrate each service in services/ to the new logging API, one pull request per service
/autopilot --agent codex --effort high make the test suite pass on Python 3.13
```

### 문서 일괄 처리

반복 작업은 흔히 한 묶음, 곧 배치로 옵니다. 항목이 많고, 항목마다 같은 일을 하는 형태입니다. 이 예시는 회의록이 든 폴더를 회의별 액션 목록으로 바꿉니다. 예시는 그 자체로 완결되어 있어서, 입력은 아래 명령이 만듭니다.

**입력**은 한 폴더에 있는 모든 `.txt` 파일이며, 파일 하나가 문서 하나입니다. 직접 쓴 회의록을 사용해도 되고, 작은 회의록 네 개를 만들어도 됩니다. 네 번째는 실패가 어떻게 처리되는지 볼 수 있도록 일부러 비워 둡니다. `~/autopilot-batch` 폴더는 아직 없어야 합니다. 그래야 배치가 아래에 보이는 내용 그대로의 파일 정확히 네 개로 이루어집니다. 아래 블록은 하나로 이어진 명령이므로 통째로 붙여 넣으세요. 폴더가 이미 있으면 첫 단계가 "File exists"로 실패하고, 아무것도 쓰거나 바꾸지 않습니다. 그럴 때는 여기와 요청 모두에서 다른 이름을 쓰세요. Shell:

```sh
mkdir ~/autopilot-batch &&
mkdir ~/autopilot-batch/in &&
cd ~/autopilot-batch/in &&
printf 'Venue call, 3 March. Ana sends the signed venue contract by 7 March. Ben asks the venue for a second projector. The room holds 80 people.\n' > 01-venue.txt &&
printf 'Catering call, 4 March. The budget is 1200 euros. Chen collects dietary needs from attendees by 10 March. The coffee supplier is the same as last year.\n' > 02-catering.txt &&
printf 'Speaker call, 5 March. Dana confirms the three speakers by 12 March. Ana drafts the schedule. Slides are due one week before the event.\n' > 03-speakers.txt &&
touch 04-empty.txt
```

**요청.** 에이전트 세션, 메시지 하나로 붙여 넣습니다:

```
/autopilot Process every .txt file in ~/autopilot-batch/in/ in alphabetical order of file name, one file at a time.
Before the first file, write ~/autopilot-batch/out/status.md with one row per input file, each in the state remaining. That list is the inventory of the batch; it does not change afterwards.
For each file NAME.txt, write ~/autopilot-batch/out/NAME.md with two parts: a one-sentence summary of the meeting, then a list of its action items, each with its owner and its due date.
A file has succeeded when its output exists and has both parts, every action item in the source notes is in the list exactly once, the list holds no item that is not in the notes, and each owner and each due date is as the notes state it, with "none stated" written where the notes name no owner or no date.
If a file cannot be processed, an empty or unreadable one for example, do not stop and do not retry it: write no output for it, record it as failed with the reason, and go on to the next file.
After each file, update its row in status.md to succeeded or failed, with the reason for a failure.
The batch is complete when no file remains: every file in the inventory was attempted exactly once and is either succeeded or failed. End status.md with one summary line giving how many files succeeded, failed and remain; the three numbers must add up to the number of files in the inventory.
```

요청의 각 줄이 정하는 것:

| 질문 | 요청에 담긴 답 |
|---|---|
| 어떤 항목을? | `~/autopilot-batch/in/`의 모든 `.txt` 파일. 시작할 때 한 번 인벤토리로 나열합니다. 샘플 입력에서는 식별 가능한 항목 네 개입니다. |
| 어떤 순서로? | 파일 이름의 알파벳순으로, 한 번에 하나씩. |
| 각 항목에서 무엇을 만드나? | `~/autopilot-batch/out/` 아래에 같은 이름의 Markdown 파일 하나. 요약과 액션 아이템이 들어갑니다. |
| 각 항목을 어떻게 확인하나? | 양방향으로 확인합니다. 원본의 모든 액션 아이템이 출력에 정확히 한 번씩 있고, 원본에 없는 항목은 출력에 하나도 없습니다. 담당자와 날짜는 원본에 적힌 그대로이며, 없는 경우 "none stated"로 표시합니다. |
| 하나가 실패하면? | 그 파일의 출력은 만들지 않고, 이유와 함께 `failed`라고 적은 행을 남기며, 재시도하지 않고 다음 파일을 처리합니다. |
| 어떻게 끝나나? | 남은 파일이 없을 때입니다. 모든 파일을 정확히 한 번씩 시도한 상태입니다. 상태 파일에는 항목마다 한 행이 있고, 성공·실패·남음의 개수를 합하면 인벤토리의 개수와 같습니다. |

**인수 체크리스트.** supervisor는 이 요청에서 인수 기준을 도출하고, 그 하나하나를 직접 검증합니다. 샘플 파일 네 개의 경우 기준은 아래 체크리스트가 됩니다. 요청에서 도출한 것이며, 실제 실행을 캡처한 것이 아닙니다:

- [ ] `~/autopilot-batch/out/status.md`의 인벤토리는 입력 파일 네 개이며, 파일마다 한 행이다. 어떤 파일 이름이 들어 있는지, 그리고 파일마다 정확히 한 행이라는 점은 목록이 작성된 뒤로 바뀌지 않는다. 갱신되는 것은 각 행의 상태와 이유다.
- [ ] 인벤토리의 모든 파일이 정확히 한 번씩 시도되었고, 파일 이름의 알파벳순으로 처리되었다. 최종 집계는 이 둘 중 어느 것도 증명하지 못한다. supervisor는 두 가지를 실행이 남긴 기록과 대조해 확인한다. 예를 들어 작업을 수행하는 에이전트의 저널, 그리고 상태 파일의 행이 바뀐 순서다.
- [ ] 모든 행은 `succeeded` 또는 `failed`로 끝나며 디스크의 실제 상태와 일치한다. 성공한 행에는 출력이 있고, 실패한 행에는 이유가 있고 출력이 없다.
- [ ] 회의록이 있는 파일 세 개는 각각 `~/autopilot-batch/out/` 아래에 같은 이름의 출력이 있다. 한 문장 요약, 이어서 액션 아이템 목록이다.
- [ ] 각 출력에서 원본 회의록의 모든 액션 아이템이 정확히 한 번씩 나오고, 지어낸 항목은 하나도 없다.
- [ ] 모든 담당자와 기한은 회의록에 적힌 그대로이고, 없는 것은 "none stated"로 표시되어 있다.
- [ ] 빈 파일 `~/autopilot-batch/in/04-empty.txt`는 이유와 함께 `failed`이고 출력이 없다. 즉 `~/autopilot-batch/out/04-empty.md`는 존재하지 않는다.
- [ ] 요약 줄은 성공 3, 실패 1, 남음 0이며, 세 숫자의 합은 인벤토리의 파일 4개와 같다.

**요청이 요구하는 결과.** 아래 두 블록은 샘플 파일 네 개로 요청 자체의 규칙을 보여 주는 예시입니다. 실제 실행을 캡처한 것이 아니며, 실제 출력의 문구는 다를 것입니다. 요청을 충족하는 상태 파일:

```
| File            | State     | Reason            |
|-----------------|-----------|-------------------|
| 01-venue.txt    | succeeded |                   |
| 02-catering.txt | succeeded |                   |
| 03-speakers.txt | succeeded |                   |
| 04-empty.txt    | failed    | the file is empty |

4 files: 3 succeeded, 1 failed, 0 remaining
```

그리고 세 번째 파일의 올바른 출력입니다. 이 회의록에는 액션 아이템이 세 개 있습니다. 담당자와 날짜가 모두 있는 것, 날짜가 없는 것, 담당자가 없는 것입니다. 세 개 모두 한 번씩 있고, 그 밖의 것은 없습니다:

```
Summary: the speaker call of 5 March settled who confirms the speakers, who drafts the schedule and when slides are due.

Action items:
- Confirm the three speakers. Owner: Dana. Due: 12 March.
- Draft the schedule. Owner: Ana. Due: none stated.
- Deliver the slides. Owner: none stated. Due: one week before the event.
```

Shell, 실제 파일을 읽습니다:

```sh
cat ~/autopilot-batch/out/status.md
cat ~/autopilot-batch/out/03-speakers.md
```

**무엇이 여러분의 지시이고 무엇이 autopilot인가.** 인벤토리, 순서, 실패한 파일에 대한 규칙, 상태 파일, 최종 집계는 여러분이 요청에 담는 지시입니다. autopilot에는 배치 옵션도, 자동 재시도도, 재개 명령도 없습니다. CLI의 도움말(`-h`)에도 그런 것은 없습니다. autopilot이 더하는 것은 어떤 작업에나 하는 일입니다. supervisor는 그 지시를 인수 기준으로 바꾸고, 작업을 수행하는 에이전트의 말을 그대로 믿는 대신 자신의 명령으로 확인하며, 기준이 충족될 때까지 그 에이전트가 계속 작업하게 합니다.

일찍 끝난 실행은 `remaining` 상태의 행을 남깁니다. 이어서 진행하는 것은 여러분이 작성하는 새 요청이며, 첫 요청이 정해 둔 것을 그 요청에 밝혀야 합니다. `~/autopilot-batch/out/status.md`의 인벤토리는 그대로 두고, 이미 성공했거나 실패한 파일의 행과 출력은 유지하며, 아직 남아 있는 파일만 처리하고, 최종 집계는 여전히 전체 인벤토리를 기준으로 낸다는 것입니다.

## 얻게 되는 것

실행 중에 원래 사람이 했을 일과, 그 일을 대신하는 것:

| 사람이 했을 일 | 대신하는 것 |
|---|---|
| "완료"의 의미를 정한다 | 작업이 시작되기 전에 요청이 정량화된 인수 기준을 가진 목표가 됩니다. |
| 프롬프트에 답하고, 멈춤을 알아채고, 방향을 바로잡는다 | 감독하는 에이전트가 작업을 수행하는 에이전트의 터미널을 지켜봅니다. 진행을 막는 프롬프트가 뜨거나 화면에 텍스트가 더 나오지 않으면 깨어나서 대화 상자에 답하고, 작업이 막혔거나 잘못된 방향으로 가고 있으면 구체적인 안내를 보냅니다. |
| 작업을 확인한다 | supervisor가 각 기준을 자신의 명령으로 검증합니다. 작업을 수행하는 에이전트의 "완료"는 증거로 받아들이지 않습니다. |
| 결과물을 끝까지 챙긴다 | supervisor는 모든 기준이 충족될 때까지 계속 지켜봅니다. 예를 들어 풀 리퀘스트는 병합될 때까지 지켜보며, 베이스 브랜치와 최신 상태로 맞추고, 충돌과 해결되지 않은 리뷰 코멘트가 없고, 모든 체크가 통과한 상태로 유지합니다. |
| 무슨 일이 있었는지 설명한다 | 모든 조치와 관찰이 해시 체인 원장에 기록되고, 각 작업에는 첫 명령부터 보고서가 있으며 실행되는 동안 최신 상태로 유지됩니다. |

작업이 끝났을 때 디스크에 남는 것:

- **결과물.** 요청에서 지정한 위치에 있습니다.
- **진화 보고서.** 작업마다 하나씩 만들어지는 자체 완결형 HTML 파일로, 자동, 라이트, 다크 테마를 지원합니다. 항상 영어로 작성되며, 로캘의 언어가 추가됩니다. 외부에서 아무것도 불러오지 않으며, 하나뿐인 인라인 스크립트는 선택한 언어와 테마를 기억하기만 합니다. 섹션은 핵심 요약, 장애물(여러 라운드 작업에서는 장애물 × 라운드 매트릭스), 공통 원인과 일시적 원인, 레버리지 순으로 정렬한 복리 계획, 실현된 복리, 그리고 라운드별 시간, 장애물 번다운, 증거 체인이 담긴 부록입니다. 자세한 내용: [references/report.md](skills/autopilot/references/report.md).
- **증거 체인.** supervisor가 한 모든 일이, 민감 정보를 가린 증거 파일과 함께 해시 체인 원장에 남습니다. `autopilot ledger`가 이를 검증합니다. 체인은 수정되거나, 순서가 바뀌거나, 삭제된 항목을 감지하고, 헤드 레코드는 끝부분이 잘려 나간 것을 감지합니다. 모든 보고서는 체인 끝의 해시를 출력합니다. 이를 다른 곳에 보관해 두면 나중에 `autopilot ledger <task> --expect <hash>`로 체인이 여전히 그 해시를 포함하고 있음을 증명할 수 있습니다.
- **교차 작업 보고서.** 최근 종료된 작업 10개를 다루는 자체 완결형 HTML 파일 하나로, 기본적으로 `~/.local/state/autopilot/supervisor/retro/all/index.html`에 있으며, 지금까지 보여 준 상태마다 날짜가 붙은 스냅샷이 그 옆에 남습니다. 작업을 닫을 때마다 갱신됩니다. 기계적으로 계산한 사실(결과, 장애물 × 작업 매트릭스, 기록된 비용, 반복되거나 재발한 장애물, 미해결 조치)을 supervisor 자신의 종합 분석과 구분해 기술하고, 읽을 수 없었던 것은 0이 아니라 알 수 없음으로 표시합니다. 자세한 내용: [references/report.md](skills/autopilot/references/report.md#the-cross-task-report).
- **아카이브.** 모든 창에서 벗어난 종료된 작업의 원본 기록은 `~/.local/state/autopilot/supervisor/archive/`(기본 경로) 아래에 압축해 보관하며, 모든 파일을 해시로 검증한 뒤에만 원본 파일을 삭제합니다. 보관된 작업에도 `autopilot ledger`와 `autopilot report`는 그대로 동작하고, `autopilot retro restore <task>`는 그 기록을 되돌려 씁니다.
- **교훈.** 이후의 실행을 위한 것입니다. [진화 방식](#진화-방식)을 참고하세요.

실행을 지켜보는 사람은 없습니다. 다음 결정은 여전히 여러분의 몫입니다.

- **의도.** 여러분이 밝힙니다. 측정 가능하게 만들 수 없는 인수 기준이 있으면 supervisor가 시작하기 전에 묻습니다.
- **시크릿과 로그인.** supervisor는 시크릿을 절대 읽지 않습니다. 키체인 항목, 환경 변수 또는 파일에서 가져와 세션에 입력하거나, 여러분이 세션에 접속해 직접 로그인을 마치도록 요청합니다.
- **작업 범위를 넘는 신뢰.** CLI의 "이 폴더를 신뢰하시겠습니까" 대화 상자에는 그 폴더가 여러분의 것이거나 여러분이 지정한 것일 때만 "예"라고 답합니다. 작업의 정책을 벗어나는 프롬프트는 여러분에게 가져옵니다.
- **병합, 강제 푸시, 삭제.** 목표에서 달리 정하지 않는 한 여러분의 몫입니다. 그때까지 풀 리퀘스트는 저장소의 규칙이나 여러분이 병합할 수 있는 상태로 유지됩니다.

## 작동 방식

대화 중인 에이전트가 작업을 준비하고 별도의 tmux 세션에서 **안쪽 에이전트**를 시작합니다. 안쪽 에이전트는 목표에 따라 작업합니다. 디스패치 이후에는 공유 **바깥쪽 supervisor**가 감독과 검증을 맡습니다.

```mermaid
flowchart LR
    you(["사용자"])
    outer["바깥쪽 에이전트<br/>감독하고 검증"]
    inner["안쪽 에이전트<br/>tmux에서 작업 수행"]
    playbook[("플레이북<br/>교훈")]

    you -- "/autopilot TASK" --> outer
    outer -- "목표, 안내,<br/>대화 상자 응답" --> inner
    inner -- "화면과 저널" --> outer
    outer -- "진행 상황, 그다음 보고서" --> you
    outer -- "재사용할 수 있는 해결책" --> playbook
    playbook -- "선택한 교훈" --> outer
```

바깥쪽 에이전트는 이 모든 일을 `autopilot` CLI를 통해 여섯 단계로 수행합니다.

1. **사전 점검.** `autopilot doctor`가 도구, `gh` 로그인, MCP 서버를 확인합니다. `autopilot playbook list`는 supervisor에게 교훈과 해당 CLI의 시작 레시피를 줍니다.
2. **정의.** `autopilot task new`가 작업을 만듭니다. 저장소를 지정한 작업은 공유 클론에서 자신만의 worktree를 받습니다.
3. **시작.** `autopilot prompt`가 목표를 구성합니다. 여러분의 목표, 이어서 Policy, Tips, Acceptance criteria 순이며, 이번 라운드에 선택한 교훈이 들어 있습니다. `autopilot launch`는 `autopilot resources`로 머신이 포화 상태가 아닌지 확인한 뒤 tmux에서 안쪽 CLI를 시작하고, `autopilot dispatch`가 목표를 넘겨주면서 라운드가 시작됩니다.
4. **감독.** 첫 작업을 시작하면 공유 supervisor가 실행됩니다. 디스패치 후에는 공유 받은 편지함에서 각 작업의 이벤트를 처리합니다. 워커를 직접 확인하려면 `autopilot watch`를 사용하세요. 이 명령은 안쪽 에이전트에 주의가 필요해질 때까지 대기합니다. 진행을 막는 프롬프트가 뜨거나, 한동안 화면에 새 단어가 나오지 않을 때입니다(타이머나 스피너는 진행으로 치지 않습니다). supervisor는 화면을 읽고 행동합니다. 대화 상자에는 `autopilot choose`, 안내에는 `autopilot send`, 시크릿이 필요할 때는 `autopilot secret`을 씁니다.
5. **검증과 보고.** supervisor는 각 기준을 확인하고, `autopilot round`로 결과를 기록하고, `autopilot stop`으로 작업을 닫습니다. 보고서는 작업 생성부터 종료까지, 작업 기록을 바꾸는 명령이 끝날 때마다 다시 생성됩니다. `autopilot report`는 필요할 때 생성합니다. 작업을 닫으면 교차 작업 보고서도 갱신되고, 그 창에서 벗어난 작업의 원본 기록이 보관됩니다.
6. **복리.** 장애물과 그 해결책은 발생하는 즉시 기록됩니다. 그것들이 이후 어떻게 되는지는 다음 섹션에서 다룹니다.

이 명령들은 여러분이 입력하지 않습니다. 바깥쪽 에이전트가 입력합니다. 바깥쪽 에이전트가 따르는 절차는 [skills/autopilot/SKILL.md](skills/autopilot/SKILL.md)이고, 세션을 어떻게 읽는지는 [references/session.md](skills/autopilot/references/session.md)에, 언제 개입하기로 판단하는지는 [references/supervision.md](skills/autopilot/references/supervision.md)에 있습니다.

## 진화 방식

[작업 평가](skills/autopilot/references/evaluation.md)는 목표와 인수 기준, 실패 조건, 결과물의 품질, 소요 시간과 실측 비용을 기록합니다.
`autopilot eval search`로 과거 근거를 찾고 `--golden`을 추가해 검토한 사례를 가져옵니다. 실제 사용량이나 사용한 도구는 `autopilot eval record`로 보충합니다.
반복 작업은 생성할 때 `--cohort FAMILY DIFFICULTY RUBRIC`으로 유형, 난이도와 평가 기준을 지정합니다.
`autopilot eval compare`는 비슷한 작업을 최근 구간과 직전 구간으로 나누어 첫 검사 통과율, 소요 시간·달러 비용·토큰 사용량의 중앙값과 표본 수를 보여 줍니다.

도구를 만들기 전에 플레이북부터 검색하세요. `autopilot playbook search gh json`은 기본적으로 현재 활성화된 스크립트를 키워드로 검색합니다. 이 예에서는 GitHub CLI 출력에서 필드를 추출하는 내장 도구를 찾습니다. `--kind tip`을 추가하면 팁을 검색합니다. 검색은 읽기 전용이며 교훈을 적용하거나 장애물을 피한 것으로 집계되지 않습니다.

1. **장애물을 기록합니다.** `autopilot obstacle`로 지연 시간과 재발 가능성을 기록합니다. 일회성 사건은 작업 기록에만 남기고 교훈으로 만들지 않습니다.
2. **재사용할 해결책을 저장합니다.** 반복할 수 있는 작업에는 Python 스크립트와 테스트를 우선 작성합니다. `autopilot lesson add <key> --title ... --body ... --script tool.py --test test_tool.py`는 유형을 스크립트로 자동 판별합니다. 판단이 필요한 경우에만 `tip`으로 지침을 제시하고, 지켜야 할 제약에는 `policy`를 씁니다.
3. **라운드에 필요한 지침을 선택합니다.** `autopilot prompt`는 조건에 맞는 정책, 내장 팁, 특정 CLI나 태그에 해당하는 팁을 포함합니다. 스크립트 목록은 자동으로 표시되지 않으므로 필요할 때 검색합니다. CLI나 태그 제한이 없는 로컬 후보 팁도 필요할 때 선택합니다. supervisor는 `--lesson <key>`로 이번 라운드의 프롬프트에 원하는 항목을 추가할 수 있습니다. 스크립트를 추가해도 자동으로 실행되지는 않습니다.
4. **증거를 확인합니다.** 화면에서 `--applies` 패턴은 교훈이 적용되는 상황을, `--detect` 패턴은 장애물을 감지합니다. 결과가 `achieved`인 라운드에서만 회피를 인정합니다. 스크립트의 경우 실제로 실행되어 장애물을 피하는 데 도움이 되었는지도 확인합니다.
5. **검증합니다.** 현재 리비전이 서로 다른 작업 두 개 이상에서 장애물을 피하는 데 도움이 되었고, 처음 피한 뒤로 재발하지 않아야 합니다.
6. **다시 기록합니다.** `autopilot playbook promote`는 검증된 교훈을 별도의 브랜치에서 스킬의 [플레이북](skills/autopilot/playbook/INDEX.md)에 기록하고, 이 저장소에 푸시 권한이 있으면 풀 리퀘스트를 엽니다. 병합되면 다음 버전 릴리스에 포함되어 [변경 이력](skills/autopilot/CHANGELOG.md)에 기록됩니다. 푸시 권한이 없으면 로컬에 남으며, 여러분의 작업에서 계속 사용할 수 있습니다.

이 과정은 보고서에서 볼 수 있습니다. 하나의 작업은 챕터마다, 티켓마다, 버전마다 한 번씩처럼 여러 라운드를 실행할 수 있습니다. 보고서는 장애물을 장애물 × 라운드 매트릭스로 보여 주고, 각 라운드에 걸린 시간과 장애물 번다운도 보여 주므로, 나중 라운드가 앞선 라운드보다 나아졌는지 알 수 있습니다.

무엇을 적중으로, 무엇을 회피로 보는지를 포함한 전체 규칙: [references/compounding.md](skills/autopilot/references/compounding.md).

## 지원하는 CLI

autopilot에는 CLI별 어댑터가 없습니다. supervisor는 CLI의 `--help`에서 시작 방법을 알아내고, 작업을 끝까지 수행해 낸 명령은 시작 레시피로 플레이북에 남습니다. 플레이북에는 다음 레시피가 들어 있습니다.

| CLI | 레시피 | 어디까지 실행했는가 |
|---|---|---|
| Claude Code(`claude`) | [launch-claude](skills/autopilot/playbook/entries/launch-claude.md) | 작업을 끝까지 수행함 |
| Codex(`codex`) | [launch-codex](skills/autopilot/playbook/entries/launch-codex.md) | 준비 프롬프트와 goal 전달까지 |
| Devin for Terminal(`devin`) | [launch-devin](skills/autopilot/playbook/entries/launch-devin.md) | 일회용 home에서 스모크 작업과 리뷰 체크포인트를 각각 한 차례 실행했습니다. 저장소 작업에서는 Devin 세션이 PR을 검토 가능 상태로 전환했고, 감독자가 병합 후 릴리스를 검증했습니다. |

Devin 레시피는 처음에 CLI의 도움말과 문서에서 도출한 뒤, 실제 세션으로 바로잡은 것입니다. 각 서술마다 출처를 밝히며, 어떤 세션에서도 확인하지 못한 내용은 미검증으로 표시해 둡니다.

그 밖의 CLI는 `--agent`로 지정합니다. supervisor는 [references/agent-clis.md](skills/autopilot/references/agent-clis.md)에 설명된 대로 시작 명령을 도출합니다. 이 메커니즘은 tmux 화면을 읽고 키를 입력하는 방식이므로 특정 CLI에 묶인 것이 없습니다. goal 명령이 없는 CLI는 프롬프트를 일반 메시지로 받습니다.

## 설정

**요구 사항.** `autopilot doctor --agent <cli>`가 모두 확인합니다. `--fix`를 붙이면 없는 tmux를 Homebrew로 설치합니다.

- Python 3.9 이상. CLI는 표준 라이브러리만 사용합니다.
- tmux와 git.
- 터미널에서 실행되는 에이전트 CLI.
- `gh`(선택 사항). 풀 리퀘스트 게이트(`autopilot pr status`)와 교훈을 기여하는 데 쓰입니다.

**요청 옵션.** `--agent <cli>`, `--model <model>`, `--effort <level>`은 안쪽 에이전트의 CLI, 모델, effort를 선택합니다. 기본적으로 CLI는 시작 레시피가 있는, 설치된 유일한 다른 에이전트 CLI입니다. 여러 개면 선택하도록 묻고, 하나도 없으면 현재 세션의 CLI와 모델이 됩니다. effort의 기본값은 `medium`입니다.

**보관 위치.** autopilot은 XDG Base Directory 레이아웃을 따릅니다. autopilot이 한 일의 기록은 상태, 작업이 다루는 코드는 데이터, 여러분이 추가하는 사전은 설정, 다시 가져올 수 있는 것은 캐시입니다. `XDG_STATE_HOME`, `XDG_DATA_HOME`, `XDG_CONFIG_HOME`, `XDG_CACHE_HOME`은 절대 경로로 설정하면 각각 루트 하나를 옮기며, `autopilot doctor`가 네 개를 모두 출력합니다. 버전과 함께 제공되는 것(CLI, 플레이북, 보고서 템플릿, 기본 사전)은 이 중 어느 것에도 속하지 않습니다. 설치된 스킬 자체에서 읽으며, 클론이 그 자리를 대신하는 일은 없습니다. 클론은 교훈을 기여하기 위한 작업 공간입니다.

```
~/.local/state/autopilot/
  supervisor/<task-id>/               바깥쪽 에이전트의 상태: task.json, ledger.jsonl, evidence/, prompts/
  supervisor/<task-id>/reports/index.html
  supervisor/retro/                   교차 작업 보고서, 날짜가 붙은 스냅샷, 그 인덱스
  supervisor/archive/                 종료된 작업의 압축된 원본 기록과 그 매니페스트
  supervisor/playbook/                시험 중인 교훈 후보
  tasks/<task-id>/                    안쪽 에이전트의 디렉터리: JOURNAL.md, scripts/
~/.local/share/autopilot/             여러분의 코드
  repositories/<owner>/<repository>/  작업이 다루는 저장소의 공유 클론. 이 저장소의 클론은 교훈을 기여하는 곳이기도 합니다 (autopilot origin sync)
  worktrees/<task-id>/<repository>/   작업별 worktree
~/.config/autopilot/locales/          여러분이 추가하는 보고서 사전
~/.cache/autopilot/                   공유 캐시
```

**저장소 유지보수.** `autopilot --json maintenance --dry-run`으로 대상 데이터를 확인하고
`autopilot --json maintenance`로 정리를 실행합니다. 감독 에이전트는 조용한 세션을 감시하는 동안에도
정리 시점이 되면 백그라운드 작업을 시작합니다. 기본 보존 기간은 관리 대상 캐시 7일, 종료된 작업의 워크트리
30일, 미사용 공유 클론 60일, 작업 원본 아카이브 180일입니다. 원본 기록이 만료된 뒤에도 같은 URL에서 보고서와
과거 사실을 확인할 수 있습니다. 원래 HTML을 보존할 경우 순수하게 절약되는 공간이 없다면 간략한 이력 보고서로
대체할 수 있습니다. 두 방식 모두 공간을 절약하지 못하면 아카이브를 보존하고 그 이유를 보고합니다.
설정과 정리 조건, 데이터 보호 방법은
[유지보수 정책](skills/autopilot/references/layout.md#storage-maintenance)을 참고하세요.

저장소를 지정하지 않은 작업은 `~/.local/state/autopilot/tasks/<task-id>/`에서 실행됩니다(모두 기본 경로입니다). 빠른 시작의 요청이 파일을 쓸 폴더를 지정하는 이유가 이것입니다.

**머신 부하.** `autopilot resources`는 부하, 메모리, 디스크, 네트워크를 읽고 `green`, `yellow`, `red` 중 하나의 수준을 보고합니다. `autopilot launch`는 이를 먼저 확인하고, 포화 상태인 머신에서는 안쪽 에이전트를 하나 더 시작하기를 거부합니다(supervisor가 `--force`로 무시할 수 있습니다). 부하가 높으면 멈춤 감지가 더 오래 기다리고, 실행 중인 에이전트는 무거운 작업을 순차적으로 하라는 안내를 받습니다.

**공유 감독.** 동일한 상태 디렉터리에서 시작한 작업은 supervisor 하나를 공유합니다. 처음 `autopilot serve` 또는 `autopilot launch`를 실행할 때 `--agent codex|claude|devin`으로 supervisor를 선택할 수 있습니다. 기본값은 Codex입니다. 이후 세션에서도 같은 선택을 사용합니다. 실행할 때 워커에 전달할 인수는 `--` 뒤에 둡니다. `autopilot supervisor status`에서 tmux 세션, 스레드 ID, 할당된 작업, watchdog 로그를 확인할 수 있습니다. 직접 작업을 요청하면 supervisor가 시작 대화 상자와 첫 디스패치를 처리합니다. 이후 별도 watchdog이 주의가 필요한 프롬프트, 리뷰 체크포인트, 변화가 없는 화면과 워커 종료를 받은 편지함에 기록합니다. supervisor의 페인이 종료되거나 세션이 사라지면 watchdog이 원래 CLI 세션과 저장된 목표를 재개합니다. 작업 기록과 확인 전 이벤트는 재시작 이후에도 유지됩니다. watchdog은 supervisor가 시작한 도우미도 복구합니다. 기본으로 [전역 부관](skills/autopilot/references/assistants.md)과 [읽기 전용 검토 도우미](skills/autopilot/references/monitoring.md#dedicated-supervisor-review)를 한 명씩 둡니다. `autopilot supervisor deputy list`로 부관을 확인합니다. supervisor는 부관을 추가하거나 작업 검증을 마칠 때 실행 중인 Codex 워커나 도우미의 대화를 유지하면서 부관으로 전환할 수 있습니다. `autopilot supervisor rsi stop`으로 검토를 중지하고 `autopilot supervisor rsi start`로 재개합니다. 브라우저를 닫아도 콘솔은 15초마다 watchdog을 확인하고 종료된 경우 다시 시작합니다. `autopilot supervisor pause`로 워커를 계속 실행한 채 감독을 중지하고, `autopilot supervisor resume`로 재개할 수 있습니다. 선택한 supervisor CLI가 PATH에 있어야 합니다. `autopilot supervisor track`으로 결과물 PR을 등록하면 워커가 대기할 때도 GitHub를 확인합니다. 달성을 기록하려면 URL을 `--pr`로 전달하거나 미리 등록하세요. GitHub가 합병을 확인해야 합니다.

감독자가 작업 전에 [로컬 검증](skills/autopilot/references/acceptance-authority.md)을 준비하고 최종 결과물에서 재실행합니다. 기준이 불분명하면 두 에이전트가 널리 쓰이는 동종 결과물을 비교하고, 범위와 반례를 점검합니다.

**보고서 언어.** 항상 영어이며, 로캘의 언어가 추가됩니다. 중국어, 일본어, 한국어 사전이 들어 있고 다른 언어도 추가할 수 있습니다([references/report.md](skills/autopilot/references/report.md)).

**supervisor의 승인 프롬프트.** `autopilot` 실행 파일에 대한 허용 규칙 하나로 없앨 수 있습니다. 이 규칙은 CLI가 하는 모든 일을 신뢰합니다. [references/agent-clis.md](skills/autopilot/references/agent-clis.md#running-the-cli-without-approvals)를 참고하세요.

## 보안

첫 실행 전에 읽어 주세요.

- **안쪽 에이전트는 기본적으로 권한 확인을 건너뛰고 실행됩니다.** 명령을 실행하기 전에 멈춰서 묻지 않으므로, 그 터미널에서 사용자 계정이 할 수 있는 일은 무엇이든 할 수 있습니다. 이는 의도된 것입니다. 사람이 지켜보지 않는 에이전트가 멈춰서 묻는다면, 그것은 일하는 것이 아니라 기다리는 것입니다. 에이전트를 제한하는 것은 샌드박스가 아니라 나머지 구성입니다. 자신만의 작업 디렉터리와 worktree, 프롬프트에 담긴 정책, 그리고 모든 것을 지켜보고 기록하는 supervisor입니다. 보수적인 실행을 요청하면 supervisor는 대신 CLI의 자동 검토 모드를 사용합니다. 작업이 프로덕션 시스템을 건드린다면 그렇게 하세요.
- **여러분이 직접 설정한 강제 차단은 여전히 적용됩니다.** 권한 확인을 건너뛴다고 해서 CLI 설정의 제한이 꺼지지는 않습니다. 그런 프롬프트는 여전히 나타나며, supervisor는 작업의 정책이 허용하는 것에만 답합니다.
- **서브에이전트는 안쪽 에이전트에서 기본적으로 꺼져 있습니다.** 여러분이 요청하면 `autopilot task new`의 `--allow-subagents`가 이를 해제합니다.
- **자격 증명과 개인정보는 autopilot이 저장하는 내용에서 가려집니다.** 원장, 증거 캡처, 보고서가 해당합니다. 안쪽 에이전트로 흘러가는 내용에는 가림 처리가 적용되지 않으며, 프롬프트와 안내는 수정 없이 전달됩니다. 불투명한 시스템 식별자(UUID, 기기·계정·주문 id)는 개인정보로 취급하지 않으며 절대 가리지 않습니다.
- **supervisor는 시크릿을 절대 읽지 않습니다.** `autopilot secret`이 키체인(`--keychain`), 환경 변수(`--env`) 또는 파일(`--file`)에서 가져와 안쪽 세션에 입력하며, 로그에는 출처의 이름만 남습니다. 대화형 로그인은 tmux 세션에 접속해 직접 하세요.
- **병합, 강제 푸시, 삭제는 여전히 여러분이 결정합니다.** 목표에서 달리 정한 경우는 예외입니다.

자세한 내용: [references/security.md](skills/autopilot/references/security.md).

## 도움말

`autopilot serve --open`으로 `http://127.0.0.1:8765/`에서 로컬 콘솔을 엽니다. 전용 tmux 세션에서 실행하고 준비되면 URL을 표시합니다. 다시 실행하면 같은 세션을 사용합니다. 임시 포트는 `--port 0`으로 지정합니다. `autopilot --json serve`로 URL과 세션 이름을 확인할 수 있습니다. 콘솔만 종료하려면 `tmux kill-session -t =NAME`의 NAME에 해당 세션 이름을 넣어 실행합니다. `serve --foreground`로 실행하면 `Ctrl+C`로 종료할 수 있습니다.

새 탭을 열면 **Briefing** 이 표시됩니다. 진행 상황에 대한 경고는 해당 작업 행에 표시됩니다. 행을 펼치면 판단 근거와 마지막 측정 시각을 확인할 수 있습니다. [수집기가 실행되지 않는다](skills/autopilot/references/monitoring.md#missing-samples)는 안내가 표시되면 `autopilot version`으로 버전을 확인하고 supervisor가 `autopilot supervisor inbox`를 주기적으로 실행하는지 확인하세요. 0.21 버전부터는 다음에 받은 편지함을 읽을 때 이전 버전의 watchdog을 그대로 실행하면서 측정을 시작할 수 있습니다. 페이지를 새로 고쳐도 측정은 시작되지 않습니다.

결정이 필요하면 **Needs you** 가 맨 위에 표시됩니다. **Reply** 를 눌러 해당 대화를 여세요. 작업을 펼치면 할 일, 장애 요인과 원인, 근거를 확인할 수 있습니다.

추적 중인 PR의 상태와 근거를 바탕으로 통과가 확인된 검수 항목 수를 볼 수 있습니다. 열린 작업은 모두 한 열에 표시되며 실행 중인 작업이 맨 위에 옵니다. 워커가 아직 시작되지 않았거나 이미 종료된 경우에도 해당 작업 행에서 확인할 수 있습니다. 각 행에는 진행 상황, 상태, 추정 가능한 경우 남은 시간이 표시됩니다. **Updated** 는 할 일, 장애 요인, 추적 중인 PR 중 가장 최근의 업데이트 시각이고 **Checked** 는 마지막으로 상태를 측정한 시각입니다.

**Briefing** 에서 펼친 작업 행, 작업의 **Details → Overview** 또는 프로젝트 공유 대화에서 **Initial prompt** 를 선택하면 워커에게 처음 내린 지시를 민감한 정보가 가려진 상태로 확인하고 복사할 수 있습니다. 기본 화면에는 Markdown 서식과 인수 조건이 표시됩니다. 코드 아이콘을 누르면 원문을 볼 수 있습니다. 복사할 때는 항상 민감한 정보를 가린 원문을 사용합니다. 파일로 전달한 경우 작업 지시서 전문이 표시됩니다. 기록이 없으면 콘솔에서 알려 줍니다.

**Supervisor** 를 열면 작업을 선택하지 않고도 비공개로 대화할 수 있습니다. 질문이나 논의만으로는 작업이 생성되지 않습니다. “로그인 오류를 고쳐 줘”라고 하면 작업을 시작하고, “로그인 오류에 대한 작업만 등록해 줘”라고 하면 등록만 합니다. supervisor는 작업에 꼭 필요한 정보가 빠졌을 때만 되묻고, 작업을 만들면 ID와 상태를 알려 줍니다.

콘솔은 현재 supervisor 세션이 [비공개 메시지를 지원하는지](skills/autopilot/references/direct-conversation.md) 확인합니다. 세션이 실행 중이 아니면 watchdog을 확인합니다. 지원하지 않거나 지원 여부를 확인할 수 없으면 **Draft only** 가 표시됩니다. 기존 메시지를 읽고 초안을 보관할 수 있지만 전송할 수는 없습니다.

사이드바에는 프로젝트별로 작업이 표시됩니다. 각 작업 아래에는 워커와 도우미가 같은 단계에 나란히 놓입니다. 프로젝트나 작업을 검색할 수 있으며 사이드바가 접혀 있으면 검색 아이콘을 선택하세요. 휴대전화에서는 탐색 메뉴를 열어 팀원을 전환합니다.

프로젝트 이름을 선택하면 목록이 펼쳐지고 사용 가능한 첫 번째 워커와 supervisor의 공유 대화가 열립니다. 이름 옆의 화살표는 목록을 펼치거나 접기만 합니다. 사용할 수 있는 워커 채널이 없으면 프로젝트 이름도 같은 역할을 합니다. 작업 이름을 선택하면 supervisor와 해당 작업에 대해 비공개로 대화할 수 있습니다.

등록된 저장소가 없는 독립 스킬 작업은 현재 검수 대상과 작업 사본의 스킬 이름이 일치하면 해당 이름으로 묶습니다.

도우미를 선택하면 누가 일을 맡겼는지, 가장 최근에 맡긴 일과 결과를 확인할 수 있습니다. 길거나 민감한 내용은 숨겨집니다. supervisor는 결과 수신 확인과 검수를 별도로 진행합니다.

워커를 선택하면 양쪽의 읽음 상태를 바꾸지 않고 supervisor와의 대화를 볼 수 있습니다. **Join conversation** 으로 초안을 작성하고 **Send to both** 를 누르면 해당 글만 본인 이름으로 양쪽에 전달됩니다. 워커가 공유 글을 받으려면 메시지 서비스가 공유 글 수신을 지원해야 합니다.

모든 메시지 입력란에서 Enter를 누르면 전송되고 Shift+Enter를 누르면 줄이 바뀝니다. Command+Enter 또는 Ctrl+Enter로도 전송할 수 있습니다.

작업 대화에는 답변과 읽음 표시가 나타납니다. 각 워커는 담당 작업 전용 받은 편지함을 사용합니다. 일상적인 진행 상황은 할 일에 기록합니다. 별도의 보고 주기를 요청하지 않으면 supervisor는 결정이 필요하거나 새로운 장애물이 생겼을 때, 주요 이정표에 도달하거나 작업을 완료했을 때 알립니다.

대화는 날짜가 바뀌거나 시간 간격이 길어지면 구분되며, 같은 주제나 같은 유형의 이벤트가 연달아 나오면 한데 묶입니다. 긴 메시지는 펼쳐서 전문을 읽을 수 있습니다.

같은 라운드의 검수 결과가 15분 미만의 간격으로 연달아 도착하면 한 제목 아래에 표시됩니다. 각 항목에서 판정과 근거, 미달 사항 또는 확인이 필요한 내용을 볼 수 있습니다. **Details** 를 펼치면 자세한 내용을 볼 수 있습니다.

작업 제목 옆에 완료율이 구간별로 표시됩니다. 취소된 항목과 지속적인 모니터링은 계산에서 제외됩니다. **Acceptance** 에는 모든 검수 항목이 표시되며, 미달하거나 검증이 필요한 항목이 먼저 나옵니다. 항목을 펼쳐 근거와 개선 방안을 확인하세요.

닫힌 작업과 종료된 세션은 원래 프로젝트에 남습니다. **Show older tasks** 를 선택하면 이전 작업을 더 불러올 수 있습니다. 비활성 작업을 삭제하려면 목록에서 휴지통 아이콘을 누르고 삭제할 경로를 확인하세요. 삭제를 확정할 때 작업 ID를 정확히 입력합니다. 두 채널의 대화, 할 일, 보고서와 워커 스크립트를 포함한 작업 파일이 영구 삭제되며 ID는 재사용할 수 없습니다.

한 번의 확인으로 목록에 있는 작업 트리도 삭제됩니다. **추적 중인 파일의 로컬 변경 사항, 추적되지 않은 파일과 Git이 무시하는 파일이 모두 백업 없이 영구 삭제됩니다.** 로컬 브랜치의 커밋은 유지됩니다. `FETCH_HEAD`에서만 참조하는 커밋은 공유 저장소에 보존됩니다. 작업 트리가 사용 중이거나 커밋 이력이 남는지 확인할 수 없으면 [안전 검사](skills/autopilot/references/layout.md#deleting-an-inactive-task)에서 삭제를 차단합니다. 자동 유지 관리에서는 계속해서 변경 사항이 없는 작업 트리만 정리합니다.

입력란 밖에서 `/` 키를 눌러 프로젝트나 작업을 검색할 수 있습니다. 기본 테마는 다크 모드이며 저장한 테마가 있으면 해당 설정을 유지합니다. 작은 정사각형으로 이루어진 진행률 링은 취소된 단계와 상시 모니터링을 제외한 단계의 완료 비율을 보여 줍니다. 인수 기준 충족 여부는 별도로 표시합니다.

데스크톱에서는 사이드바 오른쪽 위 구분선 옆의 버튼으로 사이드바를 펼치거나 접습니다. 접어도 Autopilot 로고는 그대로 보입니다. 휴대전화에서는 오른쪽 위 메뉴 버튼으로 목록을 엽니다. **Conversation** 과 **Report** 에서 선택한 작업의 대화와 샌드박스 보고서를 전환합니다. 구분선을 끌거나 방향키, Home, End로 너비를 조절할 수 있습니다. 보고서가 바뀌기 전까지 주기적으로 갱신해도 스크롤 위치가 유지됩니다. **Settings** 에서 선택한 테마와 레이아웃은 브라우저에 저장됩니다. 메시지 연결이 끊기면 대화에 알림이 표시됩니다.

사이드바에서 **System resources** 를 펼치면 CPU, 메모리, 디스크 사용량을 볼 수 있습니다. 루프백을 제외한 업로드(↑)와 다운로드(↓) 속도는 한 줄로 표시됩니다. 리소스를 기다리는 작업은 **Briefing** 에서 확인할 수 있습니다. 논리 코어 수를 펼치면 코어별 사용률을 볼 수 있습니다. 가용 메모리는 Linux에서 `MemAvailable`을 사용하고 macOS에서는 여유·비활성·추측 페이지로 추정합니다. CPU 및 네트워크 속도는 두 번 측정한 후 표시됩니다.

질문과 문제는 저장소의 [issues](https://github.com/johnsonlee/autopilot/issues)에 올려 주세요. 먼저 검색해 보고, 없으면 입력한 요청, 사용 중인 에이전트 CLI와 그 버전, 그리고 본 내용을 적어 새 issue를 여세요. 자격 증명과 개인 데이터는 빼 주세요.

자주 묻는 질문:

**제가 쓰는 에이전트 CLI에서도 동작하나요?**
그렇게 되도록 만들어졌습니다. [지원하는 CLI](#지원하는-cli)를 참고하세요. 레시피가 없는 CLI로 실행하는 첫 작업이 그 CLI의 `--help`에서 레시피를 도출합니다.

**안쪽 에이전트가 무엇을 하는지 보거나 개입할 수 있나요?**
네. `tmux ls`가 세션을 나열하는데, 그 이름은 `autopilot-`으로 시작합니다. 그 이름으로 `tmux attach -t SESSION-NAME`을 실행하면 실시간으로 볼 수 있고 입력도 할 수 있습니다.

**워커가 도우미에게 작업을 맡길 수 있나요?**
공유 supervisor가 관리하는 각 작업에는 기본적으로 [읽기 전용 도우미 두 명](skills/autopilot/references/assistants.md)이 배정됩니다. 워커와 supervisor가 함께 사용하며, 각 도우미는 처음 일을 맡을 때 시작합니다. 모든 워커는 `assistant` 도구로 자기 작업에 필요한 도우미를 더 요청할 수 있습니다. 승인 여부는 supervisor가 결정합니다.

**안쪽 에이전트가 네이티브 서브에이전트를 시작하나요?**
기본적으로는 아닙니다. [보안](#보안)을 참고하세요.

**안쪽 에이전트가 끝났다고 하는데 실제로는 끝나지 않았다면 어떻게 되나요?**
supervisor가 모든 기준을 직접 확인합니다. 충족되지 않은 기준이 있으면 안쪽 에이전트에게 무엇이 빠졌는지 알려 주거나, 라운드를 `partial` 또는 `failed`로 닫습니다. `achieved`로 닫힌 라운드만 그 교훈에 대해 장애물을 회피한 것으로 계산됩니다.

**제 교훈이 제 머신 밖으로 나가나요?**
이 저장소에 대한 풀 리퀘스트로만, 그리고 로그인한 GitHub 사용자에게 이 저장소의 푸시 권한이 있을 때만 나갑니다. 그렇지 않으면 승격된 교훈은 로컬 클론에 남습니다. 기본 브랜치에는 아무것도 푸시되지 않으며, 포크로 대체하는 경로도 없습니다. 교훈은 한 부류의 상황을 위해 쓰이며, 그것이 나온 하나의 작업만을 위해 쓰이지 않습니다. 사람 이름, 프로젝트 이름, 경로, id를 담지 않으며, 규칙이 그런 것으로 인식할 수 있는 내용은 교훈을 기록할 때 가려집니다.

**모든 것은 어디에 보관되나요?**
autopilot 자체의 상태는 기본적으로 `~/.local/state/autopilot` 아래에 있습니다. [설정](#설정)을 참고하세요. 저장소를 지정한 작업은 `~/.local/share/autopilot` 아래에 있는 공유 클론의 자기 worktree에서 작업합니다.

## 기여하기

```sh
python3 -m venv .venv && .venv/bin/pip install coverage
make check     # 커버리지 게이트가 있는 테스트, 그다음 스킬 lint. .venv가 있으면 그것을 사용
```

- **테스트**는 [tests/](tests)에 있으며 `unittest`로 실행합니다. 커버리지 게이트는 라인 및 브랜치 커버리지 100%입니다([.coveragerc](.coveragerc)).
- **풀 리퀘스트**는 [.github/pull_request_template.md](.github/pull_request_template.md)를 따릅니다. 문제, 증거, 검증, 일반성, 숫자로 나타낸 복리 레버리지, 그리고 변경을 만들어 낸 주체를 적습니다. CI가 설명을 템플릿과 대조해 확인합니다.
- **버전**은 릴리스 워크플로가 정하며, 풀 리퀘스트가 정하지 않습니다. 변경 사항은 변경 이력의 `[Unreleased]` 아래에 적고 버전은 그대로 두세요.

[CONTRIBUTING.md](CONTRIBUTING.md)에 저장소 구조, 교훈을 기여하는 방법, 메인테이너를 위한 안내 등 자세한 내용이 있습니다.

## 라이선스

autopilot은 [Apache License, Version 2.0](LICENSE)(`Apache-2.0`)에 따라 라이선스가 부여됩니다.

## 변경 이력

[skills/autopilot/CHANGELOG.md](skills/autopilot/CHANGELOG.md)에는 버전마다 섹션이 하나씩, 최신순으로 있습니다. 릴리스 목록은 [github.com/johnsonlee/autopilot/releases](https://github.com/johnsonlee/autopilot/releases)에 있습니다.
