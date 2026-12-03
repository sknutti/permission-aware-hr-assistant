// Before the first render: read config.json and finish a sign-in redirect if there is one, so
// no component has to wait on either.

import { StrictMode, useMemo, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { makeApi } from "./api";
import { App } from "./App";
import { type Auth, type Config, startAuth } from "./auth";
import "./styles.css";

function Root({ auth }: { auth: Auth }) {
  const user = useSyncExternalStore(auth.subscribe, auth.current);
  const api = useMemo(() => makeApi(auth.accessToken), [auth]);
  // Once per signed-in user. No suggestions is fine: the form still works without them.
  const signedIn = user?.profile.sub;
  const people = useMemo(
    () => (signedIn ? api.employees().catch(() => []) : Promise.resolve([])),
    [api, signedIn],
  );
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
    <App api={api} people={people} username={username} onSignOut={() => void auth.signOut()} />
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
