/**
 * AgentCore Runtime の WebSocket につなぐための、署名つき URL（wss://）を返す。
 *
 * ブラウザは Runtime を直接呼ぶ権限を持たない。この Lambda が idToken でログイン済みかを確かめ、
 * 署名つき URL を返す。ブラウザはその URL で Runtime に直接つなぎ、この Lambda は会話の通り道には入らない。
 *
 * 誰の記録を読み書きするかは、ここでは決めない。Runtime が、最初のメッセージで受け取った idToken を
 * 検証して決める（runtime/auth.py）。セッション ID は、署名の対象にならないヘッダーで差し替えられるため。
 *
 * Function URL は IAM 認証。Authorization ヘッダーは SigV4 の署名が使うので、
 * idToken は x-id-token ヘッダーで受け取る。
 *
 * 環境変数: USER_POOL_ID / USER_POOL_CLIENT_ID / RUNTIME_ARN
 */
import { randomBytes } from "node:crypto";
import { Sha256 } from "@aws-crypto/sha256-js";
import { defaultProvider } from "@aws-sdk/credential-provider-node";
import { HttpRequest } from "@smithy/protocol-http";
import { SignatureV4 } from "@smithy/signature-v4";
import { CognitoJwtVerifier } from "aws-jwt-verify";
import type { LambdaFunctionURLEvent } from "aws-lambda";

type Reply = { statusCode: number; headers: Record<string, string>; body: string };

// 署名つき URL の有効期限。AgentCore の上限が 300 秒なので、接続の直前に呼ぶ
const EXPIRES_IN = 300;
const SESSION_PARAM = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id";
const REGION = process.env.AWS_REGION ?? "us-east-1";

// 署名・有効期限・発行元（ユーザープール）・対象のクライアント ID・トークンの種類（id）を確かめる
const verifier = CognitoJwtVerifier.create({
  userPoolId: process.env.USER_POOL_ID!,
  clientId: process.env.USER_POOL_CLIENT_ID!,
  tokenUse: "id",
});

const signer = new SignatureV4({
  credentials: defaultProvider(), // Lambda の実行ロール
  region: REGION,
  service: "bedrock-agentcore",
  sha256: Sha256,
});

// CORS のヘッダーは Function URL の設定が付ける（ここでも付けると重複し、ブラウザが拒否する）
const reply = (statusCode: number, body: object): Reply => ({
  statusCode,
  headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
  body: JSON.stringify(body),
});

export const handler = async (event: LambdaFunctionURLEvent): Promise<Reply> => {
  const idToken = (event.headers?.["x-id-token"] ?? "").trim();
  try {
    await verifier.verify(idToken);
  } catch {
    return reply(401, { error: "ログインが必要です。" });
  }

  const runtimeArn = process.env.RUNTIME_ARN!;
  // AgentCore の要件で 33 文字以上
  const sessionId = `en-${randomBytes(24).toString("hex")}`;
  const hostname = `bedrock-agentcore.${REGION}.amazonaws.com`;
  // ARN はパスの 1 つの区切りとして、":" も "/" も含めて丸ごと percent-encode する
  const path = `/runtimes/${encodeURIComponent(runtimeArn)}/ws`;

  // uriEscapePath は既定（true）のまま使う。false にすると AgentCore が 403 を返した（実測）
  const presigned = await signer.presign(
    new HttpRequest({
      protocol: "https:",
      hostname,
      method: "GET",
      path,
      query: { [SESSION_PARAM]: sessionId },
      headers: { host: hostname },
    }),
    { expiresIn: EXPIRES_IN }, // 300 秒
  );
  const qs = Object.entries(presigned.query ?? {})
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
    .join("&");

  return reply(200, { url: `wss://${hostname}${path}?${qs}`, expiresIn: EXPIRES_IN });
};
