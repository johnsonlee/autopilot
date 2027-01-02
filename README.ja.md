# <img src=".github/autopilot.svg" width="36" height="36" align="absmiddle" alt=""> autopilot

[English](README.md) · [简体中文](README.zh.md) · 日本語 · [한국어](README.ko.md)

[![CI](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml/badge.svg)](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/johnsonlee/autopilot)](https://github.com/johnsonlee/autopilot/releases/latest)
[![License](https://img.shields.io/github/license/johnsonlee/autopilot)](LICENSE)

**Turn user intent into deliverable outcomes without a human in the loop**

ユーザーの意図を、人手を介さずに、納品できる成果へ

autopilot は汎用のツールです。分野を問わず、意図を 1 行で伝えれば、その意図を autopilot 自身が検証した成果になるまで運びます。なかでも、多くのバージョンにわたって反復する、繰り返しの多い長期タスクのために設計されています。

autopilot は障害とそのために費やした時間を記録します。繰り返す作業については、supervisor がテスト済みのスクリプトや指針をプレイブックに保存し、後のタスクで再利用できます。どの障害が再発し、どの障害を回避できたかはレポートで確認できます。

autopilot は、ターミナルのエージェント CLI から起動します。[クイックスタート](#クイックスタート)で最初の結果までを案内し、そのあと[仕組み](#仕組み)と[進化の仕組み](#進化の仕組み)でメカニズムを説明します。

## クイックスタート

以下には 2 種類の入力が出てきます。**shell** と書かれたブロックはターミナルに入力します。**エージェントセッション**と書かれたブロックは、エージェント CLI の中で、そのプロンプトに入力します。

### 1. 必要なものを確認する

- macOS または Linux のターミナル（CI は macOS と Ubuntu でテストを実行しています）。
- **インストール済みで、サインイン済みのエージェント CLI**。autopilot には、監督下のセッションで記録した Claude Code（`claude`）、Codex（`codex`）、Devin for Terminal（`devin`）の起動レシピが同梱されています。それぞれをどこまで実行したか、またそれ以外の CLI については、[対応 CLI](#対応-cli) を参照してください。先へ進む前に一度起動し、メッセージに応答することを確かめてください。
- **Python 3.9 以降、tmux、git**。autopilot 自身の CLI は Python の標準ライブラリしか使いません。
- **npx**。Node.js と npm に付属しています。必要とするのは手順 2 のインストーラーだけです。

Shell: 何が入っているかを確認します。

```sh
python3 --version
tmux -V
git --version
npx --version
```

見つからないコマンドがあれば、それがインストールすべきものです。たとえば Homebrew を使っている macOS なら `brew install tmux` です。

### 2. スキルをインストールする

Shell:

```sh
npx skills add johnsonlee/autopilot --skill autopilot -g -a claude-code
npx skills list -g
```

autopilot はスキルです。スキルとは、エージェント CLI が読み込む、指示と CLI を収めたフォルダーです。1 つ目のコマンドは、エージェント CLI がスキルを探す場所に autopilot を置きます。`-g` はユーザーアカウント単位でインストールする指定で、どのディレクトリでエージェント CLI を起動しても使えるようになります。`-a claude-code` は Claude Code 向けにインストールする指定です（お使いのエージェント CLI の名前に置き換えてください）。2 つ目のコマンドは、ユーザーアカウントにインストールされているものを一覧表示します。一覧に `autopilot` があれば先へ進みます。

`-g` を付けないと、インストーラーはカレントディレクトリのプロジェクトにスキルを置き、同じディレクトリで起動したエージェント CLI だけがそれを使えます。この形式は `npx skills list` で確認します。`-a` も `-g` も付けない場合は、どのエージェント CLI に、どのスコープで入れるかを尋ねられます。`npx skills --help` ですべてのオプションを確認できます。インストール済みのスキルは、後から `npx skills update autopilot` で更新します。

`--skill autopilot` は、このスキルだけをインストールする指定です。このリポジトリには `report` もあります。レポートの作成、書き直し、レビューのための独立したスキルで、autopilot のものは何も必要としません。`npx skills add johnsonlee/autopilot --skill report -g -a claude-code` でインストールし、エージェント CLI にレポートの作成またはレビューを頼んでください。エージェント CLI は書き始める前に [skills/report/SKILL.md](skills/report/SKILL.md) を読みます。

### 3. 最初のタスクを実行する

> **最初の実行の前に**: 既定では、作業を行うエージェントは権限確認のプロンプトを省略して動作するため、そのターミナルであなたのユーザーアカウントにできることは何でもできます。詳細と、より保守的な代替手段は[セキュリティ](#セキュリティ)にあります。

Shell: エージェント CLI を起動します（ここでは Claude Code。すでに開いていたセッションは、新しいスキルを認識させるために再起動が必要な場合があります）。

```sh
claude
```

エージェントセッション: 1 つのメッセージとして入力します。

```
/autopilot create the folder ~/autopilot-demo and write glossary.md in it: 20 terms a first-time sailor should know, in alphabetical order, each defined in one sentence of at most 25 words
```

このタスクには、あなたのファイルもリポジトリもデータも要りません。自分でフォルダーを作り、そこにファイルを 1 つ書き込みます。`/autopilot` は、Claude Code がインストール済みのスキルを呼び出すときの書き方です。ほかの CLI では、その CLI のやり方でスキルを呼び出してください。このドキュメントのリクエストは、掲載している出力と対応するよう英語のままにしてあります。ご自身のリクエストは、お好きな言語で書いてかまいません。

### 4. 実行を見守って結果を確認する

リクエストを入力したセッションがタスクを準備してディスパッチします。その後は共有 supervisor が引き継ぎます。

1. マシンを点検し（`autopilot doctor`）、足りないものがあれば知らせます。お使いの CLI が、supervisor 自身の `autopilot` コマンドの承認を求めてくることがあります。supervisor は、そのプロンプトを出なくする許可ルールを 1 つ提案します（[詳細](skills/autopilot/references/agent-clis.md#running-the-cli-without-approvals)）。
2. リクエストを、測定可能な受け入れ基準を持つゴールに変え、作業を行うエージェントに渡すプロンプトを決まったテンプレートから組み立てます。テンプレートは、ゴールに続けて、内容のあるセクションを Policy、Tips、Acceptance criteria の順に並べたものです。測定可能にできない基準があれば、開始する前にあなたに尋ねます。上のリクエストの場合、Claude Code に送信されるメッセージは次のようになります。このブロックは抜粋した例示です。実際の実行を記録したものでも、常設のポリシーの全文でもありません。`[...]` は省略した箇所を示します。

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

   これは実際に送信されるメッセージです。supervisor が自分で `/goal` を入力し、そのあとに組み立てたテキスト（ゴールと、内容のあるセクション）を貼り付けます。ほかの CLI では、その起動レシピが指定するゴールの入力方法を使います（[仕組みの詳細](skills/autopilot/references/agent-clis.md#what-the-mechanisms-need-from-you)）。

   この例は、README のどの言語版でも同一になるよう、英語のまま掲載しています。各部分は順に、ゴール（あなたのリクエスト）、Policy（作業を行うエージェントが守るルール）、Tips（過去の実行から得られた、このタスクに該当する教訓）、Acceptance criteria（受け入れ基準）です。ここでの受け入れ基準は、フォルダーとファイルがリクエストで指定したパスにあること、用語が重複なくちょうど 20 個あること、どの用語も初めてセーリングをする人が知っておくべきものであること、アルファベット順に並んでいること、各定義がちょうど 1 文であること、25 語を超える定義がないこと、です。あなたは意図を述べるだけです。受け入れ基準を自分で書く必要はありません。リクエストに基準が書かれていなければ、supervisor があなたの意図から測定可能な基準を導き出し、導き出せないときは開始する前にあなたに尋ねます。`autopilot prompt` は、ゴール、ポリシー、ヒント、基準を 1 つにまとめるだけで、それらを考え出すわけではありません。あなたがそれを実行したり、何かの項目を埋めたりすることもありません。ここに示した Tips の 1 件は、このタスクに該当したプレイブックのガイダンスの一例です。該当するものがなければ、プロンプトに Tips のセクションはありません。そのあと supervisor は、各基準を自分のコマンドで自ら確認します。

3. 専用の tmux セッションで 2 つ目のエージェントを起動し、ゴールを渡します。セッション名は `autopilot-` で始まります。Shell: 別のターミナルでセッションを一覧表示します。

   ```sh
   tmux ls
   ```

   そのエージェントの作業を見たり、そこに入力したりするには、`tmux attach -t SESSION-NAME` を実行します。`SESSION-NAME` は一覧に出た名前に置き換えてください。`Ctrl-b d` でデタッチできます。

4. 共有 supervisor がワーカーのイベントに対応します。介入の記録と進捗はタスクのレポートで確認できます。
5. すべての基準を自分のコマンドで確認し、タスクを閉じます。レポートはタスクの作成時から存在し、実行中は常に最新に保たれるので、いつでも開けます。必要なときにレポートを生成するコマンド `autopilot report` は、`report:` で始まる行にファイルのパスを出力します。

supervisor がタスクを達成と報告し、成果物とレポートがそこにあれば、うまくいっています。Shell: 成果物を読み、このマシン上のタスクを一覧表示します。

```sh
cat ~/autopilot-demo/glossary.md
ls ~/.local/state/autopilot/supervisor
```

レポートはタスクごとに 1 つの HTML ファイルで、既定では `~/.local/state/autopilot/supervisor/TASK-ID/reports/index.html` にあります。`TASK-ID` はあなたのタスクの ID を表す記号です。そのまま入力しないでください。ID またはパス全体は、supervisor の報告か、2 つ目のコマンドが出力する一覧から取ります（そこにある `playbook`、`retro`、`archive` 以外のフォルダーは、どれもタスク ID が名前になっています）。これらは既定のパスです。XDG の変数を自分で設定している場合は、supervisor が報告するパスを使ってください（`autopilot doctor` が 4 つのルートを表示します）。このファイルをブラウザーで開きます。macOS では `open` に続けてパスを、Linux では `xdg-open` を使います。

うまくいかなかった場合は[ヘルプ](#ヘルプ)を参照してください。

## 使用例

リクエストは 1 行です。`/autopilot`、作業を行うエージェントについての任意の指定、そしてあなた自身の言葉で書いたタスク、の順に並べます。

```
/autopilot [--agent <cli>] [--model <model>] [--effort <level>] <task>
```

特に指定しなければ、作業を行うエージェントは、このマシンにインストールされている別のエージェント CLI で動きます。ちょうど 1 つならそれを使い、複数あればどれにするかを尋ねます。1 つもなければ、いまのセッションと同じ CLI とモデルを使います。effort は `medium` です。

以下は、さまざまな分野でのリクエストの形を示したものです。どれも、手元に用意しておく必要があるファイルやリポジトリを指定しています。

```
/autopilot translate each chapter in book/en/ into Japanese under book/ja/, keeping every heading, figure and link
/autopilot reconcile exports/2026-11.csv against ledger.csv and list every unmatched row in reports/2026-11.md
/autopilot migrate each service in services/ to the new logging API, one pull request per service
/autopilot --agent codex --effort high make the test suite pass on Python 3.13
```

### 文書のバッチ処理

繰り返しの多い作業は、たいていバッチの形でやって来ます。項目がたくさんあり、どれにも同じ処理をする、という形です。この例では、会議メモの入ったフォルダーを、会議ごとのアクションリストに変えます。例はこれだけで完結していて、入力は下のコマンドが作ります。

**入力**は、1 つのフォルダーにあるすべての `.txt` ファイルで、1 ファイルが 1 文書です。ご自身のメモを使っても、小さなメモを 4 つ作ってもかまいません。4 つ目は、失敗がどう扱われるかを見られるよう、わざと空にしてあります。フォルダー `~/autopilot-batch` は、まだ存在していてはいけません。そうであって初めて、バッチは、ここに示した内容を持つちょうど 4 つのファイルになります。下のブロックは連結された 1 つのコマンドで、丸ごと貼り付けます。フォルダーがすでにある場合、最初のステップが "File exists" で失敗し、何も書き込まれず、何も変更されません。そのときは別の名前を、ここでもリクエストでも使ってください。Shell:

```sh
mkdir ~/autopilot-batch &&
mkdir ~/autopilot-batch/in &&
cd ~/autopilot-batch/in &&
printf 'Venue call, 3 March. Ana sends the signed venue contract by 7 March. Ben asks the venue for a second projector. The room holds 80 people.\n' > 01-venue.txt &&
printf 'Catering call, 4 March. The budget is 1200 euros. Chen collects dietary needs from attendees by 10 March. The coffee supplier is the same as last year.\n' > 02-catering.txt &&
printf 'Speaker call, 5 March. Dana confirms the three speakers by 12 March. Ana drafts the schedule. Slides are due one week before the event.\n' > 03-speakers.txt &&
touch 04-empty.txt
```

**リクエスト**。エージェントセッション: 1 つのメッセージとして貼り付けます。

```
/autopilot Process every .txt file in ~/autopilot-batch/in/ in alphabetical order of file name, one file at a time.
Before the first file, write ~/autopilot-batch/out/status.md with one row per input file, each in the state remaining. That list is the inventory of the batch; it does not change afterwards.
For each file NAME.txt, write ~/autopilot-batch/out/NAME.md with two parts: a one-sentence summary of the meeting, then a list of its action items, each with its owner and its due date.
A file has succeeded when its output exists and has both parts, every action item in the source notes is in the list exactly once, the list holds no item that is not in the notes, and each owner and each due date is as the notes state it, with "none stated" written where the notes name no owner or no date.
If a file cannot be processed, an empty or unreadable one for example, do not stop and do not retry it: write no output for it, record it as failed with the reason, and go on to the next file.
After each file, update its row in status.md to succeeded or failed, with the reason for a failure.
The batch is complete when no file remains: every file in the inventory was attempted exactly once and is either succeeded or failed. End status.md with one summary line giving how many files succeeded, failed and remain; the three numbers must add up to the number of files in the inventory.
```

リクエストの各行が決めていること:

| 問い | リクエストでの答え |
|---|---|
| どの項目を？ | `~/autopilot-batch/in/` にあるすべての `.txt` ファイル。開始時に一度だけインベントリとして列挙します。サンプル入力では、識別できる 4 項目です。 |
| どの順序で？ | ファイル名のアルファベット順に、1 つずつ。 |
| それぞれから何を作る？ | `~/autopilot-batch/out/` の下に、同じ名前の Markdown ファイルを 1 つ。要約とアクションアイテムです。 |
| それぞれをどう確認する？ | 双方向で確認します。元のメモにあるアクションアイテムはすべて出力にちょうど 1 回ずつあり、元にないものは出力に 1 つもありません。担当者と期日は記載どおりで、欠けている場合は "none stated" と記します。 |
| 1 つが失敗したら？ | そのファイルの出力は作らず、理由を添えて `failed` と書いた行を残し、再試行はせず、次のファイルを処理します。 |
| どう終わる？ | 残っているファイルがない状態、つまりどのファイルもちょうど 1 回ずつ試みられた状態です。ステータスファイルには項目ごとに 1 行と、成功・失敗・残りの件数があり、その合計はインベントリの件数に一致します。 |

**受け入れチェックリスト**。supervisor はこのリクエストから受け入れ基準を導き出し、その 1 つ 1 つを自ら検証します。4 つのサンプルファイルの場合、基準は次のチェックリストになります。これはリクエストから導いたものであり、実際の実行を記録したものではありません。

- [ ] `~/autopilot-batch/out/status.md` のインベントリは 4 つの入力ファイルで、1 ファイルにつき 1 行ある。どのファイル名が載っているか、そして各ファイルにちょうど 1 行あることは、一覧が書かれたあとは変わらない。更新されるのは、各行の状態と理由である。
- [ ] インベントリのどのファイルもちょうど 1 回ずつ試みられ、ファイル名のアルファベット順に処理された。最後の集計はどちらの証明にもならない。supervisor はこの 2 点を、実行が残した記録と照らし合わせて確認する。たとえば、作業を行うエージェントのジャーナルや、ステータスファイルの行が変わっていった順序である。
- [ ] どの行も最後は `succeeded` か `failed` になっていて、ディスク上の実態と一致する。成功の行には出力があり、失敗の行には理由があって出力はない。
- [ ] メモのある 3 つのファイルには、それぞれ同じ名前の出力が `~/autopilot-batch/out/` の下にある。内容は 1 文の要約と、それに続くアクションアイテムのリストである。
- [ ] どの出力でも、元のメモにあるアクションアイテムはすべてちょうど 1 回ずつ現れ、作り出されたものは 1 つもない。
- [ ] 担当者と期日はどれもメモの記載どおりで、欠けているものは "none stated" と記されている。
- [ ] 空のファイル `~/autopilot-batch/in/04-empty.txt` は理由付きで `failed` になっていて、出力はない。つまり `~/autopilot-batch/out/04-empty.md` は存在しない。
- [ ] 集計行は成功 3、失敗 1、残り 0 で、3 つの数の合計はインベントリの 4 ファイルに一致する。

**リクエストが求める結果**。次の 2 つのブロックは、4 つのサンプルファイルを使って、リクエスト自体のルールを例示したものです。実際の実行を記録したものではなく、実際の出力の言い回しは異なります。リクエストを満たすステータスファイル:

```
| File            | State     | Reason            |
|-----------------|-----------|-------------------|
| 01-venue.txt    | succeeded |                   |
| 02-catering.txt | succeeded |                   |
| 03-speakers.txt | succeeded |                   |
| 04-empty.txt    | failed    | the file is empty |

4 files: 3 succeeded, 1 failed, 0 remaining
```

そして、3 つ目のファイルに対する正しい出力です。そのメモにはアクションアイテムが 3 つあります。担当者と期日があるもの、期日がないもの、担当者がいないものです。3 つすべてが 1 回ずつあり、それ以外は何もありません。

```
Summary: the speaker call of 5 March settled who confirms the speakers, who drafts the schedule and when slides are due.

Action items:
- Confirm the three speakers. Owner: Dana. Due: 12 March.
- Draft the schedule. Owner: Ana. Due: none stated.
- Deliver the slides. Owner: none stated. Due: one week before the event.
```

Shell: 実際のファイルを読みます。

```sh
cat ~/autopilot-batch/out/status.md
cat ~/autopilot-batch/out/03-speakers.md
```

**どこまでがあなたの指示で、どこからが autopilot か**。インベントリ、順序、失敗したファイルの扱い、ステータスファイル、最後の集計は、あなたがリクエストの中で与える指示です。autopilot にはバッチ用のオプションも、自動リトライも、再開コマンドもありません。CLI のヘルプ（`-h`）にも、そうしたものは載っていません。autopilot が加えるのは、どのタスクに対しても行うことです。supervisor はそれらの指示を受け入れ基準に変え、作業を行うエージェントの言葉をうのみにせず自分のコマンドで確認し、基準が満たされるまでそのエージェントに作業を続けさせます。

途中で終わった実行は、`remaining` の状態の行を残します。続きを行うのは、あなたが書く新しいリクエストです。そこでは、最初のリクエストが決めたことを伝える必要があります。`~/autopilot-batch/out/status.md` のインベントリはそのままにすること、すでに成功または失敗したファイルの行と出力は残すこと、まだ残っているファイルだけを処理すること、そして最後の集計はやはりインベントリ全体に対して取ること、です。

## 得られるもの

実行中に本来は人がすることと、それを代わりに行うもの:

| 人がするはずのこと | 代わりに行うもの |
|---|---|
| 「完了」の意味を決める | 作業が始まる前に、リクエストは定量的な受け入れ基準を持つゴールになります。 |
| プロンプトに答え、停滞に気づき、方向を正す | 監督するエージェントが、作業を行うエージェントのターミナルを見守ります。ブロックしているプロンプトや、テキストが出なくなった画面によって起こされ、ダイアログに答え、作業が止まっているときや間違った方向へ進んでいるときには具体的なガイダンスを送ります。 |
| 作業を確認する | supervisor が各基準を自分のコマンドで検証します。作業を行うエージェントの「完了」は証拠として受け取りません。 |
| 成果物を最後まで見届ける | supervisor は、すべての基準が満たされるまで見守り続けます。たとえばプルリクエストは、マージされるまで見守り、ベースに追従し、コンフリクトも未解決のレビューコメントもなく、すべてのチェックがグリーンの状態に保ちます。 |
| 何が起きたかを説明できるようにする | すべての操作と観察はハッシュチェーンの台帳に記録され、各タスクには最初のコマンドからレポートがあり、実行中は最新に保たれます。 |

タスクが終わったときにディスクに残るもの:

- **成果物**。リクエストで指定した場所にあります。
- **進化レポート**。タスクごとに 1 つの自己完結した HTML ファイルで、自動・ライト・ダークのテーマがあります。常に英語に加えて、あなたのロケールの言語で出力されます。外部からは何も読み込まず、唯一のインラインスクリプトは選んだ言語とテーマを記憶するだけです。セクションは、エグゼクティブサマリー、障害（複数ラウンドのタスクでは障害 × ラウンドのマトリクス）、共通の原因と一時的な原因、レバレッジ順に並べた複利プラン、実現した複利、そしてラウンドごとの時間、障害バーンダウン、証拠チェーンを収めた付録です。詳しくは [references/report.md](skills/autopilot/references/report.md) を参照してください。
- **証拠チェーン**。supervisor が行ったすべてのことが、マスク済みの証拠ファイルとともに、ハッシュチェーンの台帳に残ります。`autopilot ledger` がそれを検証します。チェーンはエントリの編集、並べ替え、削除を検出し、ヘッドレコードは末尾の切り詰めを検出します。どのレポートにもチェーン末尾のハッシュが出力されます。それを別の場所に保管しておけば、後から `autopilot ledger <task> --expect <hash>` で、チェーンがいまもそれを含んでいることを証明できます。
- **タスク横断レポート**。直近 10 件の完了タスクを対象とする 1 つの自己完結した HTML ファイルで、既定では `~/.local/state/autopilot/supervisor/retro/all/index.html` にあり、これまでに示した状態ごとに日付付きのスナップショットがその隣に残ります。タスクを閉じるたびに更新されます。機械的に算出した事実（結果、障害 × タスクのマトリクス、記録されたコスト、繰り返し・再発した障害、未解決のアクション）を supervisor 自身の総合分析とは分けて記し、読み取れなかったものはゼロではなく不明として示します。詳しくは [references/report.md](skills/autopilot/references/report.md#the-cross-task-report) を参照してください。
- **アーカイブ**。すべてのウィンドウから外れた完了タスクの元の記録は、`~/.local/state/autopilot/supervisor/archive/`（既定のパス）の下に圧縮して保管され、すべてのファイルをハッシュで検証したあとにだけ元のファイルが削除されます。アーカイブ済みのタスクでも `autopilot ledger` と `autopilot report` はそのまま使え、`autopilot retro restore <task>` で記録を書き戻せます。
- **教訓**。以後の実行のためのものです。[進化の仕組み](#進化の仕組み)を参照してください。

実行に立ち会う人はいません。次の判断は、あなたのもとに残ります。

- **意図**。あなたが述べます。測定可能にできない受け入れ基準があれば、supervisor は開始する前にあなたに尋ねます。
- **シークレットとログイン**。supervisor がシークレットを読むことはありません。キーチェーンの項目、環境変数、またはファイルからセッションに入力するか、あなたにセッションへアタッチして自分でログインを済ませるよう頼みます。
- **タスクの範囲を超える信頼**。CLI の「このフォルダーを信頼しますか」というダイアログに「はい」と答えるのは、そのフォルダーがあなたのものであるか、あなたが指定したものである場合だけです。タスクのポリシーを超えるプロンプトは、あなたに判断を仰ぎます。
- **マージ、強制プッシュ、削除**。ゴールで別の指定をしない限り、あなたが行います。それまでの間、プルリクエストは、リポジトリのルールやあなたがマージできる状態に保たれます。

## 仕組み

話しかけているエージェントがタスクを準備し、専用の tmux セッションで**内側のエージェント**を起動します。内側のエージェントはゴールに沿って作業します。ディスパッチ後は共有の**外側の supervisor** が監督と検証を引き継ぎます。

```mermaid
flowchart LR
    you(["あなた"])
    outer["外側のエージェント<br/>監督と検証"]
    inner["内側のエージェント<br/>tmux で作業を行う"]
    playbook[("プレイブック<br/>教訓")]

    you -- "/autopilot TASK" --> outer
    outer -- "ゴール、ガイダンス、<br/>ダイアログへの回答" --> inner
    inner -- "画面とジャーナル" --> outer
    outer -- "進捗、そしてレポート" --> you
    outer -- "再利用できる対処法" --> playbook
    playbook -- "選んだ教訓" --> outer
```

外側のエージェントは、これらすべてを `autopilot` CLI を通じて、6 つのステップで行います。

1. **プリフライト**。`autopilot doctor` がツール、`gh` のサインイン、MCP サーバーを確認します。`autopilot playbook list` が、教訓とその CLI の起動レシピを supervisor に渡します。
2. **定義**。`autopilot task new` がタスクを作成します。リポジトリを指定したタスクには、共有クローンから専用の worktree が用意されます。
3. **起動**。`autopilot prompt` がゴールを組み立てます。あなたのゴールに続いて Policy、Tips、Acceptance criteria が並び、今回のラウンド用に選んだ教訓が組み込まれます。`autopilot launch` は、`autopilot resources` でマシンが飽和していないことを確かめたうえで、tmux の中で内側の CLI を起動します。そして `autopilot dispatch` がゴールを渡し、ラウンドが始まります。
4. **監督**。最初の起動時に共有 supervisor が立ち上がります。ディスパッチ後、各タスクのイベントを共有受信箱で処理します。ワーカーを直接確認するには `autopilot watch` を使います。これは内側のエージェントが注意を必要とするまでブロックします。ブロックしているプロンプトが出たとき、またはしばらく新しい言葉が出ない画面になったときです（タイマーやスピナーは進捗に数えません）。supervisor は画面を読んで行動します。ダイアログには `autopilot choose`、ガイダンスには `autopilot send`、シークレットが必要なときは `autopilot secret` を使います。
5. **検証とレポート**。supervisor は各基準を確認し、`autopilot round` で結果を記録し、`autopilot stop` でタスクを閉じます。レポートは、タスクの作成から終了まで、タスクの記録を変えるコマンドのたびに生成し直されます。`autopilot report` は必要なときに生成します。タスクを閉じると、タスク横断レポートも更新され、そのウィンドウから外れたタスクの元の記録がアーカイブされます。
6. **複利**。障害とその対処法は、起きたその場で記録されます。それらがその後どうなるかは、次のセクションで説明します。

これらのコマンドをあなたが入力することはありません。入力するのは外側のエージェントです。その手順は [skills/autopilot/SKILL.md](skills/autopilot/SKILL.md) にあり、セッションをどう読み取るかは [references/session.md](skills/autopilot/references/session.md) に、いつ介入すると判断するかは [references/supervision.md](skills/autopilot/references/supervision.md) にあります。

## 進化の仕組み

[タスク評価](skills/autopilot/references/evaluation.md)には、目標、受け入れ基準、失敗の条件、成果物の品質、所要時間、実測コストが残ります。
`autopilot eval search` で過去の根拠を検索し、`--golden` を付けるとレビュー済みの事例を取得できます。
`autopilot eval record` で実測の使用量や使ったツールを補足します。繰り返す作業には作成時に `--cohort FAMILY DIFFICULTY RUBRIC` で種類、難易度、評価基準を指定します。
`autopilot eval compare` は同種のタスクを直近とその前の期間に分け、初回検査の合格率、所要時間・米ドル費用・トークン数の中央値と標本数を示します。

ツールを作る前にプレイブックを検索します。`autopilot playbook search gh json` は、デフォルトでは現在有効なスクリプトをキーワードで検索します。この例では、GitHub CLI の出力からフィールドを取り出す組み込みツールが見つかります。`--kind tip` を付けるとヒントを検索できます。検索は読み取り専用で、教訓の適用や障害の回避には数えません。

1. **障害を記録する**。`autopilot obstacle` で遅延時間と再発の可能性を記録します。一度限りの出来事はタスクの記録にとどめ、教訓は作りません。
2. **再利用できる対処法を残す**。繰り返せる操作には、まず Python スクリプトとテストを用意します。`autopilot lesson add <key> --title ... --body ... --script tool.py --test test_tool.py` で登録すると、スクリプトとして自動認識されます。判断の指針には `tip`、守るべき制約には `policy` を使います。
3. **ラウンドごとに指針を選ぶ**。`autopilot prompt` は、条件に合うポリシー、組み込みのヒント、特定の CLI やタグ向けのヒントを含めます。スクリプトの一覧は自動表示されないので、必要なときに検索します。CLI やタグの指定がないローカルのヒント候補も必要に応じて選びます。supervisor は `--lesson <key>` で今回のプロンプトに項目を追加できます。追加したスクリプトが自動で実行されることはありません。
4. **証拠を確認する**。画面上で `--applies` は適用場面を、`--detect` は障害を検出します。回避として数えられるのは、結果が `achieved` のラウンドに限ります。スクリプトの場合は、実際に実行されて障害の回避に役立ったことも確認します。
5. **検証する**。現在のリビジョンが少なくとも 2 つの異なるタスクで障害の回避に役立ち、最初の回避以降に再発がないことが条件です。
6. **書き戻す**。`autopilot playbook promote` は、検証済みの教訓を専用のブランチ上でスキルの[プレイブック](skills/autopilot/playbook/INDEX.md)に書き込み、このリポジトリへのプッシュ権限があればプルリクエストを開きます。マージされると、次のバージョン付きリリースに含まれ、[変更履歴](skills/autopilot/CHANGELOG.md)に記録されます。プッシュ権限がない場合はローカルにとどまりますが、自分のタスクで引き続き利用できます。

その様子はレポートで確認できます。1 つのタスクは、章ごと、チケットごと、バージョンごとといった形で、多くのラウンドを実行できます。レポートは障害を障害 × ラウンドのマトリクスとして示し、各ラウンドにかかった時間と障害バーンダウンも示すので、後のラウンドが前のラウンドよりうまく進んだかどうかがわかります。

何をヒットとし、何を回避とするかを含む、ルールの全文は [references/compounding.md](skills/autopilot/references/compounding.md) にあります。

## 対応 CLI

autopilot には CLI ごとのアダプターがありません。supervisor は CLI の `--help` から起動方法を導き出し、タスクを最後までやり遂げたコマンドは、起動レシピとしてプレイブックに残されます。プレイブックには次のレシピが同梱されています。

| CLI | レシピ | どこまで実行したか |
|---|---|---|
| Claude Code（`claude`） | [launch-claude](skills/autopilot/playbook/entries/launch-claude.md) | タスクを最後までやり遂げた |
| Codex（`codex`） | [launch-codex](skills/autopilot/playbook/entries/launch-codex.md) | 準備完了のプロンプトと goal の受け渡しまで |
| Devin for Terminal（`devin`） | [launch-devin](skills/autopilot/playbook/entries/launch-devin.md) | 使い捨ての home でスモークタスク 1 件とレビューのチェックポイント 1 巡を実施。リポジトリを伴うタスクでは Devin セッションが PR をレビュー可能にし、マージ後のリリースを監督者が検証。 |

Devin のレシピは、まず CLI のヘルプとドキュメントから導き出し、その後、実際のセッションで修正したものです。記述の一つひとつに出どころを明記しており、どのセッションでも確認できていない事柄は、未検証と記したままにしています。

それ以外の CLI は `--agent` で指定します。supervisor は [references/agent-clis.md](skills/autopilot/references/agent-clis.md) に書かれた方法で起動コマンドを導き出します。これらの仕組みは tmux の画面を読み、キーを入力するものなので、特定の CLI に縛られる部分はありません。goal コマンドを持たない CLI には、プロンプトを通常のメッセージとして渡します。

## 設定

**要件**。`autopilot doctor --agent <cli>` がすべてを確認します。`--fix` を付けると、足りない tmux を Homebrew でインストールします。

- Python 3.9 以降。CLI は標準ライブラリしか使いません。
- tmux と git。
- ターミナルで動作するエージェント CLI。
- `gh`（任意）。プルリクエストのゲート（`autopilot pr status`）と、教訓のコントリビュートに使います。

**リクエストのオプション**。`--agent <cli>`、`--model <model>`、`--effort <level>` で、内側のエージェントの CLI、モデル、effort を選びます。既定では、CLI は起動レシピのある、インストール済みの唯一の別のエージェント CLI です。複数あれば選ぶよう尋ね、1 つもなければいまのセッションの CLI とモデルになります。effort の既定値は `medium` です。

**保存場所**。autopilot は XDG Base Directory のレイアウトに従います。autopilot が行ったことの記録は状態、タスクが作業するコードはデータ、あなたが追加する辞書は設定、取得し直せるものはキャッシュです。`XDG_STATE_HOME`、`XDG_DATA_HOME`、`XDG_CONFIG_HOME`、`XDG_CACHE_HOME` は、絶対パスを設定するとそれぞれ 1 つのルートを移し、`autopilot doctor` が 4 つすべてを表示します。バージョンに同梱されるもの（CLI、プレイブック、レポートのテンプレート、同梱の辞書）は、このどれにも当たりません。インストールされたスキル自身から読み込まれ、クローンがその代わりに使われることはありません。クローンは、教訓をコントリビュートするための作業場所です。

```
~/.local/state/autopilot/
  supervisor/<task-id>/               外側のエージェントの状態: task.json、ledger.jsonl、evidence/、prompts/
  supervisor/<task-id>/reports/index.html
  supervisor/retro/                   タスク横断レポート、日付付きスナップショット、そのインデックス
  supervisor/archive/                 完了タスクの圧縮した元の記録と、そのマニフェスト
  supervisor/playbook/                試行中の教訓の候補
  tasks/<task-id>/                    内側のエージェントのディレクトリ: JOURNAL.md、scripts/
~/.local/share/autopilot/             あなたのコード
  repositories/<owner>/<repository>/  タスクが作業するリポジトリの共有クローン。このリポジトリのものは教訓を貢献する場所でもあります（autopilot origin sync）
  worktrees/<task-id>/<repository>/   タスクごとの worktree
~/.config/autopilot/locales/          あなたが追加するレポート辞書
~/.cache/autopilot/                   共有キャッシュ
```

**ストレージの保守。** `autopilot --json maintenance --dry-run` で対象を確認し、
`autopilot --json maintenance` でクリーンアップを実行できます。監督エージェントは、セッションを
監視している間も、実行時期になるとバックグラウンドで処理を開始します。既定の保持期間は、管理対象の
キャッシュが 7 日、完了したタスクの作業ツリーが 30 日、未使用の共有クローンが 60 日、タスクの
生アーカイブが 180 日です。生データの期限切れ後も、同じ URL でレポートと過去の事実を参照できます。
元の HTML を保持すると容量が減らない場合は、簡潔な履歴レポートに置き換えます。どちらの形式でも
容量が減らない場合は、アーカイブを保持して理由を報告します。設定、削除条件、保護の仕組みについては[保守ポリシー](skills/autopilot/references/layout.md#storage-maintenance)を参照してください。

リポジトリを指定しないタスクは `~/.local/state/autopilot/tasks/<task-id>/` で実行されます（いずれも既定のパスです）。クイックスタートのリクエストが書き込み先のフォルダーを指定しているのは、そのためです。

**マシンの負荷**。`autopilot resources` は負荷、メモリ、ディスク、ネットワークを読み取り、`green`、`yellow`、`red` のいずれかのレベルを報告します。`autopilot launch` はまずそれを確認し、飽和したマシンでは内側のエージェントをもう 1 つ起動することを拒否します（supervisor は `--force` で上書きできます）。負荷が高いときは、停滞の検出が長めに待つようになり、実行中のエージェントには重い作業を直列で行うよう伝えられます。

**共有監督**。同じ状態ディレクトリで起動したタスクは、1 つの supervisor を共有します。初回の `autopilot serve` または `autopilot launch` で `--agent codex|claude|devin` を指定して supervisor を選べます。既定は Codex です。以降のセッションも同じ選択を使います。起動時にワーカーに渡す引数は `--` の後に置きます。`autopilot supervisor status` で tmux セッション、スレッド ID、担当タスク、watchdog のログを確認できます。直接依頼を受けた場合、supervisor が起動時のダイアログと最初のディスパッチを担当します。その後は独立した watchdog が、処理の必要なプロンプト、レビューチェックポイント、静止画面、ワーカーの終了を受信箱に登録します。supervisor のペインが終了するかセッションが消えると、watchdog は元の CLI セッションと保存済みのゴールを再開します。タスクの記録と未確認のイベントは再起動後も残ります。watchdog は supervisor が起動したアシスタントも復旧します。既定では supervisor に[全体を担当する補佐役](skills/autopilot/references/assistants.md)と[読み取り専用の振り返り担当](skills/autopilot/references/monitoring.md#dedicated-supervisor-review)が 1 人ずつ付きます。`autopilot supervisor deputy list` で補佐役を確認できます。補佐役を追加するほか、タスクの検証が済んだ時点で、稼働中の Codex ワーカーやアシスタントの会話を引き継いで補佐役に変更できます。`autopilot supervisor rsi stop` で振り返りを停止し、`autopilot supervisor rsi start` で再開します。ブラウザを閉じていても、コンソールは 15 秒ごとに watchdog を確認し、停止していれば再起動します。`autopilot supervisor pause` はワーカーを実行したまま監督を一時停止します。`autopilot supervisor resume` で監督を再開します。選択した supervisor CLI は PATH に含まれている必要があります。`autopilot supervisor track` で成果物の PR を登録すると、ワーカーが待機中でも GitHub を確認します。達成を記録するには URL を `--pr` で渡すか事前に登録します。GitHub でのマージ確認が必要です。

監督者が派遣前に[ローカル検証](skills/autopilot/references/acceptance-authority.md)を準備し、最終成果物で再実行します。 基準が不明な場合、両エージェントは普及した同種の成果物を比較し、対象範囲と反例を検討します。

**レポートの言語**。常に英語、加えてあなたのロケールの言語です。中国語、日本語、韓国語の辞書が同梱されており、ほかの言語も追加できます（[references/report.md](skills/autopilot/references/report.md)）。

**supervisor の承認プロンプト**。`autopilot` 実行ファイルに対する許可ルールを 1 つ加えれば出なくなります。このルールは、CLI が行うすべてのことを信頼するものです。[references/agent-clis.md](skills/autopilot/references/agent-clis.md#running-the-cli-without-approvals) を参照してください。

## セキュリティ

最初の実行の前に読んでください。

- **内側のエージェントは、既定で権限確認を省略して動作します**。コマンドを実行する前に立ち止まって尋ねることがないため、そのターミナルであなたのユーザーアカウントにできることは何でもできます。これは意図したものです。無人で動くエージェントが立ち止まって尋ねるなら、それは作業ではなく待機です。エージェントを封じ込めるのはサンドボックスではなく、それ以外の構成全体です。専用のタスクディレクトリと worktree、プロンプトに書かれたポリシー、そしてすべてを見守り記録する supervisor です。保守的な実行を求めれば、supervisor は代わりに CLI の自動レビューモードを使います。タスクが本番システムに触れる場合は、そうしてください。
- **あなた自身が設定した厳格な制限は、引き続き有効です**。権限確認を省略しても、CLI の設定にある制限は無効になりません。そうしたプロンプトは引き続き表示され、supervisor はタスクのポリシーが許すものにだけ答えます。
- **サブエージェントは、内側のエージェントでは既定でオフです**。あなたの求めに応じて、`autopilot task new` の `--allow-subagents` がそれを解除します。
- **資格情報と個人情報は、autopilot が保存するものからマスクされます**。対象は台帳、証拠のキャプチャ、レポートです。内側のエージェントに流れるものにはマスクは適用されず、プロンプトとガイダンスはそのまま届きます。不透明なシステム識別子（UUID、デバイス ID、アカウント ID、注文 ID）は個人情報として扱われず、マスクされることはありません。
- **supervisor がシークレットを読むことはありません**。`autopilot secret` が、キーチェーン（`--keychain`）、環境変数（`--env`）、またはファイル（`--file`）から内側のセッションにシークレットを入力します。ログに残るのは取得元の名前だけです。対話的なログインは、tmux セッションにアタッチして自分で行ってください。
- **マージ、強制プッシュ、削除は、あなたの判断のままです**。ゴールで別の指定をした場合は除きます。

詳細は [references/security.md](skills/autopilot/references/security.md) にあります。

## ヘルプ

`autopilot serve --open` でローカルのコンソール `http://127.0.0.1:8765/` を開きます。専用の tmux セッションで起動し、準備が整うと URL を表示します。再実行すると同じセッションを使用します。一時ポートには `--port 0` を使います。`autopilot --json serve` で URL とセッション名を確認できます。コンソールだけを停止するには、その名前を NAME に指定して `tmux kill-session -t =NAME` を実行します。`serve --foreground` でフォアグラウンド実行すると `Ctrl+C` で停止できます。

新しいタブでは **Briefing** が開きます。進捗に関する警告は該当するタスクの行に表示されます。行を展開すると判断の根拠と最終計測時刻を確認できます。[収集プロセスが停止中](skills/autopilot/references/monitoring.md#missing-samples)と表示されたら、`autopilot version` でバージョンを調べ、supervisor が `autopilot supervisor inbox` を定期実行しているか確認してください。0.21 以降では次の受信箱の読み取り時に旧版の watchdog を稼働させたまま計測を開始できます。ページを再読み込みしても計測は始まりません。

判断が必要な場合は **Needs you** が先頭に表示されます。**Reply** で対象の会話を開きます。タスクを展開すると、作業内容、障害とその原因、根拠を確認できます。

追跡中の PR の状態と、根拠をもとに合格と判定された検収項目の数を確認できます。クローズしていないすべてのタスクが 1 列に並び、実行中のものが先に表示されます。ワーカーが未起動または終了済みの場合も、該当の行で確認できます。各行には進捗、状態、見積もりがある場合は残り時間が表示されます。**Updated** は ToDo、障害、追跡中の PR のうち最後に更新された時刻、**Checked** は直近のヘルスチェックの計測時刻です。

**Briefing** で展開したタスクの行、タスクの **Details → Overview**、またはプロジェクトの共有会話で **Initial prompt** を選ぶと、ワーカーへの初回の指示を機密情報を伏せた状態で確認・コピーできます。Markdown を整形し、受け入れ要件を一覧で表示します。コードアイコンで原文を確認できます。コピーされるのは常に機密情報を伏せた原文です。ファイルで渡した場合は指示書の全文が表示されます。記録がない場合はその旨が表示されます。

**Supervisor** を開くとタスクを選ばずに個別に相談できます。質問や相談だけではタスクは作成されません。「ログインの不具合を直して」と頼めば作業を始め、「ログインの不具合についてタスクだけ作って」と頼めば着手せずにタスクを作成します。supervisor は作業に必要な情報が足りないときだけ質問し、タスクを作成したら ID と状態を返信します。

コンソールは、現在の supervisor セッションが[個別のメッセージに対応しているか](skills/autopilot/references/direct-conversation.md)を確認します。セッションが動作していないときは watchdog を確認します。未対応の場合や対応状況を確認できない場合は **Draft only** と表示されます。過去のメッセージの閲覧や下書きの保存はできますが、送信はできません。

サイドバーにはプロジェクトごとにタスクが並び、各タスクの下にワーカーとアシスタントが同じ階層で表示されます。プロジェクトやタスクを検索できます。サイドバーを折りたたんでいるときは検索アイコンを選びます。スマートフォンではナビゲーションを開いてメンバーを切り替えます。

プロジェクト名を選ぶと一覧が展開され、利用可能な最初のワーカーと supervisor の共有会話が開きます。名前の横の矢印では、会話を開かずに一覧を開閉できます。利用できるワーカーのチャネルがない場合は、プロジェクト名も矢印と同じ動作になります。タスク名を選ぶと、そのタスクについて supervisor と個別に話せます。

登録リポジトリのない単独スキルのタスクでは、現在の検収対象と作業用コピーのスキル名が一致すると、その名前でグループ化します。

アシスタントを選ぶと依頼元、直近の依頼内容と結果を確認できます。長文や機密情報は非表示です。supervisor による結果の受領確認と検収は別の手続きです。

ワーカーを選ぶと既読状態を変えずに supervisor との会話を読めます。**Join conversation** で下書きを開き、**Send to both** を選ぶとその投稿だけが自分の名前で両者に届きます。共有投稿を受け取るには、ワーカー側のメッセージサービスが対応している必要があります。

どのメッセージ入力欄でも Enter で送信し、Shift+Enter で改行できます。Command+Enter または Ctrl+Enter でも送信できます。

タスクの会話には返信と既読が表示されます。各ワーカーの受信箱は担当タスク専用です。日常の進捗は ToDo に記録されます。報告頻度の指定がなければ、supervisor は判断が必要なとき、新たな障害が発生したとき、重要な節目と完了時に通知します。

会話は日付が変わったときや時間が空いたときに区切られ、同じ話題や同種のイベントが続くとひとまとめに表示されます。長いメッセージは展開して全文を読めます。

同じラウンドの検収結果が 15 分未満の間隔で続くと、1 つの見出しにまとまります。各項目には判定とその根拠、不足点、または確認待ちの内容が表示されます。**Details** を開くと詳細を確認できます。

タスク名の横にある目盛り付きの進捗表示は、キャンセル済みの項目と継続監視を完了率の計算から除きます。**Acceptance** にはすべての検収基準が並び、未達や未検証の項目が先に表示されます。項目を開くと根拠や改善案を確認できます。

クローズしたタスクと終了したセッションは元のプロジェクトに残ります。**Show older tasks** でさらに古いタスクを読み込めます。停止中のタスクを削除するには、ごみ箱を選んで削除対象のパスを確認し、タスク ID を正確に入力します。両方の会話、ToDo、レポート、ワーカーのスクリプトを含むタスク内のファイルは完全に削除され、ID は再利用できません。

同じ確認で、一覧の作業ツリーも削除されます。**追跡中のファイルへの変更、未追跡ファイル、無視対象のファイルはすべてバックアップなしで完全に削除されます。** ローカルブランチのコミットは残ります。`FETCH_HEAD` だけが参照するコミットは共有クローンに保持されます。作業ツリーが使用中の場合や履歴の保持を確認できない場合は、[安全性の確認](skills/autopilot/references/layout.md#deleting-an-inactive-task)で削除が止まります。自動メンテナンスの対象は引き続きクリーンな作業ツリーだけです。

入力欄の外で `/` を押すと、プロジェクトやタスクを検索できます。初期設定はダークモードです。保存済みのテーマがあれば、その設定を優先します。小さな正方形を並べたリングには、キャンセル済みの手順と継続的な監視を除いた手順の完了率が表示されます。受け入れ基準の達成状況は別に表示されます。

デスクトップではサイドバー右上の区切り線に近いボタンでサイドバーを開閉できます。折りたたんでも Autopilot のロゴは表示されます。スマートフォンでは右上のメニューボタンで一覧を開きます。**Conversation** と **Report** で選択中のタスクの会話とサンドボックス内のレポートを切り替えます。区切り線はドラッグまたは矢印キー、Home、End で調整できます。レポートが変わらなければ、定期更新でもスクロール位置は維持されます。**Settings** で選んだテーマとレイアウトはブラウザーに保存されます。メッセージの接続が切れると会話に通知が表示されます。

サイドバーの **System resources** を開くと CPU、メモリ、ディスクの使用状況を確認できます。ループバックを除くアップロード（↑）とダウンロード（↓）の速度は 1 行に表示されます。リソース待ちのタスクは **Briefing** で確認できます。論理コア数を展開するとコアごとの使用率を確認できます。利用可能メモリは Linux では `MemAvailable`、macOS では空き・非アクティブ・投機的ページから推定します。CPU と通信速度の表示には 2 回の計測が必要です。

質問や問題は、リポジトリの [issues](https://github.com/johnsonlee/autopilot/issues) へお寄せください。まず検索し、見つからなければ、入力したリクエスト、お使いのエージェント CLI とそのバージョン、起きたことを添えて issue を作成してください。資格情報と個人データは含めないでください。

よくある質問:

**自分のエージェント CLI で使えますか？**
使えるように作られています。[対応 CLI](#対応-cli) を参照してください。レシピのない CLI では、最初のタスクがその `--help` からレシピを導き出します。

**内側のエージェントがしていることを見たり、割って入ったりできますか？**
できます。`tmux ls` でセッションが一覧に出ます。その名前は `autopilot-` で始まり、その名前を使って `tmux attach -t SESSION-NAME` を実行すると、ライブで表示され、入力もできます。

**ワーカーはアシスタントに協力を依頼できますか？**
共有 supervisor の下で開始したタスクには、既定で[読み取り専用のアシスタントが 2 名](skills/autopilot/references/assistants.md)付きます。ワーカーと supervisor が共有し、それぞれ最初の依頼時に起動します。各ワーカーは `assistant` ツールで自分のタスクの増員を申請でき、supervisor が承認を判断します。

**内側のエージェントはネイティブのサブエージェントを起動しますか？**
既定では起動しません。[セキュリティ](#セキュリティ)を参照してください。

**内側のエージェントが、終わっていないのに終わったと言ったらどうなりますか？**
supervisor がすべての基準を自分で確認します。満たされていない基準があれば、何が足りないかを内側のエージェントに伝えるか、ラウンドを `partial` または `failed` として閉じます。その教訓について障害の回避として数えられるのは、`achieved` として閉じたラウンドだけです。

**自分の教訓がマシンの外に出ることはありますか？**
このリポジトリへのプルリクエストとしてだけ、しかもサインイン中の GitHub ユーザーがこのリポジトリへのプッシュ権限を持っている場合に限られます。そうでなければ、昇格した教訓はローカルのクローンにとどまります。デフォルトブランチにプッシュされるものは何もなく、フォークへのフォールバックもありません。教訓はある種類の状況に向けて書かれ、それが生まれた一つのタスクのためだけに書かれることはありません。人名、プロジェクト名、パス、id は含めず、ルールがそれと認識できるものは教訓を記録するときにマスクされます。

**すべてはどこに保存されますか？**
autopilot 自身の状態は、既定では `~/.local/state/autopilot` の下にあります。[設定](#設定)を参照してください。リポジトリを指定したタスクは、`~/.local/share/autopilot` の下にある共有クローンの専用 worktree で作業します。

## コントリビュート

```sh
python3 -m venv .venv && .venv/bin/pip install coverage
make check     # カバレッジゲート付きのテスト、続いてスキルの lint。.venv があればそれを使います
```

- **テスト**は [tests/](tests) にあり、`unittest` で実行します。カバレッジゲートは、行カバレッジと分岐カバレッジの 100% です（[.coveragerc](.coveragerc)）。
- **プルリクエスト**は [.github/pull_request_template.md](.github/pull_request_template.md) に従います。問題、証拠、検証、汎用性、数値で示した複利のレバレッジ、そして変更を作ったものを書きます。CI が説明文をテンプレートと照合します。
- **バージョン**はリリースワークフローが設定し、プルリクエストが設定することはありません。変更内容は変更履歴の `[Unreleased]` の下に書き、バージョンには手を触れないでください。

詳細は [CONTRIBUTING.md](CONTRIBUTING.md) にあります。リポジトリの構成、教訓をコントリビュートする方法、メンテナー向けの注意も載っています。

## ライセンス

autopilot は [Apache License, Version 2.0](LICENSE)（`Apache-2.0`）のもとでライセンスされています。

## 変更履歴

[skills/autopilot/CHANGELOG.md](skills/autopilot/CHANGELOG.md) には、バージョンごとに 1 つのセクションが新しい順に並んでいます。リリースの一覧は [github.com/johnsonlee/autopilot/releases](https://github.com/johnsonlee/autopilot/releases) にあります。
