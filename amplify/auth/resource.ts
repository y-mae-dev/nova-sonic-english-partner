import { defineAuth } from "@aws-amplify/backend";

/**
 * メールアドレスとパスワードでログインする。
 * 自分での登録は backend.ts で止めている（ユーザーは管理者が作る）。
 */
export const auth = defineAuth({
  loginWith: {
    email: true,
  },
});
