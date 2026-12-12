# nova-sonic-english-partner

ブラウザで話せる英会話の練習相手のサンプルです。Amazon Nova 2.5 Sonic（音声で会話できるモデル）を、Amazon Bedrock AgentCore Runtime の上で動かします。

- 相手は聞き役に回り、返事は 1〜2 文、質問は多くても 1 つです
- 会話のあとに、Claude Sonnet 4.6 が「言えなかった表現」と自然な言い方を返します
- 言えなかった表現は DynamoDB に溜まり、次の会話で相手がそれを使って見せたり、言いたくなる場面を作ったりします
- 8 分で切れる Nova Sonic の接続を、会話の途中でつなぎ直します（1 回の会話は最長 20 分）

## 構成

```mermaid
flowchart LR
    B["ブラウザ<br/>（Vite + React）"]
    C["Cognito<br/>ログイン"]
    P["presign Lambda<br/>（Function URL・IAM 認証）"]
    R["AgentCore Runtime<br/>（Python）"]
    N["Nova 2.5 Sonic"]
    S["Claude Sonnet 4.6<br/>（振り返り）"]
    D[("DynamoDB<br/>言えなかった表現")]

    B -- "1. ログイン" --> C
    B -- "2. SigV4 で署名して呼ぶ" --> P
    P -- "署名つきの wss:// URL" --> B
    B -- "3. WebSocket（最大 60 分）" --> R
    R -- "4. 双方向ストリーム（8 分でつなぎ直す）" --> N
    R -- "5. 会話のあと Converse" --> S
    R -- "6. 読み書き" --> D
```

1. ブラウザで Cognito にログインし、idToken と、ID プールから一時的な AWS 認証情報を受け取る
2. 一時的な認証情報で SigV4 署名して presign Lambda を呼び、Runtime につなぐための署名つき URL（300 秒有効）を受け取る
3. その URL で、ブラウザから AgentCore Runtime に WebSocket で直接つなぐ。最初のメッセージで idToken を送り、Runtime が検証して本人を決める
4. Runtime が Nova Sonic と双方向ストリームでつなぎ、音声を中継する
5. 会話を終えると、Runtime が文字起こしを Claude に渡し、振り返りを受け取る
6. 言えなかった表現を DynamoDB に書き込み、次の会話の最初に読み出す

| ディレクトリ | 中身 |
|---|---|
| `amplify/` | Amplify Gen 2 のバックエンド。Cognito、presign Lambda、AgentCore Runtime、DynamoDB を CDK で作る（`backend.ts`） |
| `runtime/` | AgentCore Runtime で動く Python。WebSocket と Nova Sonic の中継、つなぎ直し、振り返り、記録 |
| `src/` | 画面（Vite + React + shadcn/ui） |
| `scripts/say_test.py` | macOS の `say` で読み上げた英文で話しかける、確認用のスクリプト |

## 必要なもの

- AWS アカウント
  - 使うリージョンで、Amazon Bedrock の Nova 2.5 Sonic と Claude Sonnet 4.6 を呼べること
  - Nova 2.5 Sonic が使えるのは、us-east-1・us-west-2・eu-north-1・ap-northeast-1 です（[モデルカード](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-2-5-sonic.html)）。既定は us-east-1 です
- Node.js 24 と npm
- [uv](https://docs.astral.sh/uv/)（Runtime の依存を Linux arm64 向けに入れるのに使う。Docker は使わない）
- マイクのある端末と、Chrome か Safari

## 手元で動かす（sandbox）

```bash
npm ci
npx ampx sandbox --once          # Cognito・Lambda・Runtime・DynamoDB を作る（5〜6 分）
```

終わると `amplify_outputs.json` ができます。続けて、ログインするユーザーを作ります。自分での登録は止めているので、管理者として作ります。仮のパスワードがメールで届きます。

```bash
aws cognito-idp admin-create-user \
  --user-pool-id "$(jq -r .auth.user_pool_id amplify_outputs.json)" \
  --username you@example.com \
  --user-attributes Name=email,Value=you@example.com Name=email_verified,Value=true
```

画面を開きます。

```bash
npm run dev                      # http://localhost:5173
```

仮のパスワードでログインし、新しいパスワードを決めたら、「話し始める」を押して英語で話します。「終えて振り返る」を押すと、振り返りが出ます。

Runtime のコードを変えて `npx ampx sandbox --once` をもう一度実行すると、「Deployment completed」と出たあとも、1 分ほど前の版の Runtime が応答することがあります。新しい版に切り替わったかは、次のコマンドで `liveVersion` と `targetVersion` を見て確かめます。

```bash
aws bedrock-agentcore-control list-agent-runtime-endpoints --agent-runtime-id <Runtime の ID>
```

## Amplify Hosting にデプロイする

1. このリポジトリを fork する
2. Amplify のコンソールで「新しいアプリを作成」から、fork したリポジトリとブランチをつなぐ
3. ビルドの設定は `amplify.yml` がそのまま使われる。バックエンドのビルドの中で uv をダウンロードし、チェックサムを確かめてから使う
4. デプロイが終わったら、上と同じ手順で Cognito にユーザーを作る

## 読み上げで確かめる（macOS）

`scripts/say_test.py` は、`say` で読み上げた英文 4 つを、マイクと同じ速さで流して話しかけます。`--minutes 10` のように 8 分より長く流すと、会話の途中で Nova Sonic につなぎ直す様子を確かめられます。

```bash
uv run scripts/say_test.py \
  --runtime-arn <Runtime の ARN> \
  --email you@example.com \
  --minutes 10
```

パスワードは端末で入力します。署名つき URL は、手元の AWS の認証情報で作ります（presign Lambda は通りません）。

## 設定を変える

| 変えたいもの | 場所 |
|---|---|
| モデル（Nova Sonic・振り返りのモデル） | `amplify/backend.ts` の `MODELS` |
| 相手の話し方・レベル | `runtime/prompts.py` の `SYSTEM_PROMPT` |
| 1 回の会話の長さ、つなぎ直す時間 | `runtime/conversation.py` の `MAX_SESSION_SEC`・`RENEW_AFTER_SEC`・`RENEW_HARD_SEC` |
| Runtime の依存 | `runtime/pyproject.toml` を直し、`cd runtime && uv lock && uv export --frozen --no-dev --no-emit-project --format requirements-txt -o requirements.txt` で `requirements.txt` を作り直す |

## 費用の目安

Nova Sonic の分は、`say` の読み上げで約 10 分話したときに約 0.08 ドルでした（us-east-1、2026 年 12 月）。振り返りの画面に、会話ごとの Nova Sonic の費用の目安が出ます。振り返り（Claude）と AgentCore Runtime、DynamoDB、Lambda の分は含みません。

- 単価は [Amazon Bedrock の料金](https://aws.amazon.com/bedrock/pricing/) で確かめてください（`runtime/review.py` の `PRICE` は us-east-1 の値です）
- 1 回の会話は 20 分までにしていますが、1 人が同時にいくつも会話を開くことは止めていません。[AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html) で予算のアラートを設定しておくのがおすすめです

## 気をつけること

- **本人は Runtime で idToken から決めます。** AgentCore Runtime は、署名つき URL のクエリにあるセッション ID より、同じ名前のヘッダー（`X-Amzn-Bedrock-AgentCore-Runtime-Session-Id`）を優先しました。ヘッダーは署名の対象ではないので、セッション ID は本人を決めるのに使っていません（`runtime/auth.py`）
- **Nova Sonic の双方向ストリームには、実験的な SDK を使っています。** boto3 は双方向ストリーミングに対応していないので、[aws_sdk_bedrock_runtime](https://github.com/awslabs/aws-sdk-python/tree/develop/clients/aws-sdk-bedrock-runtime) を 0.9.0 に固定しています。0.10.0 でクライアントの作り方が変わりました
- Runtime の実行ロールには、Nova Sonic に `bedrock:InvokeModel` を付けています。双方向ストリーム（InvokeModelWithBidirectionalStream）は、この権限で呼べます（[API リファレンス](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_InvokeModelWithBidirectionalStream.html)）
- Cognito の MFA は、Amplify の既定のまま切れています。必要なら `amplify/auth/resource.ts` で有効にしてください
- DynamoDB のテーブルは、スタックを消すと一緒に消えます（サンプルなので `RemovalPolicy.DESTROY` にしています）
- Nova Sonic は公式には日本語に対応していません。英語専用です

## 片付け

```bash
npx ampx sandbox delete          # sandbox のとき
```

Amplify Hosting にデプロイしたときは、Amplify のコンソールからアプリを消します。

## ライセンス

MIT
