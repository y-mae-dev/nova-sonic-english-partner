import { execFileSync } from "node:child_process";
import { cpSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { DockerImage, Duration, RemovalPolicy, Stack } from "aws-cdk-lib";
import * as agentcore from "aws-cdk-lib/aws-bedrockagentcore";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as iam from "aws-cdk-lib/aws-iam";

const RUNTIME_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../runtime");

export type PartnerOptions = {
  /** Nova Sonic のモデル ID */
  sonicModelId: string;
  /** 振り返りに使うモデル（推論プロファイルの ID） */
  reviewModelId: string;
  /** 推論プロファイルが指す基盤モデルの ID（IAM の許可に使う） */
  reviewFoundationModelId: string;
  /** Runtime が idToken を検証するのに使う */
  userPoolId: string;
  userPoolClientId: string;
};

/**
 * Runtime の Python を、依存ライブラリと一緒に 1 つの zip にする。
 * Runtime は Linux（arm64）で動くので、依存はその向けのものを uv で入れる。Docker は使わない。
 * 依存は requirements.txt（uv.lock から書き出したもの）の版とハッシュに一致するものだけを入れる。
 */
const bundleRuntime = (outputDir: string): boolean => {
  try {
    execFileSync(
      "uv",
      [
        "pip",
        "install",
        "--quiet",
        "--target",
        outputDir,
        "--python-platform",
        "aarch64-manylinux2014",
        "--python-version",
        "3.12",
        "--only-binary",
        ":all:",
        "--require-hashes",
        "-r",
        path.join(RUNTIME_DIR, "requirements.txt"),
      ],
      { stdio: "inherit" },
    );
  } catch (e) {
    throw new Error(`Runtime の依存を入れられませんでした。uv が入っているか確かめてください: ${e}`);
  }
  for (const name of readdirSync(RUNTIME_DIR)) {
    if (name.endsWith(".py")) cpSync(path.join(RUNTIME_DIR, name), path.join(outputDir, name));
  }
  return true;
};

/** 英会話の相手（AgentCore Runtime）と、言えなかった表現の記録（DynamoDB）。 */
export const createPartner = (stack: Stack, opts: PartnerOptions) => {
  const ledger = new dynamodb.Table(stack, "Ledger", {
    partitionKey: { name: "actor", type: dynamodb.AttributeType.STRING },
    sortKey: { name: "phrase_id", type: dynamodb.AttributeType.STRING },
    billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
    // サンプルなので、スタックを消すと記録も消える
    removalPolicy: RemovalPolicy.DESTROY,
  });

  const artifact = agentcore.AgentRuntimeArtifact.fromCodeAsset({
    path: RUNTIME_DIR,
    runtime: agentcore.AgentCoreRuntime.PYTHON_3_12,
    entrypoint: ["main.py"],
    exclude: [".venv", "tests", "__pycache__", ".pytest_cache", "uv.lock"],
    bundling: {
      // 使うのは local だけ。image は型の上で必要なので置いている
      image: DockerImage.fromRegistry("public.ecr.aws/docker/library/python:3.12"),
      local: { tryBundle: bundleRuntime },
    },
  });

  const runtime = new agentcore.Runtime(stack, "Runtime", {
    agentRuntimeArtifact: artifact,
    description: "English conversation partner (Nova Sonic over WebSocket)",
    lifecycleConfiguration: {
      // 会話が止まって 5 分たったら片付ける。1 回の会話は Runtime 側で 20 分までにしている
      idleRuntimeSessionTimeout: Duration.minutes(5),
      maxLifetime: Duration.hours(1),
    },
    environmentVariables: {
      SONIC_MODEL_ID: opts.sonicModelId,
      REVIEW_MODEL_ID: opts.reviewModelId,
      LEDGER_TABLE: ledger.tableName,
      USER_POOL_ID: opts.userPoolId,
      USER_POOL_CLIENT_ID: opts.userPoolClientId,
    },
  });

  const { region, account } = stack;
  runtime.addToRolePolicy(
    new iam.PolicyStatement({
      // 双方向ストリームも、この操作の権限で呼べる
      actions: ["bedrock:InvokeModel"],
      resources: [`arn:aws:bedrock:${region}::foundation-model/${opts.sonicModelId}`],
    }),
  );
  runtime.addToRolePolicy(
    new iam.PolicyStatement({
      actions: ["bedrock:InvokeModel"],
      resources: [
        `arn:aws:bedrock:${region}:${account}:inference-profile/${opts.reviewModelId}`,
        // global の推論プロファイルは、どのリージョンの基盤モデルにも振り分ける
        `arn:aws:bedrock:*::foundation-model/${opts.reviewFoundationModelId}`,
        `arn:aws:bedrock:::foundation-model/${opts.reviewFoundationModelId}`,
      ],
    }),
  );
  ledger.grant(runtime, "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem");

  return { runtime, ledger };
};
