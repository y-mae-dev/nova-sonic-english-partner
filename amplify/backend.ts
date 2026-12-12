import { defineBackend } from "@aws-amplify/backend";
import * as iam from "aws-cdk-lib/aws-iam";
import { FunctionUrlAuthType, HttpMethod } from "aws-cdk-lib/aws-lambda";
import { auth } from "./auth/resource";
import { createPartner } from "./partner/resource";
import { presign } from "./presign/resource";

// モデルを変えるときはここだけを直す。Nova 2.5 Sonic が使えるリージョンは README に書いている
const MODELS = {
  sonicModelId: "amazon.nova-2-5-sonic",
  reviewModelId: "global.anthropic.claude-sonnet-4-6",
  reviewFoundationModelId: "anthropic.claude-sonnet-4-6",
};

const backend = defineBackend({ auth, presign });

// ---- ログイン: 自分での登録を止め、ゲスト（ログインしていない人）に AWS の認証情報を渡さない
const { cfnUserPool, cfnIdentityPool } = backend.auth.resources.cfnResources;
cfnUserPool.adminCreateUserConfig = { allowAdminCreateUserOnly: true };
cfnIdentityPool.allowUnauthenticatedIdentities = false;

const { userPool, userPoolClient } = backend.auth.resources;

// ---- 英会話の相手（AgentCore Runtime）と記録（DynamoDB）
const { runtime } = createPartner(backend.createStack("partner"), {
  ...MODELS,
  userPoolId: userPool.userPoolId,
  userPoolClientId: userPoolClient.userPoolClientId,
});

// ---- presign Lambda
const presignLambda = backend.presign.resources.lambda;
backend.presign.addEnvironment("USER_POOL_ID", userPool.userPoolId);
backend.presign.addEnvironment("USER_POOL_CLIENT_ID", userPoolClient.userPoolClientId);
backend.presign.addEnvironment("RUNTIME_ARN", runtime.agentRuntimeArn);
// 署名つき URL は Lambda の認証情報で署名するので、Lambda に Runtime へつなぐ権限を付ける
presignLambda.addToRolePolicy(
  new iam.PolicyStatement({
    actions: [
      "bedrock-agentcore:InvokeAgentRuntime",
      "bedrock-agentcore:InvokeAgentRuntimeWithWebSocketStream",
    ],
    resources: [runtime.agentRuntimeArn, `${runtime.agentRuntimeArn}/*`],
  }),
);

// Function URL は IAM 認証。署名のないリクエストは Lambda まで届かない
const presignUrl = presignLambda.addFunctionUrl({
  authType: FunctionUrlAuthType.AWS_IAM,
  cors: {
    // 画面の置き場所（Amplify のドメインや localhost）が決まっていないので、どこからでも受ける。
    // 呼べるのは、ログイン済みのユーザーの認証情報で署名したリクエストだけ
    allowedOrigins: ["*"],
    allowedMethods: [HttpMethod.POST],
    allowedHeaders: [
      "authorization",
      "content-type",
      "x-amz-date",
      "x-amz-security-token",
      "x-amz-content-sha256",
      "x-id-token",
    ],
  },
});

// ログイン済みのユーザーのロールだけに、Function URL 経由で presign Lambda を呼ぶ権限を付ける。
// Function URL を IAM 認証で呼ぶには、InvokeFunctionUrl と InvokeFunction の両方が要る
new iam.Policy(backend.presign.stack, "InvokePresignUrl", {
  roles: [backend.auth.resources.authenticatedUserIamRole],
  statements: [
    new iam.PolicyStatement({
      actions: ["lambda:InvokeFunctionUrl"],
      resources: [presignLambda.functionArn],
      conditions: { StringEquals: { "lambda:FunctionUrlAuthType": "AWS_IAM" } },
    }),
    new iam.PolicyStatement({
      actions: ["lambda:InvokeFunction"],
      resources: [presignLambda.functionArn],
      conditions: { Bool: { "lambda:InvokedViaFunctionUrl": "true" } },
    }),
  ],
});

// 画面は amplify_outputs.json の custom からこの 2 つを読む
backend.addOutput({
  custom: {
    presignUrl: presignUrl.url,
    region: presignLambda.stack.region,
  },
});
