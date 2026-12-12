import { describe, expect, it, vi } from "vitest";

// "good" だけを正しい idToken として扱う
vi.mock("aws-jwt-verify", () => ({
  CognitoJwtVerifier: {
    create: () => ({
      verify: async (token: string) => {
        if (token !== "good") throw new Error("invalid token");
        return { sub: "user-1" };
      },
    }),
  },
}));

process.env.AWS_REGION = "us-east-1";
process.env.USER_POOL_ID = "us-east-1_example";
process.env.USER_POOL_CLIENT_ID = "exampleclient";
process.env.RUNTIME_ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/partner-abc";
process.env.AWS_ACCESS_KEY_ID = "AKIDEXAMPLE";
process.env.AWS_SECRET_ACCESS_KEY = "secretexample";

const { handler } = await import("./handler");

const call = (headers: Record<string, string>) =>
  handler({ headers } as unknown as Parameters<typeof handler>[0]);

describe("presign", () => {
  it("idToken が検証できなければ 401", async () => {
    const res = await call({ "x-id-token": "bad" });
    expect(res.statusCode).toBe(401);
  });

  it("ランダムなセッション ID で署名した wss URL を返す", async () => {
    const res = await call({ "x-id-token": "good" });
    expect(res.statusCode).toBe(200);
    const { url } = JSON.parse(String(res.body));
    const u = new URL(url);
    expect(u.protocol).toBe("wss:");
    expect(u.pathname).toBe(`/runtimes/${encodeURIComponent(process.env.RUNTIME_ARN!)}/ws`);
    const sessionId = u.searchParams.get("X-Amzn-Bedrock-AgentCore-Runtime-Session-Id")!;
    expect(sessionId).toMatch(/^en-[0-9a-f]{48}$/);
    expect(u.searchParams.get("X-Amz-Signature")).toMatch(/^[0-9a-f]{64}$/);
    expect(u.searchParams.get("X-Amz-Expires")).toBe("300");
  });
});
