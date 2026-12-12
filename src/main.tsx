import { Authenticator } from "@aws-amplify/ui-react";
import "@aws-amplify/ui-react/styles.css";
import { Amplify } from "aws-amplify";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import outputs from "../amplify_outputs.json";
import { App } from "./App";
import "./index.css";

Amplify.configure(outputs);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {/* ユーザーは管理者が作るので、登録の画面は出さない */}
    <Authenticator hideSignUp>{({ signOut }) => <App onSignOut={signOut} />}</Authenticator>
  </StrictMode>,
);
