import { defineFunction } from "@aws-amplify/backend";

/** Runtime の WebSocket につなぐための、署名つき URL を返す Lambda。 */
export const presign = defineFunction({
  name: "presign",
  entry: "./handler.ts",
  runtime: 24,
  timeoutSeconds: 10,
});
