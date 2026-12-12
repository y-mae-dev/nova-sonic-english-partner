# nova-sonic-english-partner

ブラウザで話せる英会話の練習相手のサンプルです。Amazon Nova 2.5 Sonic（speech-to-speech モデル）を、Amazon Bedrock AgentCore Runtime 上で動かします。

- 相手は聞き役に回り、1 ターン 1〜2 文、質問は多くても 1 つで返します
- 会話の終了後、Claude Sonnet 4.6 が「言えなかった表現」と自然な言い方をフィードバックします
- 言えなかった表現を DynamoDB に保存し、次のセッション（次に「話し始める」を押したとき）で、相手がその表現を使って見せたり、使いたくなる場面を作ったりします
- 画面で「覚えたい語」を 3 つまで登録すると、相手が会話の中で使って見せ、あとでその語を使いたくなる質問をします
- 8 分で切れる Nova Sonic の双方向ストリームを、会話の途中で再接続します（1 セッションは最大 20 分）

![英語で話すと、相手の返事と文字起こしが吹き出しで出て、終えると言えなかった表現と自然な言い方、前に言えなかった表現を言えたか、覚えたい語を使えたかが表示される様子（3 倍速）](docs/images/demo.gif)

## アーキテクチャ

```mermaid
flowchart LR
    B["ブラウザ<br/>（Vite + React）"]
    C["Amazon Cognito"]
    P["presign Lambda<br/>（Function URL・IAM 認証）"]
    R["AgentCore Runtime<br/>（Python）"]
    N["Nova 2.5 Sonic"]
    S["Claude Sonnet 4.6"]
    D[("DynamoDB")]

    B -- "1. サインイン" --> C
    B -- "2. SigV4 署名で呼び出し" --> P
    P -- "presigned URL（wss://）" --> B
    B -- "3. WebSocket（最大 60 分）" --> R
    R -- "4. 双方向ストリーム（8 分で再接続）" --> N
    R -- "5. Converse" --> S
    R -- "6. 読み書き" --> D
```

1. Cognito にサインインし、idToken と Identity Pool の一時認証情報を取得する
2. 一時認証情報で SigV4 署名して presign Lambda を呼び出し、Runtime 用の presigned URL（有効期限 300 秒）を取得する
3. presigned URL で、ブラウザから AgentCore Runtime に WebSocket で直接接続する。最初の config メッセージで idToken を送り、Runtime が検証してユーザーを特定する
4. Runtime が Nova Sonic と双方向ストリームで接続し、音声を中継する
5. 会話の終了後、Runtime が文字起こしを Converse API で Claude に渡し、フィードバックを受け取る
6. 言えなかった表現を DynamoDB に書き込み、次のセッションの開始時に古い順に 2 つ読み出す。読み出すのはセッション開始時の 1 回だけで、Nova Sonic に再接続しても読み直さない。フィードバックが届かずにセッションが終わった場合は、DynamoDB を更新しない

| ディレクトリ | 内容 |
|---|---|
| `amplify/` | Amplify Gen 2 のバックエンド。Cognito、presign Lambda、AgentCore Runtime、DynamoDB を CDK で定義（`backend.ts`） |
| `runtime/` | AgentCore Runtime で動く Python。WebSocket と Nova Sonic の中継、再接続、フィードバック、DynamoDB への保存 |
| `src/` | フロントエンド（Vite + React + shadcn/ui） |
| `scripts/say_test.py` | macOS の `say` コマンドの音声で話しかける動作確認用スクリプト |

## 再接続の仕組み

ブラウザと Runtime の WebSocket は最大 60 分ですが、Runtime と Nova Sonic の双方向ストリームは 1 本 8 分で切れます。そこで、接続から 6 分を過ぎて相手が話し終えたところ（7.5 分を過ぎたら話の途中でも）で、新しいストリームに切り替えます。

![WebSocket は 60 分、Nova Sonic の接続は 8 分で切れるので、途中で再接続して 20 分まで会話を続ける図](docs/images/renew-why.gif)

切り替えるときは、会話の履歴に加えて、未応答の発話（テキストで渡す）と、再接続中のマイク音声（バッファして流す）も新しいストリームに渡します（`runtime/conversation.py` の `renew`）。

![会話の履歴だけを渡すと、未応答の質問と再接続中の音声が失われ、このサンプルでは両方とも新しい接続に渡る図](docs/images/renew-handover.gif)

## 前提条件

- AWS アカウント
  - デプロイするリージョンで、Amazon Bedrock の Nova 2.5 Sonic と Claude Sonnet 4.6 を利用できること
  - Nova 2.5 Sonic の対応リージョンは us-east-1・us-west-2・eu-north-1・ap-northeast-1（[モデルカード](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-2-5-sonic.html)）。デプロイ先は、AWS プロファイル（Amplify Hosting の場合はアプリ）のリージョンです。動作は us-east-1 で確認しています
- Node.js 24 / npm
- [uv](https://docs.astral.sh/uv/)（Runtime の依存パッケージを Linux arm64 向けにバンドルする。Docker は不要）
- マイク付きの端末と、Chrome または Safari

## ローカルで動かす（sandbox）

```bash
npm ci
npx ampx sandbox --once          # Cognito・Lambda・Runtime・DynamoDB をデプロイ（5〜6 分）
```

完了すると `amplify_outputs.json` が生成されます。セルフサインアップは無効にしているため、管理者がユーザーを作成します。仮パスワードがメールで届きます。

```bash
aws cognito-idp admin-create-user \
  --user-pool-id "$(jq -r .auth.user_pool_id amplify_outputs.json)" \
  --username you@example.com \
  --user-attributes Name=email,Value=you@example.com Name=email_verified,Value=true
```

フロントエンドを起動します。

```bash
npm run dev                      # http://localhost:5173
```

仮パスワードでサインインしてパスワードを変更し、「話し始める」から英語で話します。「終えて振り返る」でフィードバックが表示されます。

Runtime のコードを変更して `npx ampx sandbox --once` を再実行すると、「Deployment completed」と表示されたあとも 1 分ほどは旧バージョンが応答することがあります。エンドポイントの `liveVersion` が `targetVersion` に追いついたかを確認してください。

```bash
aws bedrock-agentcore-control list-agent-runtime-endpoints --agent-runtime-id <Runtime ID>
```

## Amplify Hosting にデプロイする

1. このリポジトリを fork する
2. Amplify コンソールの「新しいアプリを作成」から、fork したリポジトリとブランチを接続する
3. ビルド設定は `amplify.yml` をそのまま使う。バックエンドのビルドで uv をダウンロードし、チェックサムを検証してから使う
4. デプロイ完了後、上と同じ手順で Cognito ユーザーを作成する

## 動作確認（macOS）

`scripts/say_test.py` は、`say` コマンドで生成した英文 4 つの音声を、マイクと同じ速度でストリーミングします。`--minutes 10` のように 8 分より長く流すと、セッション途中の Nova Sonic への再接続を確認できます。

```bash
uv run scripts/say_test.py \
  --runtime-arn <Runtime ARN> \
  --email you@example.com \
  --minutes 10
```

パスワードはターミナルで入力します。presigned URL はローカルの AWS 認証情報で生成します（presign Lambda は経由しません）。

## カスタマイズ

| 変更したいもの | 場所 |
|---|---|
| モデル（Nova Sonic・フィードバック用のモデル） | `amplify/backend.ts` の `MODELS` |
| 相手の話し方・英語のレベル | `runtime/prompts.py` の `SYSTEM_PROMPT` |
| セッションの最大時間、再接続のタイミング | `runtime/conversation.py` の `MAX_SESSION_SEC`・`RENEW_AFTER_SEC`・`RENEW_HARD_SEC` |
| Runtime の依存パッケージ | `runtime/pyproject.toml` を編集し、`cd runtime && uv lock && uv export --frozen --no-dev --no-emit-project --format requirements-txt -o requirements.txt` で `requirements.txt` を再生成 |

## 料金

Nova Sonic の料金は、`say` の音声で約 10 分話した場合に約 0.08 USD でした（us-east-1、2026 年 12 月時点）。フィードバック画面に、セッションごとの Nova Sonic の概算料金が表示されます。Claude、AgentCore Runtime、DynamoDB、Lambda の料金は含みません。

- 単価は [Amazon Bedrock の料金ページ](https://aws.amazon.com/bedrock/pricing/) を確認してください（`runtime/review.py` の `PRICE` は us-east-1 の値）
- 1 セッションは 20 分が上限ですが、同一ユーザーの同時セッション数は制限していません。[AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html) で予算アラートを設定することをおすすめします

## 注意事項

- **ユーザーは Runtime で idToken から特定します。** AgentCore Runtime は、presigned URL のクエリにあるセッション ID より、同名のヘッダー（`X-Amzn-Bedrock-AgentCore-Runtime-Session-Id`）を優先しました（実測）。ヘッダーは署名の対象外なので、セッション ID はユーザーの特定に使っていません（`runtime/auth.py`）
- **Nova Sonic の双方向ストリームには、experimental の SDK を使っています。** boto3 は双方向ストリーミングに未対応のため、[aws_sdk_bedrock_runtime](https://github.com/awslabs/aws-sdk-python/tree/develop/clients/aws-sdk-bedrock-runtime) を 0.9.0 に固定しています。0.10.0 でクライアントの API が変わっています
- Runtime の実行ロールには、Nova Sonic に対する `bedrock:InvokeModel` を付与しています。InvokeModelWithBidirectionalStream はこの権限で呼び出せます（[API リファレンス](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_InvokeModelWithBidirectionalStream.html)）
- Cognito の MFA は Amplify のデフォルトのまま無効です。必要に応じて `amplify/auth/resource.ts` で有効にしてください
- DynamoDB テーブルは `RemovalPolicy.DESTROY` のため、スタックの削除時に一緒に削除されます
- Nova Sonic は日本語に公式対応していないため、英語専用です

## クリーンアップ

```bash
npx ampx sandbox delete          # sandbox の場合
```

Amplify Hosting にデプロイした場合は、Amplify コンソールからアプリを削除します。

## ライセンス

MIT
