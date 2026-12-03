// Sign-in through Cognito managed login: the authorization code grant with PKCE, scope openid.
// The page never sees a password. Tokens live in sessionStorage (gone with the tab), and the
// refresh token lasts a day (infra/cognito.tf).

import { type User, UserManager, WebStorageStateStore } from "oidc-client-ts";

export type Config = {
  authority: string; // https://cognito-idp.<region>.amazonaws.com/<pool id>
  clientId: string;
  cognitoDomain: string; // https://<prefix>.auth.<region>.amazoncognito.com
};

export type Auth = {
  /** The signed-in user, or null. Stable between changes, for useSyncExternalStore. */
  current(): User | null;
  subscribe(onChange: () => void): () => void;
  signIn(): Promise<void>;
  signOut(): Promise<void>;
  /** A current access token: refreshed when expired, or a redirect to sign in again. */
  accessToken(): Promise<string>;
};

export async function startAuth(config: Config): Promise<Auth> {
  const home = `${window.location.origin}/`;
  const manager = new UserManager({
    authority: config.authority,
    client_id: config.clientId,
    redirect_uri: home,
    response_type: "code",
    scope: "openid",
    automaticSilentRenew: false,
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });

  // Back from managed login: trade the code for tokens, then drop it from the address bar.
  const params = new URLSearchParams(window.location.search);
  if (params.has("code") && params.has("state")) {
    await manager.signinRedirectCallback();
    window.history.replaceState(null, "", "/");
  }

  let user = await manager.getUser();
  const listeners = new Set<() => void>();
  const set = (next: User | null) => {
    user = next;
    for (const listener of listeners) listener();
  };
  manager.events.addUserLoaded((u) => set(u));
  manager.events.addUserUnloaded(() => set(null));

  return {
    current: () => user,
    subscribe(onChange) {
      listeners.add(onChange);
      return () => listeners.delete(onChange);
    },
    signIn: () => manager.signinRedirect(),
    async signOut() {
      await manager.removeUser();
      // Cognito has no OIDC end-session endpoint; its /logout ends the managed login session.
      const logout = new URL("/logout", config.cognitoDomain);
      logout.searchParams.set("client_id", config.clientId);
      logout.searchParams.set("logout_uri", home);
      window.location.assign(logout);
    },
    async accessToken() {
      if (user !== null && !user.expired) return user.access_token;
      if (user?.refresh_token) {
        const renewed = await manager.signinSilent().catch(() => null);
        if (renewed !== null) return renewed.access_token;
      }
      await manager.signinRedirect();
      throw new Error("signing in again");
    },
  };
}
