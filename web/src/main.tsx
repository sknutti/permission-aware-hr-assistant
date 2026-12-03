// Before the first render: read config.json and finish a sign-in redirect if there is one, so
// no component has to wait on either.

import { StrictMode, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { makeApi } from "./api";
import { App } from "./App";
import { type Auth, type Config, startAuth } from "./auth";
import "./styles.css";

function Root({ auth }: { auth: Auth }) {
  const user = useSyncExternalStore(auth.subscribe, auth.current);
  if (user === null) {
    return (
      <main className="signed-out">
        <h1>HR assistant</h1>
        <button type="button" onClick={() => void auth.signIn()}>
          Sign in
        </button>
      </main>
    );
  }
  const username = String(user.profile["cognito:username"] ?? user.profile.sub);
  return (
    <App api={makeApi(auth.accessToken)} username={username} onSignOut={() => void auth.signOut()} />
  );
}

const root = document.getElementById("root");
if (root === null) throw new Error("no #root");
const config = (await (await fetch("/config.json")).json()) as Config;
const auth = await startAuth(config);
createRoot(root).render(
  <StrictMode>
    <Root auth={auth} />
  </StrictMode>,
);
