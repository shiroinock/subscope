# subscope

開発系サブスク(Claude・Codex・GitHub)のクオータを、どれだけ使えているかを測る CLI。

- どのプロジェクト・どのワークフローがクオータを食っているかを棚卸しする
- 逆に、窓ごとにどれだけ余らせたまま期限を迎えたかを見る

## 何を読むか

| 出どころ | 読むもの | 分かること |
| --- | --- | --- |
| Claude Code(手元) | `~/.claude/projects/**/*.jsonl`(`CLAUDE_CONFIG_DIR` に従う) | リクエストごとのトークン、作業ディレクトリ、モデル、サブエージェントか、制限で断られた回数 |
| Claude Code(`/usage`) | `claude -p "/usage" --no-session-persistence` の出力 | 5 時間・7 日(モデル別を含む)の窓の消費率とリセット時刻 |
| Claude Code Action | artifact `claude-usage-*`(shiroinock/workflows の Claude のジョブが OpenTelemetry の出力を残す) | リポジトリ・ワークフローごとのトークンと費用の目安 |
| Codex | `~/.codex/sessions/**/*.jsonl`(`CODEX_HOME` に従う) | リクエストごとのトークンと、primary・secondary の窓の消費率 |
| GitHub | 課金 API `/users/{user}/settings/billing/usage`(`gh` 経由) | Actions の分・保存容量などの明細と金額 |

集めたものは SQLite(`$XDG_DATA_HOME/subscope/subscope.db`、既定は `~/.local/share/subscope/subscope.db`)に貯める。ログは消えたり書き換わったりするので、こまめに `collect` しておくと長い期間を見られる。

## 使い方

```bash
nix run github:shiroinock/subscope -- report --collect
```

```bash
subscope collect                 # すべて集める
subscope collect --only claude   # Claude のログだけ
subscope report --days 7 --top 5
```

GitHub の課金 API には `gh` のトークンに `user` スコープが要る。

```bash
gh auth refresh -h github.com -s user
```

### 報告の読み方

トークンの量は「入力換算」にそろえて比べる。キャッシュの読み込みや出力は、普通の入力とクオータの減り方が違うので、API の単価の比で重みを付けている。

- Claude:入力 1、出力 5、キャッシュ読み込み 0.1、キャッシュ作成(5 分)1.25、キャッシュ作成(1 時間)2
- Codex:キャッシュに無い入力 1、キャッシュ済みの入力 0.1、出力 8

クオータの実際の減り方は公開されていないので、あくまで比べるための目安。消費率そのものは、`/usage`(Claude)とログ(Codex)が示す値をそのまま使う。

## Claude の消費率を記録する

`subscope collect` は `claude -p "/usage" --no-session-persistence` を実行して、消費率を読む。

- `/usage` は Claude Code が手元で答えるコマンドで、モデルを呼ばない。クオータは使わず、セッションのログも残らない。
- 値はアカウント全体のもので、Desktop・ADE・Claude Code Action での消費も含む。
- `claude` は `PATH` から探す。Claude Code は自分で入れておく(flake の依存には入れていない)。
- 人が読むための文を読んでいるので、Claude Code が表示を変えると読めなくなることがある。そのときは `collect` がエラーを出して 1 で終わる。

窓ごとの余りを見るには、定期的に回す。nix-darwin なら launchd で、たとえば 15 分ごとに:

```nix
launchd.user.agents.subscope = {
  serviceConfig = {
    ProgramArguments = [ "${subscope}/bin/subscope" "collect" ];
    StartInterval = 900;
    EnvironmentVariables.PATH = "/Users/<user>/.local/bin:/etc/profiles/per-user/<user>/bin:/run/current-system/sw/bin:/usr/bin:/bin";
  };
};
```

`PATH` には `claude` と `gh` がある場所を入れる。

### ステータスラインから記録する(任意)

ターミナルの `claude` を使うなら、ステータスラインの入力(`rate_limits`)からも記録できる。Claude Desktop や、Claude Code を画面なしで動かす ADE ではステータスラインが呼ばれないので、こちらは補助。

```bash
input=$(cat); printf '%s' "$input" | subscope record-statusline &
# このあとは、これまでどおり "$input" から表示を作る
```

## 開発

```bash
nix develop
python -m unittest discover -s tests
nix flake check
```
