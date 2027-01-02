# 取得から公開までの自動化（所有者の手順）

原本を取り、KGの版を作って検査し、承認の後に配備して公開する。判断は裁定B141。

**2027-01-02に、取得から公開までの全部を動かし始めた。** その日に、次のことを実物で確かめた。

- 2026-12-30の原本から続けて2回、版を作って合格した。約20分、道具の最大のメモリは7.9GBと9.9GB。
  どちらも、公開中の版と全2,691,812行が一致した。
- 原本のsha256を壊した依頼は失敗に終わり、公開へ進まない。次の正しい依頼は通る。
- 取得ジョブのIDは、自分の源だけを読める。政治資金とRSの原本、伏せた名前、外す名前の一覧は、
  403になる。
- 取得ジョブ、PCのタスク、見張りが、どれも問題なしで終わった。

- 合格した版がIssueで届き、所有者がブラウザで承認するまで待った。承認から約6分で、別の
  イメージへの差し替え、本番での確認、公開まで進んだ。APIのイメージと、ほかの設定は変わらない。

中身の変わった版の公開と、本番で通らなかったときに元のイメージへ戻ることは、まだ確かめていない。

| いつ（日本時間） | 何が | すること |
|---|---|---|
| 月曜 12:30 | 所有者のPC（`scripts/send-rs.py`） | RSのZIPが変わったかを見て、変わっていれば原本の置き場に足す |
| 火曜 6:00 | 取得ジョブ（`jgkg.collect_public_sources`） | 法人番号と法令、府省が公表する補助金等の交付決定を取る。要るときだけ版づくりを始め、結果を待つ |
| その直後 | 版づくりのコンテナ（`jgkg.refresh_build`） | 版を作り、公開中の版と比べ、実際に動かして引く。合格か失敗の印を置く |
| 毎日 8:17 | GitHub（`release-kg.yml`） | 合格した版があれば、Issueで知らせて承認を待つ。承認の後に配備し、確かめてから公開する |
| 毎日 7:37 | GitHub（`originals-watch.yml`） | 取得の2つのジョブが動いているかを見る |

版を作るのは、RSが変わったときと、ほかの原本が変わっていて前の版から25日たったとき
（週1回動くので、実際は4週ごと）である。

命令はPowerShellで流す。Git Bashは `/` で始まる値を手元のパスに変えるので、手で作り直す
命令が止まる。先に `az login` を済ませ、次の3つを設定する。`<…>` は自分の値に替える。
値をこのリポジトリやIssueに書かない。

```powershell
$env:ORIGINALS_ACCOUNT_URL = 'https://<原本の置き場>.blob.core.windows.net'
$env:BUILDS_ACCOUNT_URL    = 'https://<版の置き場>.blob.core.windows.net'
$env:BUILDER_ID            = '<版づくりのコンテナのリソースID>'
```

今の状態は、いつでも次の命令で見られる。

```powershell
uv run --group collector python scripts/review-kg.py
```

## 毎月すること

1. Issue「KGの新しい版 … の確認」が届いたら、名前を読んで承認する（次の節）。
2. PCを週1回は起動してサインインする。月曜の12:30を逃しても、後で動く。

`az login` の期限が切れると、PCの確認も止まる。14日続くとメールが来る。

## 名前を読んで承認する

1. Issueに書いてある命令を流す。

   ```powershell
   uv run --group collector python scripts/review-kg.py <版>
   ```

2. 出た一覧を読む。氏名が出るので、画面の写しや出力を外に出さない。
   - 「新しく出る名前・説明文・事業名」に、個人の氏名があれば承認しない。その名前を
     「求めで外す名前を足す」と同じ手順で足すか、規則を直して、作り直す。
   - 「承認しない」と出たら、承認しない。
   - 「伏せた名前を含む公開済みの版」が出たら、公開が終わった後に下書きに戻す。外す名前が
     あるときは、公開済みの版を全部下ろして探すので、1つの版に1分ほどかかる。
3. Issueの件数の表で、公開中の版（`published_kg`）と新しい版（`kg`）の差を見る。
4. よければ、Issueのリンクをブラウザで開き、`kg-release` を承認する。承認しないなら却下する。
   **承認は所有者がブラウザで行う。エージェントに頼まない。**
   `review-kg.py` を流した日のうちに承認する。日が空いたら、もう一度流す。外す名前の一覧が
   後から変わっても、GitHubの側では気づけない。
5. Issueが閉じたら済み。切り替わりで1分ほど、本番のAPIが503を返す。
6. 一覧の写し（命令の最後に場所が出る）を、フォルダごと消す。

却下した版と、30日承認しなかった版は、もう知らせない。やり直すときは、Actionsの
「Release KG」を手で起動し、版の名前を入れる。

## 失敗の知らせが来たとき

まず `review-kg.py` を引数なしで流す。取得ジョブの問題、PCの確認、版の結果が出る。

| 出た物 | 意味 | すること |
|---|---|---|
| `houjin-bangou: …`、`egov-law: …`、`egov-law-data: …` | 取れなかった | 次の週にもう一度取る。2週続いたら、公式サイトの形が変わったかを見る |
| `subsidy-awards <略号>: …` | その府省の補助金等の資料を、取れなかったか読めなかった。前に取った一式を使い続けるので、版は作れる | 2週続いたら、その府省の公表ページを見る。略号と公表ページは `src/jgkg/connectors/subsidies.py` の `OFFICES` にある |
| `… removed on request` | 消した原本と同じ中身が、また配られている | 置き直していない。扱いを決めるまで、その源は古いまま |
| `rs-pc: no good check in 14 days` | PCの確認が14日成功していない | 下の「PCの確認が止まったとき」 |
| `build: failed` | 版づくりか検査が失敗した | 版の行に段の名前が出る。ログを読んで直し、作り直す |
| `build: the same inputs failed before` | 同じ原本で前に失敗した。始めていない | 直してから、手で作り直す |
| `build: timed out`、`build: ended without a result` | 印が置かれないまま終わった | 手で作り直す。続くなら、コンテナの状態を見る |
| `build: stop HTTP …`、`build: start HTTP …` | 始められなかった | 次の週にもう一度試す。403が続くなら権限を見る |
| `build: NotReady …`、`build: Ambiguous …` | 台帳に、使う原本がそろっていない | 名前の出た源の、台帳の行を見る |

版づくりのログを読む。氏名を含みうるので、読み終えたら消す。

```powershell
az storage blob download --auth-mode login --account-name <版の置き場> `
  --container-name review --name <版>/log.txt --file $env:TEMP\kg-log.txt
```

ログが無ければ、コードを取る段か部品を入れる段で落ちている。

GitHubの「Release KG」が失敗したとき:

- 「承認者・枝の制限・管理者の素通りの禁止がそろっていない」と出た。environment `kg-release`
  の設定を直すまで、知らせも配備もしない。変えた覚えが無ければ、誰が変えたかを調べる。
- `look` で落ち、Issueに「作り直す」と書いてある。版を作った後に、名前を伏せる規則か
  ワークフローが変わった。手で作り直す。
- `deploy` で落ちた。差し替えた後なら、元のイメージに戻している。本番を確かめ、原因を
  直してから、「Release KG」を手で起動する。
- `publish` だけが落ちた。配備は済んでいる。Actionsで「Re-run failed jobs」を押す。

### PCの確認が止まったとき

`%LOCALAPPDATA%\jgkg-refresh\send-rs.log` の最後の行に、例外の種類がある。
`ClientAuthenticationError` か `CredentialUnavailableError` なら `az login` をやり直す。`CannotCheck` は、公式サイトの
答えを読めなかったので、次の回を待つ。直したら1回動かす。

```powershell
Start-ScheduledTask -TaskName jgkg-send-rs
```

タスクは、登録したときの clone のコードで動く。新しくするときは、その clone で pull して、
`scripts/register-rs-task.ps1` をもう一度流す。

## 手で作り直す

名前を伏せる規則を直したとき、版づくりの失敗を直したとき、却下した後に使う。直しは、
先にmainへ入れる。コンテナは、動くたびにmainを取るためである。

**承認を待っている「Release KG」があれば、先に却下する。** 残すと、作り直した版の知らせが
届かないことがある（GitHubの実物では、まだ確かめていない）。

```powershell
uv run --group collector python -m jgkg.collect_public_sources --request-only
```

台帳にある一番新しい原本で作る。**動いている版づくりがあれば止める。** 命令は結果を待たずに
終わる。版づくりは長くて100分ほどなので、その後に `review-kg.py` を引数なしで流して見る。
合格すれば、次の8:17にIssueが届く。急ぐなら「Release KG」を手で起動する。
**失敗はメールで届かないことがある**ので、必ず自分で見る。

自動化を使わず、手元の原本から作って公開する手順は [deploy-aca.md](deploy-aca.md) に残してある。

## 求めで外す名前を足す

一覧の正本は、版の置き場の `settings/withheld-names.txt` である。UTF-8で、1行に1つ。
**上書きする前の一覧には戻せない。** 下ろすのに失敗したまま送ると、前に外した名前が戻る。

1. 一覧を下ろす。「下ろせなかった」と出たら、先へ進まない。

   ```powershell
   $names = "$env:TEMP\withheld-names.txt"
   az storage blob download --auth-mode login --account-name <版の置き場> `
     --container-name settings --name withheld-names.txt --file $names
   if ($LASTEXITCODE) { throw '下ろせなかった。ここで止める' }
   $before = @(Get-Content $names).Count
   ```

2. `$names` に名前を書き足し、行が減っていないことを見てから送る。

   ```powershell
   "前 $before 行、今 $(@(Get-Content $names).Count) 行"
   ```

   ```powershell
   az storage blob upload --auth-mode login --account-name <版の置き場> `
     --container-name settings --name withheld-names.txt --file $names --overwrite
   ```

   手元でも版を作るなら、`.env` の `JGKG_WITHHELD_NAMES_FILE` が指すファイルも同じ中身に
   する。済んだら `$names` のファイルを消す。
3. **承認を待っている「Release KG」があれば、却下する。** その版には、足した名前が入っている。
4. 手で作り直す。書き足す前に作った版は、`review-kg.py` が「承認しない」と出す。
5. 名前を読んで承認する。`review-kg.py` は、一覧にある名前で公開済みの全部の版を探し、
   下書きに戻す版を挙げる。
6. 公開が終わったら、挙がった版を下書きに戻す。

## 古い版を下書きに戻す

古い版と新しい版を比べると、伏せた名前が分かる。新しい版の公開が終わってから戻す。
先に戻すと、公開中の版が無くなるか、もっと古い版が一番新しい版になる。

```powershell
gh release edit <版> --draft
```

`<版>` は `review-kg.py <新しい版>` が挙げる。すでに取られた写しは取り消せない。
タグは残るので、自動化が同じ版をもう一度公開することは無い。

## 初めて動かす順番

1. **GitHubで `main` に ruleset を掛ける。** PRを必須にし、強制pushと削除を禁止する
   （2026-12-31に `protect-main` として掛けた。管理者も素通りできない）。
   mainのコードが、非公開の原本を読むIDで動くためである。これより前に、次の段へ進まない。
2. この変更をmainに入れ、そのcommitから2つのイメージを作る（`docker/builder.Dockerfile` と
   `docker/collector.Dockerfile`。命令はファイルの先頭にある。版づくりの方は手元のdockerで
   作る）。**政治資金のジョブ
   （`infra/collector`）のイメージは、ここでは替えない。** 今のイメージのままでも、新しい
   書き手の行で壊れないことを試してある。替えるときは「政治資金のジョブを替える」を見る。
3. `infra/refresh/main.bicep` を流す。`infra/originals` と `infra/collector` が先に要る。
   引数の意味は、そのファイルに書いてある。`mailActionGroupId`（失敗を知らせるアクション
   グループ）と `watcherPrincipalId`（見張りのIDのオブジェクトID）は `infra/collector` の
   出力に無いので、`az monitor action-group list` と `az identity show` で調べる。
   `cronExpression` は渡さない。

   ```powershell
   az deployment sub create --location japaneast --name jgkg-refresh `
     --template-file infra/refresh/main.bicep --parameters <値を書いた、リポジトリの外のファイル>
   ```

   コンテナは作った時点で1度動き、依頼が無いので何もせずに終わる。イメージを引く権限が
   間に合わずに落ちたら（`InaccessibleImage`。試したときは実際に落ちた）、1分ほど置いて、
   同じ命令をもう一度流す。出力の `builderId` と `buildsAccount` を、
   上の環境変数に使う。
4. `settings/withheld-names.txt` を置く。公開中の版を作ったときの一覧と同じ中身にする。
   外す名前が無くても、空のファイルを置く。`$names` にそのファイルの場所を入れ、「求めで
   外す名前を足す」の、送る命令を流す。
5. 台帳に、最初の `rs-set` を1行書く。2026-12-30の原本を指す。4つの源の取得日と本数が
   `2026-12-30`、1・1・1・10と出れば正しい。
   命令は「最初の `rs-set` を書く」にある。
6. **ほかの行が増える前に**、手で作り直す命令を流す。合格したら、公開中の版と比べる。
   「全7グラフの内容が一致し、残余行も0件」と出るまで、先へ進まない。両方の版を全部
   メモリに読むので、空きメモリが数GB要る。足りないPCでは、`gzip -dc kg.nq.gz | LC_ALL=C sort
   -S 200M | sha256sum` を両方に流し、値が同じことを見る（全部の行が一致したことになる）。

   ```powershell
   $old, $new = "$env:TEMP\kg-old", "$env:TEMP\kg-new"
   mkdir $old, $new
   gh release download --pattern kg.nq.gz --pattern manifest.json --dir $old
   foreach ($name in 'kg.nq.gz', 'manifest.json') {
     az storage blob download --auth-mode login --account-name <版の置き場> `
       --container-name builds --name "<版>/$name" --file "$new\$name"
   }
   foreach ($dir in $old, $new) {
     uv run python -c "import gzip, shutil, sys; d = sys.argv[1]; shutil.copyfileobj(gzip.open(d + '/kg.nq.gz'), open(d + '/kg.nq', 'wb'))" $dir
   }
   uv run python scripts/compare_releases.py $old $new
   ```

7. 続けてもう1回作り直し、2回目も動くことを確かめる。sha256を1つ壊した依頼を台帳に足して
   作らせ、`failed.json` が置かれ、公開へ進まないことも見る（依頼を足す命令は、まだ無い）。
   取得ジョブのIDで、政治資金の原本が読めないことも確かめる。
8. PCのタスクを登録して、1回動かす。`review-kg.py` に「PCの確認」の行が出ればよい。
   **このタスク専用に clone し、開発に使わない。** そのフォルダのコードが、原本の置き場に
   書ける所有者の資格で毎週動く。mainでないか、コミットしていない変更があれば、登録しない。

   ```powershell
   ./scripts/register-rs-task.ps1 -Originals <原本の置き場>
   Start-ScheduledTask -TaskName jgkg-send-rs
   ```

9. GitHubに environment を2つ作る（`kg-builds`、`kg-release`。2026-12-31に作り、承認者・枝の制限・
   管理者の素通りの禁止は入れた。secrets はまだ無い）。設定と secrets の一覧は
   `release-kg.yml` の先頭にある。`kg-release` の承認者・枝の制限・管理者の素通りの禁止の
   どれかが欠けていると、`look` が失敗して知らせない。最後に変数 `KG_RELEASE` を `true`
   にする。最初の版は、中身が公開中の版と同じなので、知らせが届くこと、承認が1回で済む
   こと、配備が通ることの試しになる。承認する前に「Release KG」をもう1回起動し、`look` が
   動くか、待ちに入るかも見る。見たら、その回は取り消す。
10. 取得ジョブを手で1回動かし、`review-kg.py` で結果を見る。

    ```powershell
    az containerapp job start --name collect-public-sources --resource-group <リソースグループ>
    ```

11. `cronExpression='0 21 * * 1'` を足して、3の命令をもう一度流す。版づくりの途中には流さない。
12. environment `originals-watch` に secret `AZURE_WATCH_JOB_ID_PUBLIC` を足す。値は出力の
    `jobId`。予定を有効にする前に足すと、「動いていない」のIssueが立つ。

### 最初の `rs-set` を書く

```powershell
@'
import os
from azure.identity import AzureCliCredential
from jgkg import refresh

DAY, YEARS = "2026-12-30", [2025, 2026]
url, login = os.environ["ORIGINALS_ACCOUNT_URL"], AzureCliCredential(process_timeout=60)
[ledger] = refresh.boxes(url, login, "ledger")
rows = refresh.read_ledger(ledger)
held = {r["item"]: r for r in rows if r.get("source") == refresh.RS_SOURCE and r["fetched_on"] == DAY}
files = {i: {k: held[i][k] for k in ("sha256", "byte_size", "etag")} for i in refresh.rs_items(YEARS)}
row = {"kind": "rs-set", "writer": "rs-pc", "fetched_on": DAY, "years": YEARS, "files": files}
inputs = refresh.latest_inputs([*rows, row])
print({source: (group["fetched_on"], len(group["files"])) for source, group in inputs.items()})
refresh.add_rows(ledger, "rs-pc", [row])
'@ | uv run --group collector python -
```

## 政治資金のジョブを替える

収集者の行を読み分ける直しは、イメージを替えると入る。急がない。`infra/collector` を、新しい
取得のイメージの `sha256:…` で流し直す。**ほかの引数は、前と同じ値を全部渡す。**
`cronExpression` を渡し忘れると、ジョブの予定が消えて、手動でしか動かなくなる。流した後に、
予定が残っていることを見る。

## 気づけないこと

- `release-kg.yml` の定期実行が止まったこと。GitHubは、60日動きの無い公開リポジトリの定期実行を
  止める。合格した版が `review-kg.py` に出ているのにIssueが来ないときは、Actionsを見る。
- 承認を待つ間に合格した次の版。次の回の `look` は、承認か却下が済むまで並んで待つので、
  知らせが遅れる（2027-01-02に実物で確かめた）。届いたら、早めに承認か却下をする。
- 名前の規則の漏れ。検査は同じ規則を当て直すだけなので、所有者が一覧を読むことが最後の守りになる。
